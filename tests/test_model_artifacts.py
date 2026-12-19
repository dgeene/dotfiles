"""Offline structural artifact/dependency assessment; fixtures never load tensors."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

loader = importlib.machinery.SourceFileLoader('archive_artifacts', str(Path(__file__).resolve().parents[1] / 'scripts/ai/archive-hf-model'))
spec = importlib.util.spec_from_loader(loader.name, loader)
archive = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = archive
loader.exec_module(archive)


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.files = {'config.json': {'architectures': ['ExampleModel'], 'model_type': 'example'},
                      'tokenizer.json': {}, 'tokenizer_config.json': {'chat_template': 'example'},
                      'model.safetensors': b'not actual weights'}

    def assess(self, card=None, upstream=None, dependencies=None, conversion=None):
        for name, value in self.files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        info = {'cardData': card or {}, 'siblings': [{'rfilename': n} for n in (upstream or self.files)]}
        return archive.artifact_manifest(self.root, sorted(self.files), info, dependencies or [], conversion)

    def test_source_support_files_and_untested_status(self):
        result = self.assess(card={'library_name': 'transformers', 'pipeline_tag': 'text-generation'})
        group, = result['artifacts']
        self.assertEqual(result['schema_version'], 1)
        self.assertEqual(group['kind'], 'source_checkpoint')
        self.assertEqual(group['files'], ['model.safetensors'])
        self.assertEqual(group['declared_architectures'], ['ExampleModel'])
        self.assertEqual(group['structural_status'], 'needs_review')
        self.assertEqual(group['runtime_compatibility'], 'untested')
        self.assertEqual(result['declared_library'], 'transformers')
        self.assertTrue(any(d.get('purpose') == 'tokenizer' for d in group['dependencies']))

    def test_quantization_is_not_inferred_from_safetensors_extension(self):
        self.assertEqual(self.assess()['artifacts'][0]['kind'], 'source_checkpoint')
        self.files['config.json']['quantization_config'] = {'quant_method': 'gptq', 'bits': 4}
        group = self.assess()['artifacts'][0]
        self.assertEqual(group['kind'], 'quantized_source_checkpoint')
        self.assertEqual(group['declared_quantization']['quant_method'], 'gptq')

    def test_mixed_repository_separates_gguf_variants_from_source(self):
        self.files.update({'model-Q4_K_M.gguf': b'gguf', 'model-Q8_0.gguf': b'gguf'})
        groups = self.assess()['artifacts']
        self.assertEqual(len(groups), 3)
        ggufs = [g for g in groups if g['kind'] == 'gguf']
        self.assertEqual({g['quantization'] for g in ggufs}, {'Q4_K_M', 'Q8_0'})
        self.assertTrue(all(len(g['files']) == 1 for g in ggufs))

    def test_split_gguf_detects_missing_even_without_upstream_listing(self):
        self.files = {'model-Q4_K_M-00001-of-00003.gguf': b'one',
                      'model-Q4_K_M-00003-of-00003.gguf': b'three'}
        group, = self.assess()['artifacts']
        self.assertEqual(group['missing_files'], ['model-Q4_K_M-00002-of-00003.gguf'])
        self.assertEqual(group['structural_status'], 'missing_files')
        self.files['model-Q4_K_M-00002-of-00003.gguf'] = b'two'
        self.assertEqual(self.assess()['artifacts'][0]['missing_files'], [])

    def test_split_variants_and_directories_are_independent(self):
        self.files = {f'{directory}/model-{quant}-{i:05d}-of-00002.gguf': b'x'
                      for directory in ('a', 'b') for quant in ('Q4_K_M', 'Q8_0') for i in (1, 2)}
        groups = self.assess()['artifacts']
        self.assertEqual(len(groups), 4)
        self.assertEqual(len({g['id'] for g in groups}), 4)
        self.assertTrue(all(not g['missing_files'] and len(g['files']) == 2 for g in groups))

    def test_invalid_split_count_is_not_certified(self):
        self.files = {'model-00000-of-00000.gguf': b'x'}
        group, = self.assess()['artifacts']
        self.assertTrue(any('numbering' in w for w in group['warnings']))
        self.assertEqual(group['structural_status'], 'needs_review')

    def test_projector_not_listed_as_standalone_model(self):
        self.files = {'model-Q4_K_M.gguf': b'x', 'model.mmproj-f16.gguf': b'p'}
        group, = self.assess()['artifacts']
        self.assertEqual(group['files'], ['model-Q4_K_M.gguf'])
        self.assertTrue(any(s['role'] == 'multimodal_component' for s in group['supporting_files']))
        self.assertTrue(any('pairing' in w for w in group['warnings']))

    def test_auxiliary_only_and_metadata_only_selections(self):
        for files in ({'mmproj-f16.gguf': b'p'}, {'README.md': b'card'}):
            self.files = files
            result = self.assess()
            self.assertEqual(result['artifacts'], [])
            self.assertTrue(result['warnings'])

    def test_weight_indexes_define_separate_formats(self):
        self.files = {'model.safetensors.index.json': {'weight_map': {'a': 'model-00001-of-00002.safetensors', 'b': 'model-00002-of-00002.safetensors'}},
                      'model-00001-of-00002.safetensors': b'x', 'model-00002-of-00002.safetensors': b'y',
                      'pytorch_model.bin': b'z'}
        groups = self.assess()['artifacts']
        self.assertEqual(len(groups), 2)
        indexed = next(g for g in groups if 'weight_index' in g)
        self.assertEqual(len(indexed['files']), 2)
        self.assertEqual(indexed['missing_files'], [])

    def test_nested_index_and_missing_shard(self):
        self.files = {'nested/model.safetensors.index.json': {'weight_map': {'a': 'shard.safetensors'}}}
        group, = self.assess()['artifacts']
        self.assertEqual(group['missing_files'], ['nested/shard.safetensors'])
        self.assertEqual(group['files'], [])

    def test_unsafe_index_reference_rejected(self):
        for name in ('../outside.bin', '/outside.bin', 'a\\b.bin', 'a//b.bin'):
            self.files = {'model.bin.index.json': {'weight_map': {'a': name}}}
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, 'unsafe shard'):
                self.assess()

    def test_unindexed_source_shards_grouped(self):
        self.files = {'model-00001-of-00002.safetensors': b'a'}
        group, = self.assess()['artifacts']
        self.assertEqual(group['missing_files'], ['model-00002-of-00002.safetensors'])
        self.assertTrue(any('without an index' in w for w in group['warnings']))

    def test_ancestry_not_a_required_base_dependency(self):
        result = self.assess(card={'base_model': ['owner/ancestor']})
        self.assertEqual(result['relationships'][0]['relationship'], 'ancestry')
        self.assertEqual(result['relationships'][0]['required_for_inference'], 'not_implied')
        self.assertFalse(any(d.get('purpose') == 'base_weights' for d in result['artifacts'][0]['dependencies']))

    def test_adapter_external_base_exact_identity_and_revision(self):
        self.files = {'adapter_model.safetensors': b'a', 'adapter_config.json': {
            'base_model_name_or_path': 'owner/base', 'revision': 'a' * 40}}
        dependency = {'repository': 'owner/base', 'repository_commit': 'a' * 40, 'snapshot_sha256': 'b' * 64}
        group, = self.assess(dependencies=[dependency])['artifacts']
        self.assertEqual(group['kind'], 'adapter')
        base = next(d for d in group['dependencies'] if d['purpose'] == 'base_weights')
        self.assertEqual(base['status'], 'pinned_snapshot_supplied')
        self.assertEqual(base['archived_snapshots'], [dependency])
        self.assertEqual(group['runtime_compatibility'], 'untested')

    def test_adapter_branch_or_missing_base_is_unresolved(self):
        self.files = {'adapter_model.safetensors': b'a', 'adapter_config.json': {
            'base_model_name_or_path': 'owner/base', 'revision': 'main'}}
        for dependencies, status in (([], 'unresolved'), ([{'repository': 'owner/base', 'repository_commit': 'a' * 40, 'snapshot_sha256': 'b' * 64}], 'revision_unresolved')):
            group, = self.assess(dependencies=dependencies)['artifacts']
            base = next(d for d in group['dependencies'] if d['purpose'] == 'base_weights')
            self.assertEqual(base['status'], status)

    def test_adapter_without_config_is_not_standalone(self):
        self.files = {'adapter_model.safetensors': b'a'}
        group, = self.assess()['artifacts']
        self.assertEqual(group['kind'], 'adapter')
        self.assertIn('adapter_config.json', group['missing_files'])

    def test_custom_code_dependencies_without_execution(self):
        self.files['config.json']['auto_map'] = {'AutoModel': 'modeling_custom.Model',
                                                'Other': 'owner/code--modeling_remote.Model'}
        self.files['modeling_custom.py'] = b'raise RuntimeError("never execute")'
        group, = self.assess()['artifacts']
        external = next(d for d in group['dependencies'] if d.get('repository') == 'owner/code')
        self.assertEqual(external['status'], 'unresolved')
        self.assertTrue(any(d.get('path') == 'modeling_custom.py' and d['status'] == 'present' for d in group['dependencies']))
        del self.files['modeling_custom.py']
        self.assertIn('modeling_custom.py', self.assess()['artifacts'][0]['missing_files'])

    def test_multimodal_and_filtered_support_require_review(self):
        self.files['config.json']['vision_config'] = {}
        upstream = list(self.files) + ['preprocessor_config.json', 'mmproj-f16.gguf']
        group, = self.assess(upstream=upstream)['artifacts']
        self.assertEqual(group['omitted_support_candidates'], ['mmproj-f16.gguf', 'preprocessor_config.json'])
        self.assertTrue(any('multimodal' in w for w in group['warnings']))

    def test_nested_source_does_not_inherit_root_architecture(self):
        self.files['nested/model.safetensors'] = b'x'
        nested = next(g for g in self.assess()['artifacts'] if 'nested/' in g['id'])
        self.assertIsNone(nested['declared_architectures'])
        self.assertTrue(any('No applicable config' in w for w in nested['warnings']))

    def test_conversion_inputs_are_not_runtime_requirements(self):
        self.files = {'model-Q4_K_M.gguf': b'x'}
        recipe = {'source': {'repository': 'owner/source', 'repository_commit': 'a' * 40, 'snapshot_sha256': 'b' * 64},
                  'converter': {'repository': 'https://example.org/converter', 'commit': 'c' * 40},
                  'dependency_files': [{'path': 'archive-provenance/requirements.txt', 'sha256': 'd' * 64}],
                  'calibration_files': [{'path': 'archive-provenance/calibration.txt', 'sha256': 'e' * 64}]}
        result = self.assess(conversion=recipe)
        self.assertEqual(len(result['relationships']), 4)
        self.assertTrue(all(r['relationship'] == 'conversion_input' for r in result['relationships']))
        self.assertEqual(result['relationships'][0]['snapshot'], recipe['source'])
        self.assertFalse(any(d.get('purpose') == 'base_weights' for d in result['artifacts'][0]['dependencies']))

    def test_training_state_not_a_model_or_runtime_requirement(self):
        self.files.update({'training_args.bin': b'pickle', 'optimizer.pt': b'training', 'rng_state.pth': b'state'})
        result = self.assess()
        group, = result['artifacts']
        self.assertEqual(group['files'], ['model.safetensors'])
        self.assertFalse(any(d['purpose'] == 'training_state' for d in group['dependencies']))
        self.assertEqual(sum(s['role'] == 'training_state' for s in result['supporting_files']), 3)

    def test_assessment_deterministic(self):
        self.assertEqual(self.assess(), self.assess())


if __name__ == '__main__':
    unittest.main()
