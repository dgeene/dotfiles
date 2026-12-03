"""Linux read-only MMC inspection and GNU ddrescue logical ISO acquisition."""

from contextlib import contextmanager
import ctypes
import hashlib
import mmap
import os
from pathlib import Path
import re
import signal
import stat
import struct
import subprocess
import sys
import uuid

import cdarchive_archive as archive
from cdarchive_archive import ArchiveError


SECTOR = 2048
IMAGE = 'disc/disc.iso'
MAP = 'logs/disc.map'
DVD_PROFILES = {0x10, 0x11, 0x14, 0x1B, 0x2B}  # ROM / sequential -R/-RW / +R/+R DL
CD_PROFILES = {0x08, 0x09, 0x0A}
LIMITATIONS = [
    'Logical 2048-byte ISO only; raw CD properties, subchannels and protections are not preserved.',
    'Source identity uses media layout and sampled sectors, not a whole-disc independent comparison.',
    'Independent verification has not been performed.',
    'read_errors counts currently unrecovered failed sectors; historical read attempts are in logs.',
]


class BackendStillRunning(ArchiveError):
    """Never seal or release an archive as finished while its writer is alive."""


class SgHeader(ctypes.Structure):
    # Linux <scsi/sg.h>, sg_io_hdr_t. Native alignment supports 32/64-bit hosts.
    _fields_ = [('interface_id', ctypes.c_int), ('dxfer_direction', ctypes.c_int),
                ('cmd_len', ctypes.c_ubyte), ('mx_sb_len', ctypes.c_ubyte),
                ('iovec_count', ctypes.c_ushort), ('dxfer_len', ctypes.c_uint),
                ('dxferp', ctypes.c_void_p), ('cmdp', ctypes.c_void_p), ('sbp', ctypes.c_void_p),
                ('timeout', ctypes.c_uint), ('flags', ctypes.c_uint), ('pack_id', ctypes.c_int),
                ('usr_ptr', ctypes.c_void_p), ('status', ctypes.c_ubyte),
                ('masked_status', ctypes.c_ubyte), ('msg_status', ctypes.c_ubyte),
                ('sb_len_wr', ctypes.c_ubyte), ('host_status', ctypes.c_ushort),
                ('driver_status', ctypes.c_ushort), ('resid', ctypes.c_int),
                ('duration', ctypes.c_uint), ('info', ctypes.c_uint)]


def scsi_read(fd, cdb, size, timeout=10):
    # Whitelist only inquiry/configuration/capacity/disc-info/TOC/read commands.
    if cdb[0] not in (0x12, 0x25, 0x28, 0x43, 0x46, 0x51, 0xBE):
        raise ArchiveError('Refusing non-read SCSI command.', 2)
    data, command, sense = (ctypes.create_string_buffer(size),
                            ctypes.create_string_buffer(bytes(cdb)), ctypes.create_string_buffer(64))
    header = SgHeader(interface_id=ord('S'), dxfer_direction=-3, cmd_len=len(cdb),
                      mx_sb_len=64, dxfer_len=size, dxferp=ctypes.addressof(data),
                      cmdp=ctypes.addressof(command), sbp=ctypes.addressof(sense), timeout=timeout * 1000)
    buffer = bytearray(bytes(header))
    archive.fcntl.ioctl(fd, 0x2285, buffer, True)  # SG_IO
    returned = SgHeader.from_buffer_copy(buffer)
    if returned.status or returned.host_status or returned.driver_status or returned.info & 1:
        raise ArchiveError(f'Read-only MMC command 0x{cdb[0]:02x} failed; '
                           f'sense={sense.raw[:returned.sb_len_wr].hex()}')
    if not 0 <= returned.resid <= size:
        raise ArchiveError('Invalid MMC transfer length.')
    return data.raw[:size - returned.resid]


def sized_reply(fd, opcode, length=32, byte2=0):
    cdb = bytearray(10)
    cdb[0], cdb[2] = opcode, byte2
    cdb[7:9] = (2).to_bytes(2, 'big')
    first = scsi_read(fd, cdb, 2)
    if len(first) != 2:
        raise ArchiveError('Truncated MMC response length.')
    size = min(int.from_bytes(first, 'big') + 2, length)
    cdb[7:9] = size.to_bytes(2, 'big')
    result = scsi_read(fd, cdb, size)
    if len(result) != size:
        raise ArchiveError('Truncated MMC response.')
    return result


def read_sector(fd, lba, mode1=False):
    cdb = bytearray(12 if mode1 else 10)
    cdb[0] = 0xBE if mode1 else 0x28
    cdb[2:6] = lba.to_bytes(4, 'big')
    if mode1:
        cdb[1], cdb[8], cdb[9] = 2 << 2, 1, 0x10  # Expected Mode 1, user data only.
    else:
        cdb[7:9] = (1).to_bytes(2, 'big')
    data = scsi_read(fd, cdb, SECTOR)
    if len(data) != SECTOR:
        raise ArchiveError('Short logical sector read.')
    return data


def inspect_media(fd, declared, acknowledge=False):
    config = scsi_read(fd, bytes([0x46, 0, 0, 0, 0, 0, 0, 0, 8, 0]), 8)
    capacity = scsi_read(fd, bytes([0x25]) + bytes(9), 8)
    if len(config) != 8 or len(capacity) != 8:
        raise ArchiveError('Cannot establish media profile/capacity.')
    profile = int.from_bytes(config[6:8], 'big')
    last, sector_size = struct.unpack('>II', capacity)
    logical = bytearray(4)
    archive.fcntl.ioctl(fd, 0x1268, logical, True)  # BLKSSZGET
    if sector_size != SECTOR or struct.unpack('=I', logical)[0] != SECTOR or last == 0xFFFFFFFF:
        raise ArchiveError('ISO acquisition requires confirmed 2048-byte logical sectors.', 2)
    info = sized_reply(fd, 0x51, 34)
    if len(info) < 12:
        raise ArchiveError('Disc/session information is incomplete; ISO eligibility unknown.', 2)
    sessions = info[4] | (info[9] << 8)
    first_track, last_track = info[3], info[6] | (info[11] << 8)
    if (info[2] & 3 != 2 or (info[2] >> 2) & 3 != 3
            or sessions != 1 or first_track != 1 or last_track != 1):
        raise ArchiveError('Only finalized, single-session, single-track data media are supported.', 2)
    if declared == 'data-dvd':
        if profile not in DVD_PROFILES:
            raise ArchiveError('Declared data DVD does not match a supported DVD profile.', 2)
    elif declared == 'mode1-cd':
        if profile not in CD_PROFILES or not acknowledge:
            raise ArchiveError('Mode 1 CD requires a CD profile and --acknowledge-iso-limitations.', 2)
        toc = sized_reply(fd, 0x43, 804)
        if len(toc) != 20 or toc[2:4] != b'\x01\x01':
            raise ArchiveError('CD TOC is not a simple single-track layout.', 2)
        track, leadout = toc[4:12], toc[12:20]
        if (track[2] != 1 or not track[1] & 4 or leadout[2] != 0xAA
                or int.from_bytes(track[4:8], 'big') != 0
                or int.from_bytes(leadout[4:8], 'big') != last + 1 or info[8] != 0):
            raise ArchiveError('Unsupported CD data layout; use a raw workflow.', 2)
        # Require a successful Mode 1-specific READ CD, independent of filesystem signatures.
        read_sector(fd, 0, mode1=True)
    else:
        raise ArchiveError('Declare --media data-dvd or mode1-cd after operator review.', 2)
    samples, label = [], None
    for lba in sorted({0, min(16, last), last // 2, last}):
        try:
            data = read_sector(fd, lba, mode1=declared == 'mode1-cd')
            digest = hashlib.sha256(data).hexdigest()
            if lba == 16 and data[1:6] == b'CD001':
                label = data[40:72].decode('ascii', 'replace').strip()
        except (ArchiveError, OSError):
            digest = None  # Damaged sample locations do not become invented identities.
        samples.append({'offset': lba * SECTOR, 'sha256': digest})
    serial = None
    try:
        value = scsi_read(fd, bytes([0x12, 1, 0x80, 0, 252, 0]), 252)
        if len(value) >= 4 and value[1] == 0x80:
            serial = value[4:4 + int.from_bytes(value[2:4], 'big')].decode('ascii', 'replace').strip() or None
    except (ArchiveError, OSError):
        pass
    return {'type': declared, 'profile': profile, 'size_bytes': (last + 1) * SECTOR,
            'sector_size': SECTOR, 'sessions': sessions,
            'track_layout': [{'track': 1, 'start_lba': 0, 'end_lba_exclusive': last + 1}],
            'volume_label': label, 'samples': samples, 'drive_serial': serial}


def compare_identity(original, current):
    for key in ('type', 'profile', 'size_bytes', 'sector_size', 'sessions', 'track_layout'):
        if original.get(key) != current.get(key):
            raise ArchiveError(f'Source disc identity mismatch ({key}); refusing to combine data.', 2)
    if original.get('volume_label') and current.get('volume_label') and original['volume_label'] != current['volume_label']:
        raise ArchiveError('Source volume label changed; refusing to combine data.', 2)
    matches = 0
    current_samples = {item['offset']: item['sha256'] for item in current['samples']}
    for item in original['samples']:
        value = current_samples.get(item['offset'])
        if item['sha256'] and value:
            if item['sha256'] != value:
                raise ArchiveError('Source sector fingerprint mismatch; refusing to combine data.', 2)
            matches += 1
    return matches


@contextmanager
def source_device(drive):
    if sys.platform != 'linux' or archive.fcntl is None:
        raise ArchiveError('ISO acquisition currently requires Linux.')
    if drive['mountpoints']:
        raise ArchiveError('Source is mounted. Unmount it manually before imaging.', 2)
    fd = os.open(drive['device'], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISBLK(info.st_mode):
            raise ArchiveError('Source must be the validated optical block device.', 2)
        if info.st_rdev != os.stat(drive['device']).st_rdev:
            raise ArchiveError('Source device changed during selection.')
        try:
            archive.fcntl.flock(fd, archive.fcntl.LOCK_EX | archive.fcntl.LOCK_NB)
        except OSError as error:
            raise ArchiveError('Optical drive is busy or does not support advisory locks.') from error
        yield fd
    finally:
        os.close(fd)


def check_direct(fd):
    if not hasattr(os, 'O_DIRECT') or not hasattr(os, 'preadv'):
        raise ArchiveError('Direct I/O is unavailable; explicitly use --no-direct.')
    direct = os.open(f'/proc/self/fd/{fd}', os.O_RDONLY | os.O_DIRECT)
    try:
        with mmap.mmap(-1, 4096) as buffer:
            if os.preadv(direct, [buffer], 0) != 4096:
                raise ArchiveError('Direct-I/O test returned a short read; explicitly use --no-direct.')
    except OSError as error:
        raise ArchiveError(f'Cannot validate direct I/O ({error}); explicitly use --no-direct to retry.') from error
    finally:
        os.close(direct)


def backend(executable, probe, timeout):
    if not executable:
        raise ArchiveError('GNU ddrescue is required (Ubuntu package: gddrescue).', 3)
    result = probe([executable, '--version'], timeout)
    match = re.search(r'GNU ddrescue (1\.(\d+)(?:\.\d+)?)\b', result.stdout)
    if result.returncode or not match or not 27 <= int(match[2]) <= 30:
        raise ArchiveError('Supported GNU ddrescue versions: 1.27–1.30 (including patch releases).')
    help_result = probe([executable, '--help'], timeout)
    required = ('--no-scrape', '--sector-size', '--retry-passes', '--idirect', '--size', '--check-input-size')
    if help_result.returncode or any(option not in help_result.stdout for option in required):
        raise ArchiveError('Installed ddrescue lacks required command capabilities.')
    return {'name': 'ddrescue', 'version': match[1], 'executable': executable}


def number(value):
    if not re.fullmatch(r'(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)', value):
        raise ArchiveError('Invalid integer in ddrescue mapfile.', 2)
    return int(value, 16 if value.lower().startswith('0x') else 8 if value.startswith('0') else 10)


def parse_map(raw, capacity):
    try:
        lines = [re.split(r'\s+#', line, maxsplit=1)[0].split() for line in raw.decode('ascii').splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
    except UnicodeError as error:
        raise ArchiveError('Mapfile is not ASCII.', 2) from error
    if (len(lines) < 2 or len(lines[0]) != 3 or lines[0][1] not in '?*%/-+'
            or not lines[0][2].isdigit() or int(lines[0][2]) < 1):
        raise ArchiveError('Invalid or non-acquisition ddrescue mapfile header.', 2)
    if number(lines[0][0]) > capacity:
        raise ArchiveError('Mapfile position exceeds source capacity.', 2)
    cursor, ranges = 0, []
    totals = dict.fromkeys('?*/-+', 0)
    for line in lines[1:]:
        if len(line) != 3 or line[2] not in totals:
            raise ArchiveError('Invalid ddrescue mapfile block.', 2)
        start, size = number(line[0]), number(line[1])
        if start != cursor or size <= 0 or start % SECTOR or size % SECTOR or start + size > capacity:
            raise ArchiveError('Mapfile has gaps, overlaps, unaligned blocks or wrong capacity.', 2)
        ranges.append((start, size, line[2]))
        totals[line[2]] += size
        cursor += size
    if cursor != capacity:
        raise ArchiveError('Mapfile does not cover the entire expected source.', 2)
    return {'complete': totals['+'] == capacity, 'recovered_bytes': totals['+'],
            'unrecovered_bytes': capacity - totals['+'],
            'failed_sectors': (totals['*'] + totals['/'] + totals['-']) // SECTOR,
            'ranges': ranges, 'states_bytes': totals}


def commands(tool, fd, capacity, retries, no_direct):
    common = ['--sector-size=2048', f'--size={capacity}', '--check-input-size']
    paths = ['--', f'/proc/self/fd/{fd}', IMAGE, MAP]
    return [[tool, '--no-scrape', *common, *paths],
            [tool, *([] if no_direct else ['--idirect']), f'--retry-passes={retries}', *common, *paths]]


def check_space(path, capacity):
    current = Path(path).expanduser().absolute()
    while not os.path.lexists(current):
        current = current.parent
    with archive.open_directory(current) as fd:
        stats = os.fstatvfs(fd)
        needed = capacity + max(capacity // 10, 64 * 1024 * 1024)
        if stats.f_bavail * stats.f_frsize < needed:
            raise ArchiveError(f'Insufficient free space: require {needed} bytes (image plus reserve).')
    return needed


def write_record(root, name, value, replace=False):
    with archive.parent_fd(root, name) as (parent, leaf):
        archive.atomic_write(parent, leaf, value, replace)


def snapshot_resume(root, metadata, oldmap):
    # Snapshot and durably retain provenance before unsealing any existing manifest.
    try:
        os.mkdir(archive.HISTORY, mode=0o700, dir_fd=root)
    except FileExistsError:
        pass
    history = os.open(archive.HISTORY, archive.directory_flags(), dir_fd=root)
    name = 'resume-' + uuid.uuid4().hex
    try:
        os.mkdir(name, mode=0o700, dir_fd=history)
        entry = os.open(name, archive.directory_flags(), dir_fd=history)
        try:
            archive.atomic_write(entry, 'metadata.json', archive.json_bytes(metadata))
            archive.atomic_write(entry, 'disc.map', oldmap)
            if archive.MANIFEST in os.listdir(root):
                archive.atomic_write(entry, archive.MANIFEST, archive.read_file(root, archive.MANIFEST,
                                     limit=16 * 1024 * 1024)[0])
            archive.atomic_write(entry, 'event.json', archive.json_bytes({'timestamp': archive.utc_now(),
                                 'operation': 'resume', 'source_identity_confirmed': True}))
        finally:
            os.close(entry)
        os.fsync(history)
    finally:
        os.close(history)
    os.fsync(root)
    if archive.MANIFEST in os.listdir(root):
        os.unlink(archive.MANIFEST, dir_fd=root)
        os.fsync(root)
    return archive.HISTORY + '/' + name


def run_pass(argv, root, source, log_name):
    with archive.parent_fd(root, log_name) as (parent, leaf):
        logfd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    with os.fdopen(logfd, 'wb') as log:
        child = subprocess.Popen(argv, cwd=f'/proc/self/fd/{root}', pass_fds=(root, source),
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 env={**os.environ, 'LC_ALL': 'C'}, start_new_session=True)
        previous_term = signal.getsignal(signal.SIGTERM)

        def stop_on_term(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop_on_term)
        try:
            return child.wait()
        except BaseException:
            # Give ddrescue time to save its map; escalate only for a stuck process.
            for sig, seconds in ((signal.SIGINT, 10), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
                if child.poll() is not None:
                    break
                try:
                    os.killpg(child.pid, sig)
                    child.wait(timeout=seconds)
                    break
                except ProcessLookupError:
                    break
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    continue
            if child.poll() is None:
                raise BackendStillRunning('Backend has not stopped; archive remains unsealed. Do not resume yet.')
            raise
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            log.flush()
            os.fsync(log.fileno())


def saved_pair(root, capacity):
    files = archive.inventory(root)
    if IMAGE not in files or MAP not in files:
        raise ArchiveError('Original image/mapfile pair is missing; refusing resume.', 2)
    if any('.cdarchive-tmp-' in name for name in files):
        raise ArchiveError('Interrupted control-file writes require manual review.', 2)
    raw = archive.read_file(root, MAP, limit=16 * 1024 * 1024)[0]
    parsed = parse_map(raw, capacity)
    length = files[IMAGE][2]
    if length > capacity or any(start + size > length for start, size, state in parsed['ranges'] if state == '+'):
        raise ArchiveError('Image size is inconsistent with recovered mapfile ranges.', 2)
    return raw, parsed


def validate_resume(root, metadata, current, drive, args):
    state = resume_state(metadata)
    if not args.confirm_disc_identity:
        raise ArchiveError('Resume requires --confirm-disc-identity after checking the original disc/revision.', 2)
    original = state['identity']
    matches = compare_identity(original, current)
    olddrive = state['last_drive']
    changed = any(olddrive.get(key) != drive.get(key) for key in ('device', 'model', 'firmware'))
    changed = changed or not olddrive.get('serial') or olddrive.get('serial') != current.get('drive_serial')
    if changed and not args.confirm_drive_change:
        raise ArchiveError('Drive changed or identity is uncertain; require --confirm-drive-change.', 2)
    oldmap, parsed = saved_pair(root, original['size_bytes'])
    if archive.MANIFEST in os.listdir(root):
        report, _ = archive.verify_open(root, Path(args.archive))
        if report['fixity'] != 'matches' or report['unexpected']:
            raise ArchiveError('Saved archive changed; verify it before resume. No rebaseline permitted.', 5)
    check_image_samples(root, current, parsed)
    return oldmap, matches


def check_image_samples(root, current, parsed):
    # Check readable identity samples against image bytes only where the map says recovered.
    with archive.parent_fd(root, IMAGE) as (parent, leaf):
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            for sample in current['samples']:
                offset = sample['offset']
                if sample['sha256'] and any(start <= offset and offset + SECTOR <= start + size and state == '+'
                                           for start, size, state in parsed['ranges']):
                    if hashlib.sha256(os.pread(fd, SECTOR, offset)).hexdigest() != sample['sha256']:
                        raise ArchiveError('Recovered image sample differs from source; refusing resume.', 5)
        finally:
            os.close(fd)


def resume_state(metadata):
    state = metadata.get('iso_acquisition')
    if (not isinstance(state, dict) or state.get('image') != IMAGE or state.get('mapfile') != MAP
            or metadata['backend']['name'] != 'ddrescue' or metadata['image_format'] != 'iso'
            or metadata['status'] == 'complete'):
        raise ArchiveError('Not a resumable cdarchive ddrescue ISO archive.', 2)
    identity = state.get('identity')
    if (not isinstance(identity, dict) or identity.get('type') not in ('data-dvd', 'mode1-cd')
            or type(identity.get('size_bytes')) is not int or identity['size_bytes'] <= 0
            or identity['size_bytes'] % SECTOR or identity.get('sector_size') != SECTOR
            or identity.get('sessions') != 1 or not isinstance(identity.get('track_layout'), list)
            or not isinstance(identity.get('samples'), list) or not identity['samples']
            or not isinstance(state.get('last_drive'), dict)):
        raise ArchiveError('Invalid saved ISO identity/provenance; manual review required.', 2)
    offsets = set()
    for sample in identity['samples']:
        if (not isinstance(sample, dict) or type(sample.get('offset')) is not int
                or not 0 <= sample['offset'] <= identity['size_bytes'] - SECTOR
                or sample['offset'] % SECTOR or sample['offset'] in offsets
                or (sample.get('sha256') is not None and (not isinstance(sample['sha256'], str)
                    or not re.fullmatch('[0-9a-f]{64}', sample['sha256'])))):
            raise ArchiveError('Invalid saved sector fingerprint.', 2)
        offsets.add(sample['offset'])
    return state


def seal_result(root, metadata, current, attempt, error=None):
    capacity = metadata['iso_acquisition']['identity']['size_bytes']
    parsed = None
    try:
        _, parsed = saved_pair(root, capacity)
        image_size = archive.inventory(root)[IMAGE][2]
        matches = compare_identity(metadata['iso_acquisition']['identity'], current)
        check_image_samples(root, current, parsed)
        if not matches:
            error = error or 'No matching readable source fingerprint; acquisition identity needs review.'
        complete = parsed['complete'] and image_size == capacity and error is None
    except (ArchiveError, OSError) as failure:
        complete = False
        error = error or str(failure)
    metadata['status'] = 'complete' if complete else 'incomplete'
    metadata['read_errors'] = parsed['failed_sectors'] if parsed else None
    metadata['recovery_status'] = 'complete' if complete else 'incomplete'
    metadata['finalized_at'] = archive.utc_now()
    metadata['verification']['acquisition'] = {
        'status': 'verified' if complete else 'failed',
        'evidence': [f'{MAP}: entire expected logical domain recovered',
                     f'{IMAGE}: exact expected byte size and recovered image samples match source',
                     'source layout and available samples rechecked'] if complete else [],
    }
    metadata['iso_acquisition']['recovery'] = ({key: value for key, value in parsed.items() if key != 'ranges'}
                                             if parsed else None)
    attempt.update(finished_at=archive.utc_now(), result=metadata['status'], error=error)
    archive.validate_metadata(metadata)
    archive.atomic_write(root, 'metadata.json', archive.json_bytes(metadata), replace=True)
    archive.atomic_write(root, archive.MANIFEST,
                         archive.manifest_bytes(archive.hash_inventory(root, archive.inventory(root))))
    return complete


def acquire(args, drive, tools, probe, timeout, check_mounts):
    if not 0 <= args.retries <= 10:
        raise ArchiveError('--retries must be between 0 and 10.', 2)
    if args.backend != 'ddrescue' or args.format != 'iso':
        raise ArchiveError('Stage 3 supports only explicit --format iso --backend ddrescue.', 2)
    tool = backend(tools, probe, timeout)
    resuming = args.command == 'resume'
    # Resume needs the saved declared media type but not a machine-specific source path.
    if resuming:
        with archive.locked_archive(args.archive) as root:
            previous = archive.read_metadata(root)
            state = resume_state(previous)
            declared = state['identity']['type']
            acknowledge = state.get('iso_limitations_acknowledged', False)
    else:
        declared, acknowledge = args.media, args.acknowledge_iso_limitations
        if not args.output:
            raise ArchiveError('backup requires --output or a configured output directory.', 2)
        archive.new_metadata(args, archive.slug(args.title) + '--' + '0' * 12)
    with source_device(drive) as source:
        identity = inspect_media(source, declared, acknowledge)
        if drive['size_bytes'] != identity['size_bytes']:
            raise ArchiveError('Drive capacity changed or differs from MMC; inspect again.', 2)
        needed = check_space(args.archive if resuming else args.output, identity['size_bytes'])
        if not args.no_direct:
            check_direct(source)
        passes = commands(tool['executable'], source, identity['size_bytes'], args.retries, args.no_direct)
        dry_run = getattr(args, 'dry_run', False)
        if not resuming:
            report, _ = archive.initialize(args, dry_run)
            path = Path(report['archive'])
        else:
            path = Path(args.archive).expanduser().absolute()
        if dry_run and not resuming:
            return {**report, 'commands': passes, 'identity': identity, 'required_free_bytes': needed}, 0
        with archive.locked_archive(path, exclusive=not dry_run) as root:
            metadata = archive.read_metadata(root)
            history = None
            if resuming:
                oldmap, matches = validate_resume(root, metadata, identity, drive, args)
                if dry_run:
                    return {'archive': str(path), 'dry_run': True, 'commands': passes,
                            'matching_identity_samples': matches, 'required_free_bytes': needed}, 0
                history = snapshot_resume(root, metadata, oldmap)
            else:
                write_record(root, IMAGE, b'')
                write_record(root, MAP, f'0x0 ? 1\n0x0 0x{identity["size_bytes"]:X} ?\n'.encode())
                metadata['iso_acquisition'] = {'image': IMAGE, 'mapfile': MAP, 'identity': identity,
                                               'iso_limitations_acknowledged': bool(acknowledge)}
                metadata['media'] = {key: identity[key] for key in ('type', 'volume_label', 'track_layout', 'sessions')}
                metadata['dump_timestamp'] = archive.utc_now()
            state = metadata['iso_acquisition']
            state['last_drive'] = {key: drive[key] for key in ('device', 'model', 'firmware')}
            state['last_drive']['serial'] = identity['drive_serial']
            metadata.update(status='in_progress', recovery_status='in_progress', image_format='iso',
                            backend={'name': tool['name'], 'version': tool['version']},
                            source_drive={'model': drive['model'], 'firmware': drive['firmware']},
                            known_limitations=list(LIMITATIONS))
            metadata['verification']['acquisition'] = {'status': 'not_verified', 'evidence': []}
            metadata['verification']['independent'] = {'status': 'not_performed', 'evidence': []}
            attempt = {'id': uuid.uuid4().hex, 'started_at': archive.utc_now(), 'commands': [],
                       'returncodes': [], 'source': state['last_drive'], 'resume_history': history,
                       'confirmed_disc_identity': bool(resuming and args.confirm_disc_identity),
                       'confirmed_drive_change': bool(resuming and args.confirm_drive_change)}
            metadata['dump_attempts'].append(attempt)
            archive.atomic_write(root, 'metadata.json', archive.json_bytes(metadata), replace=True)
            print(f'Archive: {path}', file=sys.stderr, flush=True)
            error, exit_code = None, 0
            try:
                for index, command in enumerate(passes, 1):
                    check_mounts(drive)  # Refresh discovery before each pass; never unmount automatically.
                    compare_identity(state['identity'], inspect_media(source, declared, acknowledge))
                    saved_pair(root, identity['size_bytes'])
                    attempt['commands'].append(command)
                    metadata['executed_arguments'].append(command)
                    archive.atomic_write(root, 'metadata.json', archive.json_bytes(metadata), replace=True)
                    log_name = f'logs/{attempt["id"]}-pass-{index}.log'
                    print(f'Pass {index}/2; output log: {path / log_name}', file=sys.stderr, flush=True)
                    result = run_pass(command, root, source, log_name)
                    attempt['returncodes'].append(result)
                    write_record(root, f'logs/{attempt["id"]}-pass-{index}.map',
                                 archive.read_file(root, MAP, limit=16 * 1024 * 1024)[0])
                    if result:
                        raise ArchiveError(f'ddrescue exited {result}; see {log_name}. '
                                           'For unsupported direct I/O, resume explicitly with --no-direct.')
                identity = inspect_media(source, declared, acknowledge)
                compare_identity(state['identity'], identity)
            except KeyboardInterrupt:
                error, exit_code = 'Interrupted; partial recovery retained.', 130
            except BackendStillRunning:
                raise
            except (ArchiveError, OSError) as failure:
                error, exit_code = str(failure), 4
            complete = seal_result(root, metadata, identity, attempt, error)
            return {'archive': str(path), 'status': metadata['status'], 'error': attempt['error'],
                    'recovery': state['recovery'], 'independent_verification': 'not_performed'}, \
                exit_code or (0 if complete else 4)
