"""Hardware shortlist uses file sizes, not tensor loading or compatibility claims."""
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader('model_fit', str(Path(__file__).resolve().parents[1] / 'scripts/ai/select-archived-models'))
spec = importlib.util.spec_from_loader(loader.name, loader)
fit = importlib.util.module_from_spec(spec)
loader.exec_module(fit)


class FitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def model(self, size=3, name='model-Q4.gguf', kind='gguf', repository='owner/model'):
        root = self.root / repository / str(len(list(self.root.rglob('snapshot')))) / name.replace('/', '_')
        root.mkdir(parents=True, exist_ok=True)
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('wb') as stream:
            stream.truncate(int(size * fit.GIB))  # sparse fixture: never read/hash these bytes
        artifact = {'id': name, 'files': [name], 'kind': kind, 'missing_files': [],
                    'warnings': [], 'dependencies': []}
        return {'key': (repository, 'a' * 40, '', str(root)), 'repository': repository, 'commit': 'a' * 40,
                'locations': [{'path': root, 'runtime_profiles': [{'artifacts': [artifact], 'test_records': [], 'guide': None}]}]}

    def rank(self, models, **kwargs):
        return fit.rank_models(models, **({'provider': 'ollama', 'vram': 8, 'ram': 32} | kwargs))

    def test_gpu_memory_math_and_unverified_label(self):
        row, = self.rank([self.model()])
        self.assertEqual(row['status'], 'gpu_candidate')
        self.assertEqual(row['estimated_loaded_gib'], 4.3)
        self.assertIn('unverified', row['compatibility'])

    def test_offload_cpu_and_oversized(self):
        model = self.model(size=10)
        self.assertEqual(self.rank([model])[0]['status'], 'cpu_offload_candidate')
        self.assertEqual(self.rank([model], vram=0)[0]['status'], 'cpu_candidate')
        self.assertEqual(self.rank([model], ram=8)[0]['status'], 'insufficient_ram')

    def test_reserves_and_runtime_overhead_change_fit(self):
        model = self.model(size=5)
        self.assertEqual(self.rank([model])[0]['status'], 'gpu_candidate')
        self.assertEqual(self.rank([model], runtime_overhead=3)[0]['status'], 'cpu_offload_candidate')
        self.assertEqual(self.rank([model], gpu_reserve=4)[0]['status'], 'cpu_offload_candidate')

    def test_missing_files_and_unsafe_paths_not_candidates(self):
        model = self.model()
        artifact = model['locations'][0]['runtime_profiles'][0]['artifacts'][0]
        artifact['missing_files'] = ['second.gguf']
        self.assertEqual(self.rank([model])[0]['status'], 'incomplete')
        artifact['missing_files'] = []
        artifact['files'] = ['/etc/passwd']
        self.assertEqual(self.rank([model])[0]['status'], 'incomplete')

    def test_custom_ternary_formats_excluded_for_stock_runtime(self):
        for name in ('Bonsai-PTQ1_0.gguf', 'Bonsai-PQ2_0.gguf'):
            model = self.model(name=name)
            for provider in ('ollama', 'llama.cpp', 'lmstudio'):
                self.assertEqual(self.rank([model], provider=provider)[0]['status'], 'custom_runtime_required')

    def test_custom_fork_card_is_flagged(self):
        model = self.model()
        root = model['locations'][0]['path']
        (root / 'README.md').write_text('Uses the PrismML llama.cpp fork with custom kernels.')
        self.assertEqual(self.rank([model])[0]['status'], 'custom_runtime_required')

    def test_source_runtime_and_quantization_need_review(self):
        model = self.model(name='model.safetensors', kind='source_checkpoint')
        self.assertEqual(self.rank([model])[0]['status'], 'different_runtime_required')
        self.assertEqual(self.rank([model], provider='transformers')[0]['status'], 'source_runtime_review')
        self.assertEqual(self.rank([model], provider='vllm')[0]['status'], 'source_runtime_review')

    def test_unresolved_dependencies_and_auxiliary_weights_excluded(self):
        model = self.model()
        artifact = model['locations'][0]['runtime_profiles'][0]['artifacts'][0]
        artifact['dependencies'] = [{'status': 'unresolved', 'purpose': 'custom_code'}]
        self.assertEqual(self.rank([model])[0]['status'], 'dependency_review')
        model = self.model(name='mtp-model-bf16.gguf', size=0.2)
        self.assertEqual(self.rank([model])[0]['status'], 'auxiliary_only')

    def test_text_only_and_user_reported_evidence(self):
        model = self.model()
        profile = model['locations'][0]['runtime_profiles'][0]
        profile['artifacts'][0]['warnings'] = ['Possible multimodal model']
        profile['test_records'] = [{'record': {'artifact_id': 'model-Q4.gguf', 'outcome': 'passed',
                                             'runtime': {'name': 'ollama', 'version': 'test-version'}}}]
        row, = self.rank([model])
        self.assertIn('text-only', row['notes'][0])
        self.assertEqual(row['compatibility'], 'user-reported pass: test-version')
        self.assertIn('unverified', self.rank([model], provider='llama.cpp')[0]['compatibility'])

    def test_conflicting_profiles_not_silently_promoted(self):
        model = self.model()
        profiles = model['locations'][0]['runtime_profiles']
        profiles.append(copy.deepcopy(profiles[0]))
        profiles[1]['artifacts'][0]['missing_files'] = ['missing.gguf']
        row, = self.rank([model])
        self.assertEqual(row['status'], 'metadata_review')

    def test_weights_never_opened(self):
        model = self.model()
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path.suffix == '.gguf':
                self.fail('Weight file opened')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', guarded):
            self.rank([model])

    def test_cli_default_dedup_json_and_show_all(self):
        models = [self.model(size=2, name='model-Q3.gguf'), self.model(size=4, name='model-Q8.gguf'),
                  self.model(size=2, name='Bonsai-PQ2_0.gguf', repository='owner/bonsai')]
        command = ['model-fit', '--vram', '8', '--ram', '32', '--provider', 'ollama', '--json']
        def cli(options):
            output = io.StringIO()
            with patch.object(sys, 'argv', command + options), patch.object(fit.catalog, 'scan_root', return_value=(models, [])), contextlib.redirect_stdout(output):
                self.assertEqual(fit.main(), 0)
            return json.loads(output.getvalue())
        result = cli([])
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(Path(result['results'][0]['files'][0]).name, 'model-Q8.gguf')
        self.assertEqual(len(cli(['--all-variants', '--show-all'])['results']), 3)
        self.assertEqual(len(cli(['--all-variants', '--limit', '1'])['results']), 1)

    def test_invalid_sizes_are_rejected(self):
        for value in ('nan', 'inf', '-1'):
            with self.assertRaises(Exception):
                fit.nonnegative(value)


if __name__ == '__main__':
    unittest.main()
