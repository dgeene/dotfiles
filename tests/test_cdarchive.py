"""Read-only preparation tests. All optical device and media probes are mocked."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch


COMMAND = Path(__file__).resolve().parents[1] / 'bin/cdarchive'
MODULE = runpy.run_path(str(COMMAND))


def result(stdout='', code=0, stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


def optical(name='/dev/test-optical', **values):
    return dict(name=name, type='rom', model='Synthetic drive', rev='1.0',
                size=123456, ro=True, mountpoints=[None], **values)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root / 'config')})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = MODULE['main'](list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def discover(self, nodes):
        with patch('shutil.which', return_value='/tools/lsblk'), \
                patch('platform.system', return_value='Linux'), \
                patch('subprocess.run', return_value=result(json.dumps({'blockdevices': nodes}))) as run:
            drives = MODULE['discover_drives'](7)
        self.assertEqual(run.call_args.kwargs['timeout'], 7)
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertNotIn('shell', run.call_args.kwargs)
        return drives

    def test_only_optical_devices_including_nested_and_duplicate_entries(self):
        drives = self.discover([{'name': '/dev/disk', 'type': 'disk', 'children': [optical()]},
                                optical(), {'name': '/dev/partition', 'type': 'part'}])
        self.assertEqual(len(drives), 1)
        self.assertEqual(drives[0]['device'], '/dev/test-optical')
        self.assertEqual(drives[0]['mountpoints'], [])
        self.assertTrue(drives[0]['read_only'])

    def test_mounts_and_empty_drive_are_preserved(self):
        node = optical()
        node.update(size=0, mountpoints=['/media/Disc', None])
        drive = self.discover([node])[0]
        self.assertEqual(drive['mountpoints'], ['/media/Disc'])
        self.assertEqual(drive['size_bytes'], 0)

    def test_invalid_discovery_fails_closed(self):
        for nodes in (None, [None], [dict(type='rom')],
                      [dict(optical(), mountpoints='/media/disc')],
                      [dict(optical(), name='relative')], [dict(optical(), size=-1)],
                      [dict(optical(), ro='false')]):
            with self.subTest(nodes=nodes), self.assertRaisesRegex(MODULE['ArchiveError'], 'Invalid lsblk'):
                self.discover(nodes)

    def test_malformed_json_and_failed_lsblk(self):
        for reply in (result('not json'), result(stderr='unknown column', code=1)):
            with patch('shutil.which', return_value='/tools/lsblk'), \
                    patch('platform.system', return_value='Linux'), \
                    patch('subprocess.run', return_value=reply), \
                    self.assertRaises(MODULE['ArchiveError']):
                MODULE['discover_drives'](1)

    def test_missing_lsblk_exit_code(self):
        with patch('platform.system', return_value='Linux'), patch('shutil.which', return_value=None):
            code, _, error = self.invoke('drives')
        self.assertEqual(code, 3)
        self.assertIn('util-linux', error)

    def test_non_linux_error(self):
        with patch('platform.system', return_value='Darwin'):
            code, _, error = self.invoke('drives')
        self.assertEqual(code, 1)
        self.assertIn('Linux only', error)

    def test_ambiguity_and_no_drives(self):
        for drives, expected in (([], 1), ([{}, {}], 2)):
            with self.assertRaises(MODULE['ArchiveError']) as raised:
                MODULE['select_drive'](drives, None)
            self.assertEqual(raised.exception.code, expected)

    def test_reject_regular_file_even_when_lsblk_claims_optical(self):
        source = self.root / 'regular'
        source.touch()
        with self.assertRaisesRegex(MODULE['ArchiveError'], 'Not an optical block device'):
            MODULE['select_drive']([{'device': str(source)}], str(source))

    def test_symlink_resolves_to_validated_optical_block_device(self):
        source = self.root / 'synthetic-device'
        source.touch()
        link = self.root / 'cdrom'
        link.symlink_to(source)
        original_stat = Path.stat

        def fake_stat(path, *args, **kwargs):
            observed = original_stat(path, *args, **kwargs)
            if path == source:
                values = list(observed)
                values[0] = stat.S_IFBLK | 0o600
                return os.stat_result(values)
            return observed

        with patch.object(Path, 'stat', fake_stat):
            selected = MODULE['select_drive']([{'device': str(source)}], str(link))
        self.assertEqual(selected['device'], str(source))

    def test_reject_unlisted_block_device(self):
        source = self.root / 'synthetic-disk'
        source.touch()
        with patch('stat.S_ISBLK', return_value=True), \
                self.assertRaisesRegex(MODULE['ArchiveError'], 'TYPE rom'):
            MODULE['select_drive']([], str(source))

    def test_reject_missing_device_and_symlink_loop(self):
        loop = self.root / 'loop'
        loop.symlink_to(loop)
        for path in (self.root / 'missing', loop):
            with self.subTest(path=path), self.assertRaises(MODULE['ArchiveError']):
                MODULE['select_drive']([], str(path))

    def test_xdg_config_optional_and_no_directories_created(self):
        data, path = MODULE['load_config']()
        self.assertEqual(data, {})
        self.assertEqual(path, self.root / 'config/cdarchive/config.json')
        self.assertFalse(path.parent.exists())

    def test_configuration_errors(self):
        path = self.root / 'settings.json'
        for content in ('{', '[]', '{"unknown": 1}', '{"backend": "other"}',
                        '{"device": ""}', '{"output": 1}', '{"probe_timeout": true}',
                        '{"probe_timeout": 0}', '{"probe_timeout": 61}'):
            path.write_text(content)
            code, _, error = self.invoke('--config', str(path), 'drives')
            self.assertEqual(code, 2, error)
        with self.assertRaises(MODULE['ArchiveError']) as raised:
            MODULE['load_config'](self.root / 'missing')
        self.assertEqual(raised.exception.code, 2)

    def test_cli_overrides_config_and_common_flags_work_on_either_side(self):
        path = self.root / 'settings.json'
        path.write_text(json.dumps({'device': '/config-device', 'output': '/config-output',
                                    'backend': 'redumper', 'probe_timeout': 4}))
        # Patch globals on main: runpy returns a copy of the execution namespace.
        with patch.dict(MODULE['main'].__globals__, doctor=lambda args, config_path, timeout: (
                {'device': args.device, 'backend': args.backend, 'output': args.output,
                 'dry_run': args.dry_run, 'timeout': timeout}, 0)):
            code, output, error = self.invoke('--dry-run', '--config', str(path), 'doctor',
                                              '--device', '/cli-device', '--backend', 'ddrescue',
                                              '--non-interactive', '--json')
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output), dict(device='/cli-device', backend='ddrescue',
                                                   output='/config-output', dry_run=True, timeout=4))
        args = MODULE['parser']().parse_args(['drives', '--dry-run', '--config', str(path)])
        self.assertTrue(args.dry_run)
        self.assertEqual(args.config, str(path))

    def dependency(self, name, reply=None):
        with patch('shutil.which', return_value=f'/tools/{name}'), \
                patch('subprocess.run', return_value=reply):
            return MODULE['dependency_report'](MODULE['DEPENDENCIES'][name], 1)

    def test_dependency_states_and_identity(self):
        dependency = MODULE['DEPENDENCIES']['ddrescue']
        with patch('shutil.which', return_value=None), patch('subprocess.run') as run:
            report = MODULE['dependency_report'](dependency, 1)
        self.assertEqual(report['status'], 'missing')
        run.assert_not_called()
        self.assertEqual(self.dependency('ddrescue', result('GNU ddrescue 1.29'))['status'], 'installed')
        self.assertEqual(self.dependency('ddrescue', result('dd_rescue 1.0'))['status'], 'unsupported')
        self.assertEqual(self.dependency('ddrescue', result(code=1))['status'], 'unusable')
        self.assertEqual(self.dependency('ddrescue', result())['status'], 'unusable')

    def test_timeout_and_execution_errors(self):
        for error in (subprocess.TimeoutExpired('redumper', 1), PermissionError('denied')):
            with patch('shutil.which', return_value='/tools/redumper'), \
                    patch('subprocess.run', side_effect=error):
                report = MODULE['dependency_report'](MODULE['DEPENDENCIES']['redumper'], 1)
            self.assertEqual(report['status'], 'unusable')

    def test_lsblk_capability_check(self):
        for help_text, status in (('--json --bytes --paths MOUNTPOINTS', 'installed'),
                                  ('--json --bytes --paths MOUNTPOINT', 'unsupported')):
            with patch('shutil.which', return_value='/tools/lsblk'), patch('subprocess.run', side_effect=[
                    result('lsblk from util-linux 2.39.3'), result(help_text)]):
                report = MODULE['dependency_report'](MODULE['DEPENDENCIES']['lsblk'], 1)
            self.assertEqual(report['status'], status)

    def test_optional_dependencies_do_not_block_doctor(self):
        def fake_report(dependency, timeout):
            return {'name': dependency.name, 'status': 'installed' if dependency.name == 'lsblk' else 'missing'}
        with patch.dict(MODULE['doctor'].__globals__, dependency_report=fake_report,
                        discover_drives=lambda timeout: []):
            code, output, _ = self.invoke('doctor', '--json')
            required_code, _, _ = self.invoke('doctor', '--backend', 'redumper', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(required_code, 3)
        self.assertIn('No optical drives', ' '.join(json.loads(output)['warnings']))

    def test_destination_no_writes_and_rejects_files_symlinks_and_traversal(self):
        output = self.root / 'future/archive'
        report = MODULE['output_report'](output)
        self.assertEqual(report['checked_ancestor'], str(self.root))
        self.assertFalse(output.parent.exists())
        file = self.root / 'file'
        file.touch()
        link = self.root / 'link'
        link.symlink_to(self.root, target_is_directory=True)
        dangling = self.root / 'dangling'
        dangling.symlink_to(self.root / 'missing')
        for path in (file, file / 'archive', link / 'archive', dangling, self.root / '../archive',
                     Path('/dev/null')):
            with self.subTest(path=path), self.assertRaises(MODULE['ArchiveError']):
                MODULE['output_report'](path)

    def test_destination_permission_report(self):
        with patch('os.access', return_value=False):
            report = MODULE['output_report'](self.root)
        self.assertFalse(report['writable'])

    def test_inspection_does_not_infer_media_from_iso9660(self):
        drive = self.discover([dict(optical(), mountpoints=['/media/Disc'])])[0]
        with patch('os.access', return_value=True), patch('shutil.which', return_value='/tools/blkid'), \
                patch('subprocess.run', return_value=result('LABEL=Example\nTYPE=iso9660\n')) as run:
            report = MODULE['inspect_drive'](drive, 3)
        self.assertEqual(report['filesystem_type'], 'iso9660')
        self.assertEqual(report['volume_label'], 'Example')
        self.assertIsNone(report['media_type'])
        self.assertIsNone(report['track_layout'])
        self.assertTrue(any('Unmount' in warning for warning in report['warnings']))
        self.assertIn('--probe', run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-1], drive['device'])

    def test_inspection_no_permission_does_not_probe(self):
        with patch('os.access', return_value=False), patch('subprocess.run') as run, \
                self.assertRaisesRegex(MODULE['ArchiveError'], 'not readable'):
            MODULE['inspect_drive']({'device': '/dev/test-optical'}, 1)
        run.assert_not_called()

    def test_optional_probe_missing_failure_or_timeout_stays_unknown(self):
        drive = self.discover([optical()])[0]
        for executable, reply, error in ((None, None, None), ('/tools/blkid', result(code=2), None),
                                         ('/tools/blkid', None, subprocess.TimeoutExpired('blkid', 1))):
            with patch('os.access', return_value=True), patch('shutil.which', return_value=executable), \
                    patch('subprocess.run', return_value=reply, side_effect=error):
                report = MODULE['inspect_drive'](drive, 1)
            self.assertIsNone(report['volume_label'])
            self.assertGreater(len(report['warnings']), 1)

    def test_interruption_exit(self):
        with patch.dict(MODULE['main'].__globals__, discover_drives=lambda timeout: (_ for _ in ()).throw(
                KeyboardInterrupt())):
            code, _, error = self.invoke('drives')
        self.assertEqual(code, 130)
        self.assertIn('staging files are retained', error)

    def test_help_version_and_future_commands(self):
        for args, code in ((['--help'], 0), (['--version'], 0), (['backup'], 2),
                           (['doctor', '--backend', 'unknown'], 2)):
            reply = subprocess.run([str(COMMAND), *args], capture_output=True, text=True)
            self.assertEqual(reply.returncode, code, reply.stderr)
        self.assertFalse((self.root / 'config').exists())


if __name__ == '__main__':
    unittest.main()
