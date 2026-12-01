"""Synthetic archive lifecycle tests; no optical hardware or imaging programs."""

import contextlib
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


COMMAND = Path(__file__).resolve().parents[1] / 'bin/cdarchive'
MODULE = runpy.run_path(str(COMMAND))
ARCHIVE = importlib.import_module('cdarchive_archive')


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.env = patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.root / 'config')})
        self.env.start()
        self.addCleanup(self.env.stop)

    def cli(self, *args, status=0):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = MODULE['main']([str(arg) for arg in args])
        self.assertEqual(code, status, output.getvalue() + errors.getvalue())
        return json.loads(output.getvalue()) if output.getvalue().strip() else errors.getvalue()

    def init(self, *args):
        report = self.cli('init', '--title', 'Example disc', '--output', self.root / 'archives',
                          '--json', *args)
        return Path(report['archive'])

    def prepared(self, *args):
        archive = self.init(*args)
        (archive / 'disc/Disc 01.bin').write_bytes(b'synthetic sectors' * 1024)
        (archive / 'logs/backend.log').write_text('Synthetic fixture, not a real dump.\n')
        return archive

    def sealed(self):
        archive = self.prepared()
        self.cli('finalize', archive, '--json', status=4)
        return archive

    def snapshot(self, archive):
        return {path.relative_to(archive).as_posix(): path.read_bytes()
                for path in archive.rglob('*') if path.is_file()}

    def test_init_metadata_unknowns_partial_dates_and_duplicate_titles(self):
        archive = self.init('--title', '../../Disque été / 01', '--category', 'magazine-demo',
                            '--date', '2001-07', '--publisher', 'Publisher', '--disc-number', '2',
                            '--part-number', 'P123', '--revision', 'B', '--condition', 'scratched',
                            '--notes', 'Label photographed\nKeep original')
        metadata = json.loads((archive / 'metadata.json').read_text())
        self.assertEqual(metadata['schema_version'], 1)
        self.assertEqual(metadata['publication_date'], '2001-07')
        self.assertEqual(metadata['status'], 'in_progress')
        self.assertIsNone(metadata['media']['track_layout'])
        self.assertIsNone(metadata['backend']['name'])
        self.assertIsNone(metadata['dump_timestamp'])
        self.assertEqual(metadata['operator_supplied']['revision'], 'B')
        self.assertTrue(metadata['created_at'].endswith('Z'))
        self.assertEqual(set(path.name for path in archive.iterdir()),
                         {'metadata.json', 'README.txt', 'disc', 'logs', 'scans'})
        other = self.init('--title', '../../Disque été / 01', '--category', 'magazine-demo')
        self.assertNotEqual(archive, other)
        self.assertEqual(archive.parent, other.parent)
        self.assertNotIn('..', archive.name)

    def test_init_dry_run_and_invalid_inputs_write_nothing(self):
        report = self.cli('init', '--title', 'Example', '--output', self.root / 'not-created',
                          '--dry-run', '--json')
        self.assertTrue(report['dry_run'])
        self.assertFalse((self.root / 'not-created').exists())
        for args in (('--date', '2001-02-30'), ('--date', '2001-13'), ('--disc-number', '0'),
                     ('--category', '../escape'), ('--title', ' ')):
            self.cli('init', '--title', 'Example', '--output', self.root / 'not-created', *args, status=2)
        self.assertFalse((self.root / 'not-created').exists())

    def test_missing_output_and_configured_output(self):
        self.cli('init', '--title', 'Example', status=2)
        config = self.root / 'settings.json'
        config.write_text(json.dumps({'output': str(self.root / 'configured')}))
        report = self.cli('--config', config, 'init', '--title', 'Example', '--json')
        self.assertTrue(Path(report['archive']).is_relative_to(self.root / 'configured'))

    def test_roundtrip_hashes_include_logs_scans_metadata_and_hidden_files(self):
        archive = self.prepared()
        (archive / 'scans/étiquette image.txt').write_text('synthetic scan')
        (archive / '.provenance').write_text('fixture')
        result = self.cli('finalize', archive, '--json', status=4)
        self.assertEqual(result['status'], 'needs_review')
        before = self.snapshot(archive)
        report = self.cli('verify', archive, '--json', status=4)
        self.assertEqual(report['fixity'], 'matches')
        self.assertEqual(report['acquisition'], 'not_verified')
        self.assertEqual(report['independent_verification'], 'not_performed')
        self.assertEqual(before, self.snapshot(archive))
        manifest = ARCHIVE.parse_manifest((archive / 'SHA256SUMS').read_bytes())
        self.assertEqual(set(manifest), set(before) - {'SHA256SUMS'})
        for name, digest in manifest.items():
            self.assertEqual(hashlib.sha256(before[name]).hexdigest(), digest)
        if shutil.which('sha256sum'):
            checked = subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=archive,
                                     text=True, capture_output=True)
            self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_empty_and_unsealed_archives_remain_incomplete(self):
        archive = self.init()
        self.cli('finalize', archive, status=4)
        self.assertFalse((archive / 'SHA256SUMS').exists())
        report = self.cli('verify', archive, '--json', status=4)
        self.assertEqual(report['fixity'], 'unavailable')
        (archive / 'disc/empty.iso').touch()
        self.cli('finalize', archive, status=4)

    def test_finalization_dry_run_is_read_only_and_refuses_reseal(self):
        archive = self.prepared()
        before = self.snapshot(archive)
        report = self.cli('finalize', archive, '--dry-run', '--json', status=4)
        self.assertEqual(report['manifest'], 'would_create')
        self.assertEqual(before, self.snapshot(archive))
        self.cli('finalize', archive, '--status', 'incomplete', '--json', status=4)
        before = self.snapshot(archive)
        self.cli('finalize', archive, status=2)
        self.assertEqual(before, self.snapshot(archive))
        self.assertEqual(json.loads(before['metadata.json'])['status'], 'incomplete')

    def test_preserves_failed_acquisition_and_independent_evidence(self):
        archive = self.prepared()
        path = archive / 'metadata.json'
        metadata = json.loads(path.read_text())
        metadata['verification']['acquisition'] = {'status': 'failed', 'evidence': ['unrecovered sectors']}
        metadata['verification']['independent'] = {'status': 'mismatch', 'evidence': ['different track hash']}
        path.write_text(json.dumps(metadata))
        self.cli('finalize', archive, '--status', 'incomplete', '--json', status=4)
        after = json.loads(path.read_text())
        self.assertEqual(after['verification'], metadata['verification'])

    def test_verify_no_dependencies_configuration_or_writes(self):
        archive = self.sealed()
        settings = self.root / 'config/cdarchive'
        settings.mkdir(parents=True)
        (settings / 'config.json').write_text('invalid config')
        before = self.snapshot(archive)
        with patch('subprocess.run', side_effect=AssertionError('external tool invoked')), \
                patch('shutil.which', side_effect=AssertionError('dependency check invoked')):
            report = self.cli('verify', archive, '--dry-run', '--json', status=4)
        self.assertEqual(report['fixity'], 'matches')
        self.assertEqual(before, self.snapshot(archive))

    def test_corruption_missing_and_additions_reported_separately(self):
        archive = self.sealed()
        saved = (archive / 'SHA256SUMS').read_bytes()
        (archive / 'disc/Disc 01.bin').write_bytes(b'corrupt')
        (archive / 'logs/backend.log').unlink()
        (archive / 'scans/new.txt').write_text('new')
        report = self.cli('verify', archive, '--json', status=5)
        self.assertEqual(report['changed'], ['disc/Disc 01.bin'])
        self.assertEqual(report['missing'], ['logs/backend.log'])
        self.assertEqual(report['unexpected'], ['scans/new.txt'])
        self.assertEqual(report['acquisition'], 'unknown')
        self.assertEqual(saved, (archive / 'SHA256SUMS').read_bytes())

    def test_additions_refresh_retains_old_manifest_and_audit(self):
        archive = self.sealed()
        saved = (archive / 'SHA256SUMS').read_bytes()
        (archive / 'scans/new.txt').write_text('scan fixture')
        report = self.cli('verify', archive, '--json', status=4)
        self.assertEqual(report['fixity'], 'matches')
        self.assertEqual(report['unexpected'], ['scans/new.txt'])
        before = self.snapshot(archive)
        self.cli('manifest-refresh', archive, '--reason', 'Added label scan', '--dry-run', '--json', status=4)
        self.assertEqual(before, self.snapshot(archive))
        report = self.cli('manifest-refresh', archive, '--reason', 'Added label scan', '--json', status=4)
        history = archive / report['history']
        self.assertEqual(saved, (history / 'SHA256SUMS').read_bytes())
        event = json.loads((history / 'event.json').read_text())
        self.assertEqual(event['reason'], 'Added label scan')
        self.assertEqual(event['added_files'], ['scans/new.txt'])
        self.assertEqual(event['new_manifest_sha256'], hashlib.sha256((archive / 'SHA256SUMS').read_bytes()).hexdigest())
        report = self.cli('verify', archive, '--json', status=4)
        self.assertEqual(report['unexpected'], [])
        before = self.snapshot(archive)
        result = self.cli('manifest-refresh', archive, '--reason', 'No additions', '--json', status=4)
        self.assertEqual(result['manifest'], 'unchanged')
        self.assertEqual(before, self.snapshot(archive))

    def test_refresh_never_rebaselines_corruption_or_deletion(self):
        for operation in ('corrupt', 'delete'):
            archive = self.sealed()
            path = archive / 'disc/Disc 01.bin'
            path.write_bytes(b'bad') if operation == 'corrupt' else path.unlink()
            before = self.snapshot(archive)
            self.cli('manifest-refresh', archive, '--reason', 'Should fail', status=5)
            self.assertEqual(before, self.snapshot(archive))
            self.assertFalse((archive / ARCHIVE.HISTORY).exists())

    def test_malicious_and_duplicate_manifest_paths(self):
        archive = self.sealed()
        manifest = archive / 'SHA256SUMS'
        saved = manifest.read_bytes()
        digest = '0' * 64
        for name in ('../outside', '/etc/passwd', 'disc/../../outside', 'disc//a', './metadata.json',
                     'disc/a\\b', 'C:/outside', 'disc/line\nbreak', 'SHA256SUMS',
                     '.cdarchive-history/old', 'metadata.json'):
            with self.subTest(name=name):
                manifest.write_bytes(saved + f'{digest}  {name}\n'.encode())
                report = self.cli('verify', archive, '--json', status=2)
                self.assertEqual(report['fixity'], 'error')
        manifest.write_text('not a checksum\n')
        self.cli('verify', archive, '--json', status=2)
        manifest.write_text('')
        self.cli('verify', archive, '--json', status=2)

    def test_symlinks_hardlinks_special_files_and_bad_names_are_rejected(self):
        outside = self.root / 'outside'
        outside.write_text('unrelated')
        for kind in ('file-symlink', 'directory-symlink', 'hardlink', 'fifo', 'newline', 'backslash'):
            archive = self.prepared()
            target = archive / 'scans/unsafe'
            if kind == 'file-symlink':
                target.symlink_to(outside)
            elif kind == 'directory-symlink':
                target.symlink_to(self.root, target_is_directory=True)
            elif kind == 'hardlink':
                os.link(outside, target)
            elif kind == 'fifo':
                os.mkfifo(target)
            else:
                target = archive / ('scans/line\nbreak' if kind == 'newline' else 'scans/a\\b')
                target.write_text('bad filename')
            with self.subTest(kind=kind):
                self.cli('finalize', archive, status=2)
                self.assertFalse((archive / 'SHA256SUMS').exists())
            target.unlink()
        self.assertEqual(outside.read_text(), 'unrelated')

    def test_archive_root_symlink_and_output_symlink_are_not_followed(self):
        archive = self.sealed()
        alias = self.root / 'alias'
        alias.symlink_to(archive, target_is_directory=True)
        self.cli('verify', alias, '--json', status=1)
        self.cli('init', '--title', 'Example', '--output', alias, status=1)

    def test_recursive_continues_after_bad_archive_and_does_not_follow_symlinks(self):
        valid, bad, unsealed = self.sealed(), self.sealed(), self.init()
        (bad / 'disc/Disc 01.bin').write_bytes(b'bad')
        link = self.root / 'archives/escape'
        link.symlink_to(self.root, target_is_directory=True)
        report = self.cli('verify', self.root / 'archives', '--recursive', '--json', status=5)
        by_path = {item['archive']: item for item in report['archives']}
        self.assertEqual(by_path[str(valid)]['fixity'], 'matches')
        self.assertEqual(by_path[str(bad)]['fixity'], 'mismatch')
        self.assertEqual(by_path[str(unsealed)]['fixity'], 'unavailable')
        self.assertEqual(by_path[str(link)]['fixity'], 'error')
        self.cli('verify', self.root / 'config', '--recursive', '--json', status=1)
        empty = self.root / 'empty'
        empty.mkdir()
        self.cli('verify', empty, '--recursive', status=2)

    def test_read_only_copy_and_renamed_archive_can_be_verified(self):
        source = self.sealed()
        copy = self.root / 'copied-disc'
        shutil.copytree(source, copy)
        for path in copy.rglob('*'):
            path.chmod(0o500 if path.is_dir() else 0o400)
        copy.chmod(0o500)
        try:
            report = self.cli('verify', copy, '--json', status=4)
            self.assertEqual(report['fixity'], 'matches')
        finally:
            copy.chmod(0o700)
            for path in copy.rglob('*'):
                path.chmod(0o700 if path.is_dir() else 0o600)

    def test_unsupported_schema_and_false_complete_claim_fail(self):
        archive = self.prepared()
        path = archive / 'metadata.json'
        original = json.loads(path.read_text())
        for updates in ({'schema_version': 2}, {'status': 'complete'}, {'verification': []},
                        {'media': {}}, {'title': 5}):
            path.write_text(json.dumps({**original, **updates}))
            self.cli('finalize', archive, status=2)
            self.assertFalse((archive / 'SHA256SUMS').exists())

    def test_recorded_complete_result_is_distinct_from_independent_verification(self):
        archive = self.prepared()
        metadata = json.loads((archive / 'metadata.json').read_text())
        metadata.update(status='complete', read_errors=0, recovery_status='complete', image_format='iso',
                        backend={'name': 'synthetic', 'version': 'fixture'}, dump_attempts=[{'fixture': True}])
        metadata['verification']['acquisition'] = {'status': 'verified', 'evidence': ['synthetic validation']}
        (archive / 'metadata.json').write_bytes(ARCHIVE.json_bytes(metadata))
        with ARCHIVE.open_directory(archive) as root:
            hashes = ARCHIVE.hash_inventory(root, ARCHIVE.inventory(root))
        (archive / 'SHA256SUMS').write_bytes(ARCHIVE.manifest_bytes(hashes))
        report = self.cli('verify', archive, '--json')
        self.assertEqual(report['acquisition'], 'verified')
        self.assertEqual(report['independent_verification'], 'not_performed')
        self.assertIn('recorded claims', report['limitations'])
        (archive / 'scans/addition').write_text('new')
        self.cli('verify', archive, '--json', status=4)

    def test_cooperative_writer_lock_prevents_finalization(self):
        archive = self.prepared()
        with ARCHIVE.locked_archive(archive, exclusive=True):
            error = self.cli('finalize', archive, status=1)
        self.assertIn('busy', error)
        self.assertFalse((archive / 'SHA256SUMS').exists())

    def test_interrupted_manifest_publish_retains_payload_and_can_retry(self):
        archive = self.prepared()
        original = ARCHIVE.atomic_write

        def interrupt(root, name, content, replace=False):
            if name == 'SHA256SUMS':
                raise KeyboardInterrupt
            return original(root, name, content, replace)

        with patch.object(ARCHIVE, 'atomic_write', side_effect=interrupt):
            self.cli('finalize', archive, status=130)
        self.assertTrue((archive / 'disc/Disc 01.bin').is_file())
        self.assertFalse((archive / 'SHA256SUMS').exists())
        self.cli('verify', archive, '--json', status=4)
        self.cli('finalize', archive, '--json', status=4)

    def test_failed_refresh_keeps_previous_manifest_and_audit(self):
        archive = self.sealed()
        saved = (archive / 'SHA256SUMS').read_bytes()
        (archive / 'scans/addition').write_text('new')
        original = ARCHIVE.atomic_write

        def fail(root, name, content, replace=False):
            if name == 'SHA256SUMS' and replace:
                raise OSError('simulated disk full')
            return original(root, name, content, replace)

        with patch.object(ARCHIVE, 'atomic_write', side_effect=fail):
            self.cli('manifest-refresh', archive, '--reason', 'New scan', status=1)
        self.assertEqual(saved, (archive / 'SHA256SUMS').read_bytes())
        self.assertEqual(len(list((archive / ARCHIVE.HISTORY).glob('*/event.json'))), 1)
        self.cli('manifest-refresh', archive, '--reason', 'Retry new scan', '--json', status=4)

    def test_changes_during_hashing_prevent_manifest_publication(self):
        archive = self.prepared()
        original = ARCHIVE.read_file

        def change(root, name, **kwargs):
            value = original(root, name, **kwargs)
            if name == 'disc/Disc 01.bin':
                (archive / 'disc/Disc 01.bin').write_bytes(b'changed during hashing')
            return value

        with patch.object(ARCHIVE, 'read_file', side_effect=change):
            self.cli('finalize', archive, status=1)
        self.assertFalse((archive / 'SHA256SUMS').exists())

    def test_abandoned_temporary_file_requires_review(self):
        archive = self.prepared()
        (archive / '.cdarchive-tmp-interrupted').write_text('partial write')
        self.cli('finalize', archive, status=2)
        self.assertTrue((archive / '.cdarchive-tmp-interrupted').exists())

    def test_exact_identifier_collision_never_overwrites(self):
        with patch.object(ARCHIVE.uuid, 'uuid4', return_value=SimpleNamespace(hex='a' * 32)):
            archive = self.init()
            before = self.snapshot(archive)
            self.cli('init', '--title', 'Example disc', '--output', self.root / 'archives', status=1)
        self.assertEqual(before, self.snapshot(archive))

    def test_metadata_duplicate_keys_and_non_json_constants_are_rejected(self):
        archive = self.prepared()
        path = archive / 'metadata.json'
        saved = path.read_text()
        path.write_text(saved.rstrip()[:-1] + ', "schema_version": 1}')
        self.cli('finalize', archive, status=2)
        metadata = json.loads(saved)
        metadata['media']['track_layout'] = {'value': float('nan')}
        path.write_text(json.dumps(metadata))
        self.cli('finalize', archive, status=2)
        self.assertFalse((archive / 'SHA256SUMS').exists())

    def test_failed_exclusive_manifest_publication_cleans_only_own_temporary(self):
        archive = self.prepared()
        original = os.link

        def fail(source, destination, **kwargs):
            if destination == 'SHA256SUMS':
                raise OSError('simulated disk full')
            return original(source, destination, **kwargs)

        with patch('os.link', side_effect=fail):
            self.cli('finalize', archive, status=1)
        self.assertFalse((archive / 'SHA256SUMS').exists())
        self.assertFalse(list(archive.glob('.cdarchive-tmp-*')))
        self.assertTrue((archive / 'disc/Disc 01.bin').exists())
        self.cli('finalize', archive, '--json', status=4)

    def test_installed_symlink_loads_module_and_streams_multichunk_payload(self):
        archive = self.prepared()
        payload = archive / 'disc/large.bin'
        payload.write_bytes(b'fixture' * 500000)
        installed = self.root / 'installed-command'
        installed.symlink_to(COMMAND)
        result = subprocess.run([str(installed), 'finalize', str(archive), '--json'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 4, result.stderr)
        manifest = ARCHIVE.parse_manifest((archive / 'SHA256SUMS').read_bytes())
        self.assertEqual(manifest['disc/large.bin'], hashlib.sha256(payload.read_bytes()).hexdigest())
        result = subprocess.run([str(installed), 'verify', str(archive), '--json'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertEqual(json.loads(result.stdout)['fixity'], 'matches')

    def test_metadata_and_manifest_limits_are_enforced(self):
        archive = self.prepared()
        path = archive / 'metadata.json'
        saved = path.read_bytes()
        path.write_bytes(b' ' * (1024 * 1024 + 1))
        self.cli('finalize', archive, status=2)
        path.write_bytes(saved)
        self.cli('finalize', archive, '--json', status=4)
        with (archive / 'SHA256SUMS').open('wb') as stream:
            stream.truncate(16 * 1024 * 1024 + 1)
        self.cli('verify', archive, '--json', status=2)


if __name__ == '__main__':
    unittest.main()
