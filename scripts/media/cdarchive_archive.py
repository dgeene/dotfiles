"""Archive lifecycle and fixity. No optical tools, third-party packages or network."""

from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import unicodedata
import uuid

try:
    import fcntl
except ImportError:
    fcntl = None


MANIFEST = 'SHA256SUMS'
HISTORY = '.cdarchive-history'
STATES = ('in_progress', 'incomplete', 'needs_review', 'complete')
LIMITATIONS = [
    'Acquisition has not been validated by cdarchive.',
    'SHA-256 checks establish file fixity, not correct acquisition or authenticity.',
    'Independent verification has not been performed.',
]


class ArchiveError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True) + '\n').encode('utf-8')


def relative_name(name):
    """Use a strict subset of unescaped sha256sum filenames on every platform."""
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name
            or any(part in ('', '.', '..') for part in name.split('/'))
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise ArchiveError(f'Unsafe archive path: {name!r}', 2)
    try:
        name.encode('utf-8')
    except UnicodeError as error:
        raise ArchiveError(f'Filename is not valid UTF-8: {name!r}', 2) from error
    return name


def directory_flags():
    if not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY'):
        raise ArchiveError('Archive operations require POSIX no-follow directory access.')
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def open_directory(path, create=False):
    """Walk from / using directory descriptors; never follow an ancestor symlink."""
    path = Path(path).expanduser().absolute()
    if '..' in path.parts:
        raise ArchiveError('Archive path must not contain parent traversal (..).', 2)
    fd = os.open(path.anchor, directory_flags())
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def locked_archive(path, exclusive=False):
    with open_directory(path) as fd:
        if fcntl is None:
            raise ArchiveError('Archive operations require POSIX advisory locks.')
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except OSError as error:
            raise ArchiveError('Archive is busy or its filesystem does not support advisory locks.') from error
        try:
            yield fd
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def parent_fd(root, name):
    parts = relative_name(name).split('/')
    fd = os.dup(root)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def read_file(root, name, limit=None, digest=False):
    with parent_fd(root, name) as (parent, leaf):
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ArchiveError(f'Not an independent regular file: {name!r}', 2)
            if limit is not None and before.st_size > limit:
                raise ArchiveError(f'Control file exceeds {limit} bytes: {name!r}', 2)
            value = hashlib.sha256() if digest else bytearray()
            count = 0
            while chunk := stream.read(1024 * 1024):
                count += len(chunk)
                if limit is not None and count > limit:
                    raise ArchiveError(f'Control file grew beyond size limit: {name!r}', 2)
                if digest:
                    value.update(chunk)
                else:
                    value.extend(chunk)
            after = os.fstat(stream.fileno())
            current = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            if fingerprint(before) != fingerprint(after) or fingerprint(before) != fingerprint(current):
                raise ArchiveError(f'File changed while reading: {name!r}')
        return (value.hexdigest() if digest else bytes(value)), fingerprint(before)


def inventory(root):
    files = {}

    def walk(fd, prefix=''):
        for name in sorted(os.listdir(fd)):
            relative = relative_name(prefix + name)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, directory_flags(), dir_fd=fd)
                try:
                    walk(child, relative + '/')
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                files[relative] = fingerprint(info)
            else:
                raise ArchiveError(f'Symlink, hard link or special file in archive: {relative!r}', 2)
    walk(root)
    if HISTORY in files:
        raise ArchiveError(f'{HISTORY} must be a directory.', 2)
    # History is deliberately outside the hashed set, but is still checked for unsafe entries.
    return {name: info for name, info in files.items()
            if name != MANIFEST and not name.startswith(HISTORY + '/')}


def atomic_write(root, name, content, replace=False):
    """Write, fsync, then publish. New files use exclusive links, never clobber."""
    relative_name(name)
    if '/' in name:
        raise ArchiveError('atomic_write expects a direct child.', 2)
    temporary = '.cdarchive-tmp-' + uuid.uuid4().hex
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            existing = os.stat(name, dir_fd=root, follow_symlinks=False)
            if not stat.S_ISREG(existing.st_mode) or existing.st_nlink != 1:
                raise ArchiveError(f'Refusing to replace unsafe control file: {name!r}', 2)
            os.replace(temporary, name, src_dir_fd=root, dst_dir_fd=root)
        else:
            os.link(temporary, name, src_dir_fd=root, dst_dir_fd=root, follow_symlinks=False)
        os.fsync(root)
    finally:
        try:
            os.unlink(temporary, dir_fd=root)
        except FileNotFoundError:
            pass


def slug(value):
    text = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode().lower()
    result = re.sub('[^a-z0-9]+', '-', text).strip('-')[:80].rstrip('-')
    return result or 'disc'


def publication_date(value):
    if value in (None, 'unknown'):
        return None
    if not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', value):
        raise ArchiveError('Date must be YYYY, YYYY-MM, YYYY-MM-DD, or unknown.', 2)
    try:
        date.fromisoformat(value + {4: '-01-01', 7: '-01', 10: ''}[len(value)])
    except ValueError as error:
        raise ArchiveError(f'Invalid publication date: {value!r}', 2) from error
    return value


def new_metadata(args, archive_id):
    supplied = {key: getattr(args, key, None) for key in
                ('title', 'category', 'publisher', 'part_number', 'revision', 'disc_number', 'condition', 'notes')}
    supplied['publication_date'] = publication_date(getattr(args, 'date', None))
    if not supplied['title'] or not supplied['title'].strip():
        raise ArchiveError('Title must not be empty.', 2)
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', supplied['category'] or ''):
        raise ArchiveError('Category must be a lowercase kebab-case identifier.', 2)
    if supplied['disc_number'] is not None and not 1 <= supplied['disc_number'] <= 9999:
        raise ArchiveError('Disc number must be between 1 and 9999.', 2)
    return {
        'schema_version': 1, 'archive_id': archive_id, 'status': 'in_progress',
        **supplied, 'operator_supplied': dict(supplied), 'created_at': utc_now(),
        'finalized_at': None, 'dump_timestamp': None,
        'media': {'type': None, 'volume_label': None, 'track_layout': None, 'sessions': None},
        'source_drive': {'model': None, 'firmware': None},
        'backend': {'name': None, 'version': None}, 'executed_arguments': [],
        'image_format': None, 'dump_attempts': [], 'read_errors': None,
        'recovery_status': 'not_started', 'manifest_algorithm': 'sha256',
        'verification': {'acquisition': {'status': 'not_verified', 'evidence': []},
                         'independent': {'status': 'not_performed', 'evidence': []}},
        'known_limitations': list(LIMITATIONS),
    }


def validate_metadata(data):
    def require(condition, message):
        if not condition:
            raise ArchiveError('Invalid schema v1 metadata: ' + message, 2)

    require(isinstance(data, dict), 'expected object')
    require(type(data.get('schema_version')) is int and data['schema_version'] == 1, 'schema_version')
    require(isinstance(data.get('archive_id'), str)
            and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*--[a-f0-9]{12}', data['archive_id']), 'archive_id')
    require(data.get('status') in STATES, 'status')
    for key in ('title', 'category', 'created_at', 'recovery_status'):
        require(isinstance(data.get(key), str) and bool(data[key].strip()), key)
    for key in ('publisher', 'publication_date', 'part_number', 'revision', 'condition', 'notes',
                'dump_timestamp', 'finalized_at', 'image_format'):
        require(key in data and (data[key] is None or isinstance(data[key], str)), key)
    publication_date(data['publication_date'])
    require(data.get('disc_number') is None or (type(data['disc_number']) is int
            and 1 <= data['disc_number'] <= 9999), 'disc_number')
    for key in ('operator_supplied', 'media', 'source_drive', 'backend', 'verification'):
        require(isinstance(data.get(key), dict), key)
    for group, keys in (('media', ('type', 'volume_label')),
                        ('source_drive', ('model', 'firmware')), ('backend', ('name', 'version'))):
        for key in keys:
            require(key in data[group] and (data[group][key] is None or isinstance(data[group][key], str)),
                    group + '.' + key)
    require('track_layout' in data['media'] and (data['media']['track_layout'] is None
            or isinstance(data['media']['track_layout'], (list, dict))), 'media.track_layout')
    require('sessions' in data['media'] and (data['media']['sessions'] is None
            or (type(data['media']['sessions']) is int and data['media']['sessions'] > 0)), 'media.sessions')
    for key in ('executed_arguments', 'dump_attempts', 'known_limitations'):
        require(isinstance(data.get(key), list), key)
    require(data.get('read_errors') is None or (type(data['read_errors']) is int
            and data['read_errors'] >= 0), 'read_errors')
    require(data.get('manifest_algorithm') == 'sha256', 'manifest_algorithm')
    for key, statuses in (('acquisition', ('not_verified', 'verified', 'failed')),
                          ('independent', ('not_performed', 'matched', 'mismatch', 'inconclusive'))):
        record = data['verification'].get(key)
        require(isinstance(record, dict) and record.get('status') in statuses
                and isinstance(record.get('evidence'), list), 'verification.' + key)
        if record['status'] in ('verified', 'matched'):
            require(bool(record['evidence']), 'successful verification requires evidence')
    if data['status'] == 'complete':
        require(data['verification']['acquisition']['status'] == 'verified'
                and data['recovery_status'] == 'complete' and data['read_errors'] == 0
                and bool(data['dump_attempts']) and bool(data['backend'].get('name'))
                and bool(data['backend'].get('version')) and bool(data['image_format']),
                'complete requires recorded acquisition evidence and recovery results')
    return data


def read_metadata(root):
    raw, _ = read_file(root, 'metadata.json', limit=1024 * 1024)

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'duplicate key: {key}')
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f'non-JSON constant: {value}')

    try:
        return validate_metadata(json.loads(raw, object_pairs_hook=unique_object,
                                            parse_constant=invalid_constant))
    except (ValueError, UnicodeError) as error:
        raise ArchiveError(f'Invalid metadata JSON: {error}', 2) from error


def initialize(args, dry_run=False):
    if not args.output:
        raise ArchiveError('init requires --output or a configured output directory.', 2)
    archive_id = slug(args.title) + '--' + uuid.uuid4().hex[:12]
    metadata = new_metadata(args, archive_id)
    validate_metadata(metadata)
    if len(json_bytes(metadata)) > 1024 * 1024:
        raise ArchiveError('Metadata exceeds the 1 MiB control-file limit.', 2)
    destination = Path(args.output).expanduser().absolute() / metadata['category'] / archive_id
    if dry_run:
        # Check existing ancestors with no writes, including symlink/special-file rejection.
        ancestor = destination.parent
        while not os.path.lexists(ancestor):
            ancestor = ancestor.parent
        with open_directory(ancestor):
            pass
        if '..' in destination.parts:
            raise ArchiveError('Output path must not contain parent traversal (..).', 2)
        return {'archive': str(destination), 'status': 'in_progress', 'dry_run': True}, 0
    with open_directory(destination.parent, create=True) as parent:
        os.mkdir(archive_id, mode=0o700, dir_fd=parent)  # Exclusive, even on UUID collision.
        os.fsync(parent)
    # A directory with schema metadata is staging until a manifest is published.
    # Keep its unique name during finalization; no potentially clobbering directory rename.
    with locked_archive(destination, exclusive=True) as root:
        for name in ('disc', 'logs', 'scans'):
            os.mkdir(name, mode=0o700, dir_fd=root)
        atomic_write(root, 'metadata.json', json_bytes(metadata))
        summary = ('CDArchive preservation archive\n\nTitle: ' + metadata['title']
                       + '\nArchive ID: ' + archive_id
                       + '\n\nSee metadata.json for lifecycle status, operator information and provenance.\n'
                       'disc/ holds original image/track files; logs/ holds backend logs and maps;\n'
                       'scans/ holds optional label and packaging images.\n'
                       'SHA256SUMS, when present, can be checked with: sha256sum -c SHA256SUMS\n'
                       'cdarchive verify also checks missing and unexpected files.\n\n'
                       'Checksums do not prove correct acquisition or authenticity. No acquisition\n'
                       'or independent verification is performed by init/finalize. Review metadata.\n'
                       'Keep masters unchanged; create working copies separately.\n'
                       '.cdarchive-history/ is manifest-refresh audit history, outside the hashed set.\n')
        atomic_write(root, 'README.txt', summary.encode('utf-8'))
    return {'archive': str(destination), 'status': 'in_progress', 'dry_run': False}, 0


def manifest_bytes(hashes):
    return ''.join(f'{hashes[name]}  {name}\n' for name in sorted(hashes)).encode('utf-8')


def parse_manifest(raw):
    try:
        lines = raw.decode('utf-8').split('\n')
    except UnicodeError as error:
        raise ArchiveError('Manifest is not UTF-8.', 2) from error
    if lines[-1] == '':
        lines.pop()
    hashes = {}
    for line in lines:
        match = re.fullmatch(r'([a-fA-F0-9]{64}) [ *](.+)', line)
        if not match:
            raise ArchiveError('Malformed SHA256SUMS entry.', 2)
        digest, name = match.groups()
        relative_name(name)
        if name in hashes or name == MANIFEST or name == HISTORY or name.startswith(HISTORY + '/'):
            raise ArchiveError(f'Duplicate or excluded manifest path: {name!r}', 2)
        hashes[name] = digest.lower()
    if not hashes or not {'metadata.json', 'README.txt'} <= hashes.keys():
        raise ArchiveError('Manifest must cover metadata.json and README.txt.', 2)
    return hashes


def hash_inventory(root, files):
    hashes = {}
    for name, expected in files.items():
        digest, observed = read_file(root, name, digest=True)
        if observed != expected:
            raise ArchiveError(f'File changed since inventory: {name!r}')
        hashes[name] = digest
    if inventory(root) != files:
        raise ArchiveError('Archive changed during hashing; no manifest published.')
    return hashes


def finalize(path, status='needs_review', dry_run=False):
    if status not in ('needs_review', 'incomplete'):
        raise ArchiveError('Finalization cannot certify acquisition; choose needs_review or incomplete.', 2)
    with locked_archive(path, exclusive=not dry_run) as root:
        if MANIFEST in os.listdir(root):
            raise ArchiveError('Archive already has a manifest; use verify or manifest-refresh.', 2)
        metadata = read_metadata(root)
        if metadata['status'] == 'complete':
            raise ArchiveError('Refusing to re-finalize metadata claiming a complete acquisition.', 2)
        files = inventory(root)
        if any(part.startswith('.cdarchive-tmp-') for name in files for part in name.split('/')):
            raise ArchiveError('Interrupted temporary files present; inspect and move them outside the archive.', 2)
        if 'README.txt' not in files:
            raise ArchiveError('Archive is missing README.txt.', 2)
        if not any(name.startswith('disc/') and info[2] > 0 for name, info in files.items()):
            raise ArchiveError('No nonempty disc payload found; archive remains unsealed.', 4)
        metadata['status'] = status
        metadata['finalized_at'] = utc_now()
        # Preserve any recorded failure/evidence; sealing is not new acquisition validation.
        validate_metadata(metadata)
        if not dry_run:
            atomic_write(root, 'metadata.json', json_bytes(metadata), replace=True)
        hashes = hash_inventory(root, inventory(root))
        if not dry_run:
            atomic_write(root, MANIFEST, manifest_bytes(hashes))  # Commit marker, published last.
        return {'archive': str(Path(path).absolute()), 'status': status, 'dry_run': dry_run,
                'manifest': 'would_create' if dry_run else 'created', 'files': len(hashes),
                'acquisition': metadata['verification']['acquisition']['status'],
                'independent_verification': metadata['verification']['independent']['status']}, 4


def verify_open(root, path):
    report = {'archive': str(path), 'fixity': 'unavailable', 'status': None,
              'acquisition': 'unknown', 'independent_verification': 'unknown',
              'missing': [], 'changed': [], 'unexpected': [],
              'limitations': 'Acquisition and independent results are recorded claims, not revalidated. '
                             'A manifest does not authenticate itself. History is outside the hashed set.'}
    files = inventory(root)
    if MANIFEST not in os.listdir(root):
        report['error'] = 'No SHA256SUMS; archive is unsealed or interrupted.'
        return report, 4
    raw, manifest_info = read_file(root, MANIFEST, limit=16 * 1024 * 1024)
    expected = parse_manifest(raw)
    report['missing'] = sorted(expected.keys() - files.keys())
    report['unexpected'] = sorted(files.keys() - expected.keys())
    for name in sorted(expected.keys() & files.keys()):
        digest, info = read_file(root, name, digest=True)
        if info != files[name]:
            raise ArchiveError(f'File changed during verification: {name!r}')
        if digest != expected[name]:
            report['changed'].append(name)
    if inventory(root) != files or read_file(root, MANIFEST, limit=16 * 1024 * 1024)[1] != manifest_info:
        raise ArchiveError('Archive changed during verification.')
    report['fixity'] = 'mismatch' if report['missing'] or report['changed'] else 'matches'
    if report['fixity'] == 'mismatch':
        # Never trust provenance whose saved file set failed its checksum check.
        return report, 5
    metadata = read_metadata(root)
    report.update(status=metadata['status'], acquisition=metadata['verification']['acquisition']['status'],
                  independent_verification=metadata['verification']['independent']['status'])
    report['payload_present'] = any(name.startswith('disc/') and files[name][2] > 0 for name in expected)
    code = 4 if (report['unexpected'] or metadata['status'] != 'complete'
                 or not report['payload_present'] or report['independent_verification'] == 'mismatch') else 0
    return report, code


def verify_one(path):
    try:
        with locked_archive(path) as root:
            return verify_open(root, path)
    except (ArchiveError, OSError, ValueError) as error:
        return {'archive': str(path), 'fixity': 'error', 'error': str(error)}, getattr(error, 'code', 1)


def verify(path, recursive=False):
    path = Path(path).expanduser().absolute()
    if not recursive:
        return verify_one(path)
    reports, codes = [], []

    def visit(current):
        try:
            with open_directory(current) as root:
                names = os.listdir(root)
                candidate = ('metadata.json' in names or MANIFEST in names
                             or re.fullmatch(r'.+--[a-f0-9]{12}', current.name))
                if candidate:
                    report, code = verify_one(current)
                    reports.append(report)
                    codes.append(code)
                    return  # Do not interpret payload subdirectories as separate archives.
                for name in sorted(names):
                    info = os.stat(name, dir_fd=root, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        visit(current / name)
                    elif not stat.S_ISREG(info.st_mode):
                        reports.append({'archive': str(current / name), 'fixity': 'error',
                                        'error': 'Unsafe collection entry; not followed.'})
                        codes.append(2)
        except (ArchiveError, OSError) as error:
            reports.append({'archive': str(current), 'fixity': 'error', 'error': str(error)})
            codes.append(getattr(error, 'code', 1))
    visit(path)
    if not reports:
        raise ArchiveError('No archives found under the supplied root.', 2)
    return {'archives': reports, 'checked': len(reports)}, max(codes)


def refresh(path, reason, dry_run=False):
    if not reason or not reason.strip():
        raise ArchiveError('manifest-refresh requires a nonempty --reason.', 2)
    with locked_archive(path, exclusive=not dry_run) as root:
        report, code = verify_open(root, path)
        if code not in (0, 4) or report['fixity'] != 'matches':
            raise ArchiveError('Refusing manifest refresh: existing saved files must all match.', code)
        if not report['unexpected']:
            return {**report, 'manifest': 'unchanged', 'dry_run': dry_run}, code
        files = inventory(root)
        if any(part.startswith('.cdarchive-tmp-') for name in files for part in name.split('/')):
            raise ArchiveError('Interrupted temporary files must be reviewed before refresh.', 2)
        previous, _ = read_file(root, MANIFEST, limit=16 * 1024 * 1024)
        hashes = hash_inventory(root, files)
        # Recheck old hashes, including metadata, immediately before accepting additions.
        if any(hashes.get(name) != digest for name, digest in parse_manifest(previous).items()):
            raise ArchiveError('Saved files changed during refresh; refusing to rebaseline.', 5)
        updated = manifest_bytes(hashes)
        history_id = uuid.uuid4().hex
        if not dry_run:
            try:
                os.mkdir(HISTORY, mode=0o700, dir_fd=root)
            except FileExistsError:
                pass
            history = os.open(HISTORY, directory_flags(), dir_fd=root)
            try:
                os.mkdir(history_id, mode=0o700, dir_fd=history)
                event = os.open(history_id, directory_flags(), dir_fd=history)
                try:
                    atomic_write(event, MANIFEST, previous)
                    atomic_write(event, 'event.json', json_bytes({
                        'timestamp': utc_now(), 'reason': reason, 'added_files': report['unexpected'],
                        'previous_manifest_sha256': hashlib.sha256(previous).hexdigest(),
                        'new_manifest_sha256': hashlib.sha256(updated).hexdigest(),
                    }))
                finally:
                    os.close(event)
                os.fsync(history)
            finally:
                os.close(history)
            if inventory(root) != files:
                raise ArchiveError('Files changed during refresh; previous manifest retained.')
            atomic_write(root, MANIFEST, updated, replace=True)
        # Additions have been accounted for, but acquisition remains a separate result.
        code = 4 if (report['status'] != 'complete' or report['independent_verification'] == 'mismatch'
                     or not any(name.startswith('disc/') and files[name][2] > 0 for name in hashes)) else 0
        return {**report, 'manifest': 'would_refresh' if dry_run else 'refreshed',
                'added': report['unexpected'], 'unexpected': [], 'dry_run': dry_run,
                'history': f'{HISTORY}/{history_id}' if not dry_run else None}, code
