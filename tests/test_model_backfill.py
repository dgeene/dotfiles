"""Companion safety, hash binding, recovery and catalog tests; no model execution."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader('model_backfill', str(Path(__file__).resolve().parents[1] / 'scripts/ai/backfill-hf-model'))
spec = importlib.util.spec_from_loader(loader.name, loader)
backfill = importlib.util.module_from_spec(spec)
loader.exec_module(backfill)
archive = backfill.archive
catalog = backfill.catalog
SHA = 'a' * 40


class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.storage = Path(self.temp.name) / 'storage'
        self.root = self.storage / 'source/huggingface/owner/model' / SHA
        self.root.mkdir(parents=True)
        for name, value in {'model.safetensors': b'weights', 'config.json': b'{"architectures":["TextModel"]}',
                            'tokenizer.json': b'{}', 'README.md': b'---\nbase_model:\n- owner/ancestor\nlibrary_name: transformers\npipeline_tag: text-generation\nlicense: apache-2.0\n---\nModel card\n'}.items():
            (self.root / name).write_bytes(value)
        self.args = SimpleNamespace(hf_repo='owner/model', snapshot_commit=SHA, snapshot_layout='source', conversion_name=None)
        archive.seal_snapshot(self.root, self.args, request={'base_snapshots': []})
        self.original = archive.inventory(self.root)
        self.report = Path(self.temp.name) / 'verification.jsonl'
        manifest = archive.read_json(self.root / archive.SNAPSHOT)
        self.result = {'event': 'snapshot_complete', 'snapshot': self.root.relative_to(self.storage).as_posix(),
                       'snapshot_sha256': archive.sha256_file(self.root / archive.SNAPSHOT),
                       'internal_integrity': 'verified', 'errors': [], 'files': len(manifest['files']) + 1,
                       'time': '2026-12-18T23:00:00+00:00'}
        self.write_report()

    def write_report(self):
        self.report.write_text(json.dumps(self.result) + '\n' + json.dumps({'event': 'finished'}) + '\n')

    def create(self, **kwargs):
        return backfill.backfill(self.storage, self.root, report=self.report, **kwargs)

    def baseline(self):
        relative = self.root.relative_to(self.storage)
        path = self.storage / 'metadata/checksums' / relative.parent / (relative.name + '.sha256')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(archive.checksum_text(archive.inventory(self.root)))
        return path

    def test_historical_evidence_recovery_and_hash_bound_bundle(self):
        bundle = self.create()
        value = backfill.verify_bundle(bundle)
        self.assertEqual(value['snapshot_sha256'], self.result['snapshot_sha256'])
        self.assertEqual(bundle.parent.name, value['snapshot_sha256'])
        self.assertEqual(value['integrity']['status'], 'historical_verification_report')
        self.assertEqual(value['external_baseline']['status'], 'missing')
        self.assertEqual(value['inference'], 'untested')
        self.assertEqual(archive.inventory(self.root), self.original)
        self.assertFalse((self.root / 'archive-provenance/runtime.json').exists())
        runtime = archive.read_json(bundle / archive.RUNTIME_MANIFEST)
        self.assertEqual(runtime['relationships'][0]['relationship'], 'ancestry')
        self.assertEqual(runtime['declared_task'], 'text-generation')
        self.assertIn('not this companion', (bundle / 'RUNNING.md').read_text())
        guide = next((bundle / 'archive-provenance/runtime/artifacts').glob('*/RUNNING.md'))
        self.assertIn('AutoModelForCausalLM', guide.read_text())
        recovery = archive.read_json(bundle / 'metadata-recovery.json')
        self.assertEqual(recovery['effective_metadata']['cardData']['license'], 'apache-2.0')

    def test_same_historical_inputs_reuse_identical_bundle(self):
        first = self.create()
        before = archive.inventory(first)
        self.assertEqual(self.create(), first)
        self.assertEqual(archive.inventory(first), before)

    def test_default_rehashes_weights_and_records_creation_check(self):
        bundle = backfill.backfill(self.storage, self.root)
        value = backfill.verify_bundle(bundle)
        self.assertEqual(value['integrity']['status'], 'verified_at_creation')
        (self.root / 'model.safetensors').write_bytes(b'corrupt')
        with self.assertRaisesRegex(SystemExit, 'snapshot verification failed'):
            backfill.backfill(self.storage, self.root)

    def test_no_weight_reads_when_using_historical_report(self):
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path.suffix in catalog.WEIGHTS:
                self.fail('Model weights read despite explicit historical-evidence option')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded):
            bundle = self.create()
        self.assertEqual(backfill.verify_bundle(bundle)['integrity']['status'], 'historical_verification_report')

    def test_external_baseline_checked_never_recreated_or_replaced(self):
        path = self.baseline()
        bundle = self.create()
        self.assertEqual(backfill.verify_bundle(bundle)['external_baseline']['status'], 'matches_sealed_inventory')
        path.write_text('wrong baseline')
        with self.assertRaisesRegex(ValueError, 'baseline differs'):
            self.create()
        self.assertEqual(path.read_text(), 'wrong baseline')

    def test_missing_baseline_stays_missing(self):
        self.create()
        self.assertFalse((self.storage / 'metadata/checksums').exists())

    def test_wrong_sha_failed_unfinished_duplicate_or_count_report_rejected(self):
        for field, value in (('snapshot_sha256', 'f' * 64), ('internal_integrity', 'failed'),
                             ('files', 0), ('errors', ['bad'])):
            with self.subTest(field=field):
                original = dict(self.result)
                self.result[field] = value
                self.write_report()
                with self.assertRaisesRegex(ValueError, 'does not match'):
                    self.create()
                self.result = original
        self.report.write_text(json.dumps(self.result) + '\n')
        with self.assertRaisesRegex(ValueError, 'completed run'):
            self.create()
        self.report.write_text((json.dumps(self.result) + '\n') * 2 + '{"event":"finished"}\n')
        with self.assertRaisesRegex(ValueError, 'one matching'):
            self.create()

    def test_changed_metadata_rejected_even_with_prior_verification(self):
        (self.root / 'config.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'metadata hash mismatch'):
            self.create()

    def test_extra_file_or_symlink_rejected(self):
        extra = self.root / 'extra'
        extra.write_text('extra')
        with self.assertRaisesRegex(ValueError, 'missing or extra'):
            self.create()
        extra.unlink()
        extra.symlink_to(self.report)
        with self.assertRaisesRegex(SystemExit, 'regular files'):
            self.create()

    def test_unsafe_inventory_path_rejected(self):
        path = self.root / archive.SNAPSHOT
        value = archive.read_json(path)
        value['files']['../escape.json'] = 'b' * 64
        path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            self.create()

    def test_companion_tampering_or_missing_sidecar_rejected(self):
        bundle = self.create()
        guide = bundle / 'RUNNING.md'
        original = guide.read_bytes()
        guide.write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'contents failed'):
            backfill.verify_bundle(bundle)
        with self.assertRaisesRegex(ValueError, 'file hashes differ'):
            catalog.scan_root(self.storage, 'Local')
        guide.write_bytes(original)
        bundle.with_name(bundle.name + '.sha256').unlink()
        with self.assertRaisesRegex(ValueError, 'checksum sidecar'):
            backfill.verify_bundle(bundle)

    def test_symlink_companion_parent_rejected(self):
        parent = self.storage / 'metadata'
        parent.symlink_to(Path(self.temp.name), target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'must not be symlinks'):
            self.create()

    def test_catalog_links_companion_without_weight_reads(self):
        bundle = self.create()
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path.suffix in catalog.WEIGHTS:
                self.fail('Catalog read weights')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded):
            models, packages = catalog.scan_root(self.storage, 'Local')
            text = catalog.render(models, packages, [('Local', self.storage)], self.storage / 'MODEL-CATALOG.md')
        self.assertIn('Verified companion documents', text)
        self.assertIn('historical', text)
        self.assertIn('no inference record', text)
        self.assertIn('missing', text)
        self.assertIn(bundle.name, text)
        self.assertIn('not current model integrity', text)

    def test_catalog_embedded_guides_without_companion(self):
        runtime = archive.artifact_manifest(self.root, ['model.safetensors', 'config.json', 'tokenizer.json'], {}, [])
        archive.write_json(self.root / archive.RUNTIME_MANIFEST, runtime)
        archive.write_runtime_guides(self.root, runtime)
        models, packages = catalog.scan_root(self.storage, 'Local')
        text = catalog.render(models, packages, [], None)
        self.assertIn('Embedded metadata (model hashes not checked)', text)
        self.assertIn('Run guides:', text)

    def test_optional_hub_lookup_is_pinned_and_metadata_only(self):
        calls = []
        class API:
            def __init__(self, **kwargs):
                pass
            def model_info(self, repo, **kwargs):
                calls.append((repo, kwargs))
                return SimpleNamespace(sha=SHA, siblings=[SimpleNamespace(rfilename=n) for n in self_names],
                                       card_data={'base_model': 'owner/pinned-base', 'pipeline_tag': 'text-generation'})
        self_names = list(self.original)
        sdk = SimpleNamespace(HfApi=API, __version__='test')
        with patch.dict(sys.modules, {'huggingface_hub': sdk}), patch.dict('os.environ', {'HF_ENDPOINT': 'https://huggingface.co'}):
            bundle = self.create(check_hub=True)
        self.assertEqual(calls[0][1]['revision'], SHA)
        runtime = archive.read_json(bundle / archive.RUNTIME_MANIFEST)
        self.assertEqual(runtime['relationships'][0]['repository'], 'owner/pinned-base')

    def test_user_reported_records_are_bound_but_never_attested(self):
        path = Path(self.temp.name) / 'test.json'
        record = {'snapshot_sha256': self.result['snapshot_sha256'],
                  'artifact_id': 'source:model.safetensors', 'runtime': {'name': 'transformers', 'version': 'example'},
                  'command': ['python', 'run.py'], 'environment': {'os': 'Linux', 'device': 'cpu'},
                  'outcome': 'passed', 'tested_at': '2026-12-18T00:00:00Z'}
        path.write_text(json.dumps(record))
        bundle = self.create(records=[path])
        value = backfill.verify_bundle(bundle)
        self.assertEqual(value['inference'], 'user_reported_records')
        models, packages = catalog.scan_root(self.storage, 'Local')
        text = catalog.render(models, packages, [], None)
        self.assertIn('not independently attested', text)
        self.assertIn('User-reported test', text)
        record['artifact_id'] = 'wrong'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'matching artifact_id'):
            self.create(records=[path])
        record['artifact_id'] = 'source:model.safetensors'
        record['snapshot_sha256'] = 'f' * 64
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, 'snapshot_sha256'):
            self.create(records=[path])

    def test_companion_can_be_copied_with_baseline_and_original_snapshot(self):
        bundle = self.create()
        target = Path(self.temp.name) / 'other-storage'
        shutil.copytree(self.storage, target)
        other = target / bundle.relative_to(self.storage)
        backfill.verify_bundle(other)
        models, _ = catalog.scan_root(target, 'Other')
        self.assertEqual(len(models[0]['locations'][0]['runtime_profiles']), 1)
        self.assertEqual(archive.inventory(self.root), self.original)

    def test_copy_bundle_requires_matching_snapshot_and_preserves_conflicts(self):
        bundle = self.create()
        target = Path(self.temp.name) / 'nas'
        target.mkdir()
        with self.assertRaises(OSError):
            backfill.copy_bundle(self.storage, bundle, target)
        shutil.copytree(self.root, target / self.root.relative_to(self.storage))
        destination = backfill.copy_bundle(self.storage, bundle, target)
        self.assertEqual(backfill.verify_bundle(destination), backfill.verify_bundle(bundle))
        self.assertEqual(backfill.copy_bundle(self.storage, bundle, target), destination)
        destination.with_name(destination.name + '.sha256').write_text('bad baseline')
        with self.assertRaisesRegex(ValueError, 'checksum sidecar'):
            backfill.copy_bundle(self.storage, bundle, target)
        self.assertEqual(destination.with_name(destination.name + '.sha256').read_text(), 'bad baseline')

    def test_copy_bundle_rejects_different_snapshot_or_overlapping_root(self):
        bundle = self.create()
        with self.assertRaisesRegex(ValueError, 'non-overlapping'):
            backfill.copy_bundle(self.storage, bundle, self.storage)
        target = Path(self.temp.name) / 'nas'
        other = target / self.root.relative_to(self.storage)
        shutil.copytree(self.root, other)
        path = other / archive.SNAPSHOT
        manifest = archive.read_json(path)
        manifest['repository_commit'] = 'b' * 40
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'manifest differs'):
            backfill.copy_bundle(self.storage, bundle, target)
        self.assertFalse((target / 'metadata').exists())

    def test_failed_companion_validation_preserves_existing_catalog(self):
        bundle = self.create()
        output = self.storage / 'MODEL-CATALOG.md'
        command = ['model-catalog', '--local-only', '--local-root', str(self.storage)]
        with patch.object(sys, 'argv', command), contextlib.redirect_stdout(io.StringIO()):
            catalog.main()
        before = output.read_bytes()
        (bundle / 'RUNNING.md').write_text('changed')
        with patch.object(sys, 'argv', command), self.assertRaisesRegex(ValueError, 'file hashes differ'):
            catalog.main()
        self.assertEqual(output.read_bytes(), before)

    def test_cli_all_and_verify(self):
        command = ['model-backfill', '--archive-root', str(self.storage), '--all', '--verification-report', str(self.report)]
        with patch.object(sys, 'argv', command), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(backfill.main(), 0)
        bundle = self.create()
        with patch.object(sys, 'argv', ['model-backfill', '--verify-companion', str(bundle)]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(backfill.main(), 0)


if __name__ == '__main__':
    unittest.main()
