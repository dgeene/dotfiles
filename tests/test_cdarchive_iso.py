"""ISO recovery tests: synthetic devices, optional real ddrescue, never real media."""

from contextlib import contextmanager, redirect_stdout, redirect_stderr
import copy
import ctypes
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock


COMMAND = Path(__file__).resolve().parents[1] / 'bin/cdarchive'
CLI = runpy.run_path(str(COMMAND))
ISO = importlib.import_module('cdarchive_iso')
ARCHIVE = importlib.import_module('cdarchive_archive')
REAL_DDRESCUE = os.environ.get('CDARCHIVE_TEST_DDRESCUE') or shutil.which('ddrescue')
CAPACITY = 64 * 2048


def mapfile(blocks, header='0x0 + 1'):
    return (header + '\n' + ''.join(f'0x{start:X} 0x{size:X} {state}\n' for start, size, state in blocks)).encode()


class MapTests(unittest.TestCase):
    def test_complete_partial_and_all_recovery_states(self):
        full = ISO.parse_map(mapfile([(0, CAPACITY, '+')]), CAPACITY)
        self.assertTrue(full['complete'])
        for state in '?*/-':
            value = ISO.parse_map(mapfile([(0, 2048, '+'), (2048, CAPACITY - 2048, state)]), CAPACITY)
            self.assertFalse(value['complete'])
            self.assertEqual(value['unrecovered_bytes'], CAPACITY - 2048)
        # Comments, C-style octal and the 1.30 sweeping phase are understood.
        parsed = ISO.parse_map(b'# fixture\n0 % 2 # sweep\n0 04000 +\n04000 04000 -\n', 4096)
        self.assertEqual(parsed['failed_sectors'], 1)

    def test_reject_gaps_overlaps_truncation_wrong_capacity_and_generated_maps(self):
        invalid = [b'', b'garbage', mapfile([(0, CAPACITY, '+')], '0 G 1'),
                   mapfile([(0, CAPACITY, '+')], '0 + 0'), mapfile([(0, CAPACITY, '+')], '-1 + 1'),
                   mapfile([(0, 2048, '+')]), mapfile([(2048, CAPACITY - 2048, '+')]),
                   mapfile([(0, CAPACITY + 2048, '+')]), mapfile([(0, 1, '+'), (1, CAPACITY - 1, '-')]),
                   mapfile([(0, 4096, '+'), (2048, CAPACITY - 2048, '+')]),
                   mapfile([(0, CAPACITY, 'X')])]
        for raw in invalid:
            with self.subTest(raw=raw[:60]), self.assertRaises(ARCHIVE.ArchiveError):
                ISO.parse_map(raw, CAPACITY)

    def test_exact_commands_are_nontruncating_and_two_pass(self):
        first, second = ISO.commands('/tools/ddrescue', 9, CAPACITY, 3, False)
        self.assertIn('--no-scrape', first)
        self.assertNotIn('--idirect', first)
        self.assertIn('--idirect', second)
        self.assertIn('--retry-passes=3', second)
        for command in (first, second):
            self.assertIn('--sector-size=2048', command)
            self.assertIn('--check-input-size', command)
            self.assertEqual(command[-3:], ['/proc/self/fd/9', 'disc/disc.iso', 'logs/disc.map'])
            self.assertNotIn('--truncate', command)
            self.assertNotIn('--force', command)
        self.assertNotIn('--idirect', ISO.commands('ddrescue', 9, CAPACITY, 0, True)[1])

    def test_version_and_capability_gate(self):
        def probe(version, help_text='--no-scrape --sector-size --retry-passes --idirect --size --check-input-size'):
            return lambda command, timeout: subprocess.CompletedProcess(command, 0,
                'GNU ddrescue ' + version if '--version' in command else help_text, '')
        for version in ('1.27', '1.29.1', '1.30'):
            self.assertEqual(ISO.backend('/tool', probe(version), 2)['version'], version)
        for version in ('1.26', '1.31', '2.0', 'unknown'):
            with self.assertRaises(ARCHIVE.ArchiveError):
                ISO.backend('/tool', probe(version), 2)
        with self.assertRaises(ARCHIVE.ArchiveError):
            ISO.backend('/tool', probe('1.30', ''), 2)
        with self.assertRaises(ARCHIVE.ArchiveError) as failure:
            ISO.backend(None, probe('1.30'), 2)
        self.assertEqual(failure.exception.code, 3)
        with patch('shutil.which', return_value='/tool'), patch('subprocess.run', return_value=
                subprocess.CompletedProcess([], 0, 'GNU ddrescue 1.31', '')):
            report = CLI['dependency_report'](CLI['DEPENDENCIES']['ddrescue'], 10)
        self.assertEqual(report['status'], 'unsupported')


class MediaTests(unittest.TestCase):
    def probe(self, declared='data-dvd', profile=0x10, sessions=1, tracks=1, sector_size=2048,
              track_control=4, acknowledge=False, mode1_read=True):
        info = bytearray(34)
        info[:2] = (32).to_bytes(2, 'big')
        info[2:7] = bytes([0x0E, 1, sessions, 1, tracks])
        toc = bytearray(20)
        toc[:4] = bytes([0, 18, 1, tracks])
        toc[5], toc[6], toc[14] = track_control | 0x10, 1, 0xAA
        toc[16:20] = (CAPACITY // 2048).to_bytes(4, 'big')

        def scsi(fd, cdb, size, timeout=10):
            if cdb[0] == 0x46:
                return bytes(6) + profile.to_bytes(2, 'big')
            if cdb[0] == 0x25:
                return struct.pack('>II', CAPACITY // 2048 - 1, sector_size)
            if cdb[0] in (0x51, 0x43):
                return bytes((info if cdb[0] == 0x51 else toc)[:size])
            if cdb[0] == 0x12:
                return b'\x00\x80\x00\x05DRIVE'
            if cdb[0] == 0xBE:
                self.assertEqual(cdb[1], 2 << 2)
                if not mode1_read:
                    raise ARCHIVE.ArchiveError('Not Mode 1')
            return b'\0' * 2048

        def ioctl(fd, opcode, buffer, mutate):
            self.assertEqual(opcode, 0x1268)
            buffer[:] = struct.pack('=I', sector_size)

        with patch.object(ISO, 'scsi_read', side_effect=scsi), patch.object(ARCHIVE.fcntl, 'ioctl', side_effect=ioctl):
            return ISO.inspect_media(100, declared, acknowledge)

    def test_dvd_and_explicit_mode1_cd(self):
        dvd = self.probe()
        self.assertEqual(dvd['size_bytes'], CAPACITY)
        self.assertEqual(dvd['sessions'], 1)
        self.assertEqual(dvd['drive_serial'], 'DRIVE')
        cd = self.probe(declared='mode1-cd', profile=8, acknowledge=True)
        self.assertEqual(cd['type'], 'mode1-cd')

    def test_reject_ambiguous_mixed_multisession_wrong_sector_and_mode2(self):
        for values in ({'sessions': 2}, {'tracks': 2}, {'sector_size': 512}, {'profile': 0x40},
                       {'declared': 'mode1-cd', 'profile': 8},
                       {'declared': 'mode1-cd', 'profile': 8, 'acknowledge': True, 'track_control': 0},
                       {'declared': 'mode1-cd', 'profile': 8, 'acknowledge': True, 'mode1_read': False}):
            with self.subTest(values=values), self.assertRaises(ARCHIVE.ArchiveError):
                self.probe(**values)

    def test_mismatches_never_accept_confirmation(self):
        saved = self.probe()
        for key, value in (('size_bytes', 2048), ('sessions', 2), ('profile', 8), ('type', 'mode1-cd')):
            other = copy.deepcopy(saved)
            other[key] = value
            with self.assertRaises(ARCHIVE.ArchiveError):
                ISO.compare_identity(saved, other)
        other = copy.deepcopy(saved)
        other['samples'][0]['sha256'] = '0' * 64
        with self.assertRaises(ARCHIVE.ArchiveError):
            ISO.compare_identity(saved, other)

    def test_scsi_interface_only_allows_reads_and_checks_status(self):
        with self.assertRaises(ARCHIVE.ArchiveError):
            ISO.scsi_read(1, bytes([0x2A]) + bytes(9), 2048)  # WRITE(10), never issued.

        def ioctl(fd, opcode, raw, mutate):
            header = ISO.SgHeader.from_buffer_copy(raw)
            self.assertEqual(header.dxfer_direction, -3)
            self.assertEqual(header.timeout, 10000)
            ctypes.memmove(header.dxferp, b'12345678', 8)
            raw[:] = bytes(header)

        with patch.object(ARCHIVE.fcntl, 'ioctl', side_effect=ioctl):
            self.assertEqual(ISO.scsi_read(1, bytes([0x25]) + bytes(9), 8), b'12345678')

    @unittest.skipUnless(shutil.which('cc'), 'C compiler needed for Linux ABI check')
    def test_linux_sg_header_matches_native_c_abi(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'abi.c'
            source.write_text('#include <stdio.h>\n#include <stddef.h>\n#include <scsi/sg.h>\n'
                              'int main(void) {printf("%zu %zu %zu", sizeof(sg_io_hdr_t), '
                              'offsetof(sg_io_hdr_t, dxferp), offsetof(sg_io_hdr_t, info));}\n')
            subprocess.run(['cc', str(source), '-o', str(root / 'abi')], check=True, capture_output=True)
            actual = subprocess.check_output([str(root / 'abi')], text=True)
        self.assertEqual(actual, f'{ctypes.sizeof(ISO.SgHeader)} {ISO.SgHeader.dxferp.offset} {ISO.SgHeader.info.offset}')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'synthetic-source'
        self.data = b''.join(hashlib.sha256(str(n).encode()).digest() * 64 for n in range(64))
        self.source.write_bytes(self.data)
        self.drive = {'device': str(self.source), 'model': 'Fixture', 'firmware': '1',
                      'mountpoints': [], 'size_bytes': CAPACITY}
        self.identity = {'type': 'data-dvd', 'profile': 0x10, 'size_bytes': CAPACITY,
                         'sector_size': 2048, 'sessions': 1, 'volume_label': None,
                         'drive_serial': 'ORIGINAL',
                         'track_layout': [{'track': 1, 'start_lba': 0, 'end_lba_exclusive': 64}],
                         'samples': [{'offset': n * 2048, 'sha256': hashlib.sha256(self.data[n * 2048:(n + 1) * 2048]).hexdigest()}
                                     for n in (0, 16, 31, 63)]}
        self.partial = False
        self.interrupt = False
        self.error = False
        self.calls = []
        self.tool = '/fixture/ddrescue'

        @contextmanager
        def fake_source(drive):
            with self.source.open('rb') as source:
                yield source.fileno()

        self.stack = __import__('contextlib').ExitStack()
        self.addCleanup(self.stack.close)
        for patcher in (
            patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root / 'config')}),
            patch.dict(CLI['main'].__globals__, discover_drives=lambda timeout: [self.drive],
                       select_drive=lambda drives, requested: self.drive),
            patch.object(ISO, 'source_device', side_effect=fake_source),
            patch.object(ISO, 'inspect_media', side_effect=lambda *args: copy.deepcopy(self.identity)),
            patch.object(ISO, 'backend', side_effect=lambda *args: {'name': 'ddrescue', 'version': '1.30', 'executable': self.tool}),
        ):
            self.stack.enter_context(patcher)
        self.pass_patch = self.stack.enter_context(patch.object(ISO, 'run_pass', side_effect=self.fake_pass))

    def cli(self, *args, status=0):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = CLI['main']([str(arg) for arg in args])
        self.assertEqual(code, status, output.getvalue() + errors.getvalue())
        return json.loads(output.getvalue()) if output.getvalue().strip() else errors.getvalue()

    def backup(self, *args, status=0):
        return self.cli('backup', '--title', 'Fixture DVD', '--format', 'iso', '--media', 'data-dvd',
                        '--output', self.root / 'archives', '--device', self.source, '--no-direct', '--json',
                        *args, status=status)

    def resume(self, path, *args, status=0):
        return self.cli('resume', path, '--device', self.source, '--confirm-disc-identity',
                        '--no-direct', '--json', *args, status=status)

    def fake_pass(self, argv, root, source, log_name):
        self.calls.append(argv)
        length = CAPACITY // 2 if self.partial or self.interrupt or self.error else CAPACITY
        with ARCHIVE.parent_fd(root, ISO.IMAGE) as (parent, leaf):
            fd = os.open(leaf, os.O_RDWR, dir_fd=parent)
            try:
                os.pwrite(fd, self.data[:length], 0)
            finally:
                os.close(fd)
        blocks = [(0, length, '+')] + ([(length, CAPACITY - length, '-')] if length < CAPACITY else [])
        ISO.write_record(root, ISO.MAP, mapfile(blocks), replace=True)
        ISO.write_record(root, log_name, b'Synthetic backend output\n')
        if self.interrupt:
            raise KeyboardInterrupt
        return 1 if self.error else 0

    def test_successful_two_pass_acquisition_and_standalone_verify(self):
        report = self.backup()
        path = Path(report['archive'])
        self.assertEqual(report['status'], 'complete')
        self.assertEqual((path / ISO.IMAGE).read_bytes(), self.data)
        self.assertEqual(len(self.calls), 2)
        metadata = json.loads((path / 'metadata.json').read_text())
        self.assertEqual(metadata['verification']['acquisition']['status'], 'verified')
        self.assertEqual(metadata['verification']['independent']['status'], 'not_performed')
        self.assertEqual(metadata['read_errors'], 0)
        self.assertTrue((path / ISO.MAP).is_file())
        self.assertEqual(len(list((path / 'logs').glob('*-pass-*.map'))), 2)
        verified = self.cli('verify', path, '--json')
        self.assertEqual(verified['fixity'], 'matches')
        self.resume(path, status=2)  # Already complete archives cannot be silently rewritten.

    def test_zero_exit_with_bad_sectors_stays_incomplete_and_resumes(self):
        self.partial = True
        report = self.backup(status=4)
        path = Path(report['archive'])
        self.assertEqual(report['recovery']['unrecovered_bytes'], CAPACITY // 2)
        oldmap, oldmanifest = (path / ISO.MAP).read_bytes(), (path / 'SHA256SUMS').read_bytes()
        self.cli('verify', path, '--json', status=4)
        self.partial = False
        report = self.resume(path)
        self.assertEqual(report['status'], 'complete')
        self.assertEqual((path / ISO.IMAGE).read_bytes(), self.data)
        histories = list((path / ARCHIVE.HISTORY).glob('resume-*'))
        self.assertEqual(len(histories), 1)
        self.assertEqual((histories[0] / 'disc.map').read_bytes(), oldmap)
        self.assertEqual((histories[0] / 'SHA256SUMS').read_bytes(), oldmanifest)
        self.assertEqual(len(json.loads((path / 'metadata.json').read_text())['dump_attempts']), 2)

    def test_interruption_and_backend_error_preserve_sealed_partial_pair(self):
        for flag, code in (('interrupt', 130), ('error', 4)):
            setattr(self, flag, True)
            path = Path(self.backup(status=code)['archive'])
            self.assertTrue((path / ISO.MAP).is_file())
            self.assertTrue((path / ISO.IMAGE).is_file())
            self.cli('verify', path, '--json', status=4)
            setattr(self, flag, False)
            self.resume(path)

    def test_dry_runs_create_no_archive_and_do_not_unseal_resume(self):
        report = self.backup('--dry-run')
        self.assertTrue(report['dry_run'])
        self.assertFalse((self.root / 'archives').exists())
        self.assertFalse(self.calls)
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        saved = (path / 'SHA256SUMS').read_bytes()
        self.resume(path, '--dry-run')
        self.assertEqual((path / 'SHA256SUMS').read_bytes(), saved)
        self.assertFalse((path / ARCHIVE.HISTORY).exists())

    def test_changed_disc_never_accepts_confirmation(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        saved = (path / 'SHA256SUMS').read_bytes()
        self.identity['samples'][0]['sha256'] = '0' * 64
        self.resume(path, '--confirm-drive-change', status=2)
        self.assertEqual((path / 'SHA256SUMS').read_bytes(), saved)

    def test_resume_requires_disc_and_drive_confirmations(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        self.cli('resume', path, '--no-direct', '--device', self.source, status=2)
        self.cli('resume', path, '--confirm-disc-identity', status=2)
        self.identity['drive_serial'] = 'SECOND-DRIVE'
        self.resume(path, status=2)
        self.partial = False
        self.resume(path, '--confirm-drive-change')

    def test_corrupt_image_or_missing_pair_prevents_resume(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        with (path / ISO.IMAGE).open('r+b') as image:
            image.write(b'corrupt')
        self.resume(path, status=5)
        (path / ISO.MAP).unlink()
        self.resume(path, status=2)

    def test_unsealed_interrupted_archive_checks_image_samples(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        (path / 'SHA256SUMS').unlink()  # Simulated unsealed recovery after a hard kill.
        with (path / ISO.IMAGE).open('r+b') as image:
            image.write(b'corrupt')
        self.resume(path, status=5)

    def test_truncated_image_recovered_map_inconsistency_and_symlinks(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        (path / ISO.IMAGE).write_bytes(b'')
        self.resume(path, status=2)
        (path / ISO.IMAGE).unlink()
        (path / ISO.IMAGE).symlink_to(self.source)
        self.resume(path, status=2)

    def test_invalid_options_and_low_space_prevent_creation(self):
        self.backup('--retries', '-1', status=2)
        self.backup('--retries', '11', status=2)
        self.backup('--format', 'raw', status=2)
        with patch.object(ISO, 'check_space', side_effect=ARCHIVE.ArchiveError('Insufficient space')):
            self.backup(status=1)
        self.assertFalse((self.root / 'archives').exists())

    def test_direct_io_failure_requires_explicit_buffered_retry(self):
        with patch.object(ISO, 'check_direct', side_effect=ARCHIVE.ArchiveError('Use --no-direct')):
            self.cli('backup', '--title', 'Fixture', '--format', 'iso', '--media', 'data-dvd',
                     '--output', self.root / 'archives', '--device', self.source, status=1)
        self.assertFalse((self.root / 'archives').exists())
        self.backup()

    def test_mount_detected_between_passes_stops_acquisition(self):
        original = self.fake_pass

        def mount(*args):
            code = original(*args)
            self.drive['mountpoints'] = ['/media/mounted']
            return code

        self.pass_patch.side_effect = mount
        report = self.backup(status=4)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(report['status'], 'incomplete')

    def test_complete_map_with_incorrect_image_sample_never_completes(self):
        original = self.fake_pass

        def corrupt(*args):
            result = original(*args)
            with ARCHIVE.parent_fd(args[1], ISO.IMAGE) as (parent, leaf):
                fd = os.open(leaf, os.O_WRONLY, dir_fd=parent)
                try:
                    os.pwrite(fd, b'incorrect', 0)
                finally:
                    os.close(fd)
            return result

        self.pass_patch.side_effect = corrupt
        report = self.backup(status=4)
        metadata = json.loads((Path(report['archive']) / 'metadata.json').read_text())
        self.assertEqual(metadata['status'], 'incomplete')
        self.assertIn('sample differs', metadata['dump_attempts'][-1]['error'])
        self.assertIn('sample differs', report['error'])

    def test_no_initial_readable_fingerprints_prevents_complete_claim(self):
        for sample in self.identity['samples']:
            sample['sha256'] = None
        report = self.backup(status=4)
        self.assertEqual(report['status'], 'incomplete')

    def test_malformed_saved_identity_fails_cleanly(self):
        self.partial = True
        path = Path(self.backup(status=4)['archive'])
        metadata = json.loads((path / 'metadata.json').read_text())
        metadata['iso_acquisition'] = []
        (path / 'metadata.json').write_text(json.dumps(metadata))
        self.resume(path, status=2)

    @unittest.skipUnless(REAL_DDRESCUE, 'Set CDARCHIVE_TEST_DDRESCUE or install GNU ddrescue for integration')
    def test_real_ddrescue_regular_source_acquisition_and_partial_resume(self):
        # Hardware validation remains mocked; the process, command, image/map and resume are real.
        # Restore functions from a fresh module namespace, without mutating shared mocks.
        original = runpy.run_path(str(COMMAND.resolve().with_name('cdarchive_iso.py')))
        with patch.object(ISO, 'backend', side_effect=lambda *args: original['backend'](
                REAL_DDRESCUE, CLI['run_probe'], 10)), \
                patch.object(ISO, 'run_pass', side_effect=original['run_pass']):
            path = Path(self.backup()['archive'])
            self.assertEqual((path / ISO.IMAGE).read_bytes(), self.data)
            self.cli('verify', path, '--json')
        self.partial = True
        partial = Path(self.backup(status=4)['archive'])
        prefix = (partial / ISO.IMAGE).read_bytes()
        with patch.object(ISO, 'backend', side_effect=lambda *args: original['backend'](
                REAL_DDRESCUE, CLI['run_probe'], 10)), \
                patch.object(ISO, 'run_pass', side_effect=original['run_pass']):
            self.resume(partial)
        self.assertEqual((partial / ISO.IMAGE).read_bytes(), self.data)
        self.assertTrue((partial / ISO.IMAGE).read_bytes().startswith(prefix))


class ProcessTests(unittest.TestCase):
    def test_drive_lock_serializes_separate_acquisitions(self):
        # Only the node type is faked; flock/open/close operate on a temporary inode.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'optical-node-fixture'
            path.touch()
            drive = {'device': str(path), 'mountpoints': []}
            with patch.object(ISO.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=0)):
                with ISO.source_device(drive):
                    with self.assertRaisesRegex(ARCHIVE.ArchiveError, 'busy'), ISO.source_device(drive):
                        self.fail('second acquisition acquired the same drive')
                with ISO.source_device(drive):
                    pass

    def test_missing_source_permission_fails_before_scsi(self):
        with patch.object(ISO.os, 'open', side_effect=PermissionError('denied')), \
                patch.object(ISO, 'inspect_media') as probe, self.assertRaises(PermissionError):
            with ISO.source_device({'device': '/dev/synthetic', 'mountpoints': []}):
                self.fail('unreadable source accepted')
        probe.assert_not_called()

    def test_stuck_backend_refuses_sealing(self):
        with tempfile.TemporaryDirectory() as temporary, ARCHIVE.open_directory(temporary) as root:
            process = Mock(pid=123)
            process.wait.side_effect = [KeyboardInterrupt, subprocess.TimeoutExpired('ddrescue', 10),
                                        subprocess.TimeoutExpired('ddrescue', 5), subprocess.TimeoutExpired('ddrescue', 5)]
            process.poll.return_value = None
            with patch.object(ISO.subprocess, 'Popen', return_value=process), \
                    patch.object(ISO.os, 'killpg') as kill, self.assertRaises(ISO.BackendStillRunning):
                ISO.run_pass(['ddrescue'], root, root, 'pass.log')
            self.assertEqual([call.args[1] for call in kill.call_args_list],
                             [signal.SIGINT, signal.SIGTERM, signal.SIGKILL])

    def test_source_rejects_regular_file_and_mounted_device(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'not-a-block-device'
            path.touch()
            for mounts in ([], ['/media/disc']):
                with self.assertRaises(ARCHIVE.ArchiveError), ISO.source_device({'device': str(path), 'mountpoints': mounts}):
                    self.fail('should not yield')

    def test_signal_cleanup_stops_process_group_and_retains_log(self):
        with tempfile.TemporaryDirectory() as temporary, ARCHIVE.open_directory(temporary) as root:
            process = Mock(pid=123)
            process.wait.side_effect = [KeyboardInterrupt, 0]
            process.poll.side_effect = [None, 0]
            with patch.object(ISO.subprocess, 'Popen', return_value=process) as popen, \
                    patch.object(ISO.os, 'killpg') as kill, self.assertRaises(KeyboardInterrupt):
                ISO.run_pass(['ddrescue'], root, root, 'pass.log')
            kill.assert_called_once_with(123, signal.SIGINT)
            self.assertTrue(popen.call_args.kwargs['start_new_session'])
            self.assertNotIn('shell', popen.call_args.kwargs)
            self.assertTrue((Path(temporary) / 'pass.log').exists())


if __name__ == '__main__':
    unittest.main()
