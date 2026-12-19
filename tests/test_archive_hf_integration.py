"""Hub boundary tests; opt-in live contracts fetch only small public metadata/files."""
import argparse
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader('archive_hf_boundary', str(Path(__file__).resolve().parents[1] / 'scripts/ai/archive-hf-model'))
spec = importlib.util.spec_from_loader(loader.name, loader)
archive = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = archive
loader.exec_module(archive)
SHA = 'a' * 40


def args(**overrides):
    return argparse.Namespace(**({'hf_repo': 'owner/model', 'revision': None,
                                'skip_upstream_verification': False} | overrides))


def metadata(card=None, **overrides):
    return SimpleNamespace(**({'sha': SHA, 'siblings': [SimpleNamespace(rfilename='README.md')],
                              'card_data': card} | overrides))


class HubBoundaryTests(unittest.TestCase):
    def test_card_explicit_serialization_preserves_lineage_and_license(self):
        card = {'base_model': ['owner/base'], 'license': 'apache-2.0', 'library_name': 'transformers'}
        result = archive.normalize_model_info(metadata(SimpleNamespace(to_dict=lambda: card)))
        self.assertEqual(result['cardData'], card)
        self.assertEqual(result['card_metadata_status'], 'present')
        self.assertEqual(json.loads(json.dumps(result))['cardData'], card)

    def test_empty_card_is_explicitly_unknown(self):
        for card in (None, {}):
            self.assertEqual(archive.normalize_model_info(metadata(card))['card_metadata_status'], 'empty_or_absent')

    def test_invalid_metadata_is_rejected(self):
        for value in (metadata(sha=None), metadata(sha='main'), metadata(siblings=None),
                      metadata(siblings=[]), metadata(card=[]), metadata(siblings=[SimpleNamespace(rfilename='../escape')]),
                      metadata(siblings=[SimpleNamespace(rfilename='a'), SimpleNamespace(rfilename='a')]),
                      metadata(siblings=[{}])):
            with self.subTest(value=value), self.assertRaisesRegex(SystemExit, 'invalid commit'):
                archive.normalize_model_info(value)

    def test_uppercase_commit_normalized(self):
        self.assertEqual(archive.normalize_model_info(metadata(sha=SHA.upper()))['sha'], SHA)

    def test_preflight_capabilities_and_version(self):
        def run(command, **kwargs):
            text = ('version=1.25.1' if command == ['hf', 'version'] else
                    '--local-dir --revision --include --exclude --force-download --max-workers --fail-on-missing-files')
            return SimpleNamespace(stdout=text)
        with patch.object(archive, 'require_command'), patch.object(archive.subprocess, 'run', side_effect=run) as call:
            tools = archive.preflight_hf(args())
        self.assertEqual(tools['hf_cli'], '1.25.1')
        self.assertEqual(call.call_count, 3)

    def test_missing_capability_fails_before_download(self):
        with patch.object(archive, 'require_command'), patch.object(archive.subprocess, 'run', return_value=SimpleNamespace(stdout='old CLI')):
            with self.assertRaisesRegex(SystemExit, 'lacks required options'):
                archive.preflight_hf(args())

    def test_skip_upstream_does_not_require_cache_verify(self):
        def run(command, **kwargs):
            self.assertNotIn('cache', command)
            return SimpleNamespace(stdout='version=2.8.0' if 'version' in command else
                                   '--local-dir --revision --include --exclude --force-download --max-workers')
        with patch.object(archive, 'require_command'), patch.object(archive.subprocess, 'run', side_effect=run):
            self.assertEqual(archive.preflight_hf(args(skip_upstream_verification=True))['hf_cli'], '2.8.0')

    def test_preflight_timeout_is_actionable(self):
        with patch.object(archive, 'require_command'), patch.object(archive.subprocess, 'run', side_effect=subprocess.TimeoutExpired('hf', 30)):
            with self.assertRaisesRegex(SystemExit, 'compatible Hugging Face CLI'):
                archive.preflight_hf(args())

    def test_sdk_uses_explicit_card_serializer_and_requested_ref(self):
        calls = []
        class API:
            def __init__(self, **kwargs):
                calls.append(kwargs)
            def model_info(self, repo, **kwargs):
                calls.append((repo, kwargs))
                return metadata({'base_model': 'owner/base'})
        sdk = SimpleNamespace(HfApi=API, __version__='2.8.0')
        options = args(revision='release')
        with patch.dict(sys.modules, {'huggingface_hub': sdk}), patch.dict(os.environ, {'HF_ENDPOINT': 'https://huggingface.co'}), patch.object(archive, 'preflight_hf', return_value={'hf_cli': '1.25.1'}):
            result = archive.model_info(options)
        self.assertEqual(result['cardData']['base_model'], 'owner/base')
        self.assertEqual(calls[1][1]['revision'], 'release')
        self.assertEqual(options.download_tools['huggingface_hub'], '2.8.0')

    def test_unsafe_endpoint_fails_before_network(self):
        with patch.dict(os.environ, {'HF_ENDPOINT': 'https://user:password@example.com'}):
            with self.assertRaisesRegex(SystemExit, 'without credentials'):
                archive.model_info(args())

    def test_http_errors_are_actionable_and_redacted(self):
        for status, phrase in ((401, 'access denied'), (403, 'gated-model'), (404, 'revision unavailable'), (429, 'rate limit'), (500, 'network/endpoint')):
            error = RuntimeError('sensitive request details')
            error.response = SimpleNamespace(status_code=status)
            message = archive.hub_error(error)
            self.assertIn(phrase, message)
            self.assertNotIn('sensitive', message)


@unittest.skipUnless(os.environ.get('HF_ARCHIVE_LIVE_TESTS') == '1', 'opt-in public Hub contract checks')
class LiveHubContracts(unittest.TestCase):
    def test_metadata_filters_and_upstream_verification(self):
        options = args(hf_repo='Qwen/Qwen3-8B')
        info = archive.model_info(options)
        self.assertTrue(info['cardData'].get('base_model'))
        with tempfile.TemporaryDirectory() as directory:
            # Repeated includes AND excludes must match the archiver's selection semantics.
            command = ['hf', 'download', options.hf_repo, '--revision', info['sha'], '--local-dir', directory,
                       '--include', 'README.md', '--include', 'config.json', '--include', 'LICENSE',
                       '--exclude', 'config.json', '--exclude', 'LICENSE']
            subprocess.run(command, check=True, timeout=120)
            names = {p.relative_to(directory).as_posix() for p in Path(directory).rglob('*') if p.is_file() and '.cache' not in p.relative_to(directory).parts}
            self.assertEqual(names, {'README.md'})
            subprocess.run(['hf', 'cache', 'verify', options.hf_repo, '--revision', info['sha'], '--local-dir', directory], check=True, timeout=120)


if __name__ == '__main__':
    unittest.main()
