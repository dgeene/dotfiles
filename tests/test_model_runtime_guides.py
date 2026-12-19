"""Generated run guides are inert, portable and bound into new snapshots."""
import ast
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest

loader = importlib.machinery.SourceFileLoader('archive_guides', str(Path(__file__).resolve().parents[1] / 'scripts/ai/archive-hf-model'))
spec = importlib.util.spec_from_loader(loader.name, loader)
archive = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = archive
loader.exec_module(archive)


class RuntimeGuideTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def generate(self, contents, card=None):
        for name, content in contents.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        runtime = archive.artifact_manifest(self.root, sorted(contents), {'cardData': card or {}}, [])
        return archive.runtime_guide_files(runtime), runtime

    def profile(self, files):
        return next(text for name, text in files.items() if '/artifacts/' in name and name.endswith('RUNNING.md'))

    def test_single_gguf_has_both_runtime_profiles_and_modelfile(self):
        files, _ = self.generate({'model-Q4_K_M.gguf': b'x'})
        guide = self.profile(files)
        self.assertIn('## Ollama', guide)
        self.assertIn('## llama.cpp', guide)
        self.assertIn('--host 127.0.0.1', guide)
        self.assertIn('MODEL_REL=model-Q4_K_M.gguf', guide)
        self.assertIn('untested recipe', guide)
        self.assertIn('LLAMA_CPP_COMMIT', guide)
        modelfile = next(text for name, text in files.items() if name.endswith('Modelfile.example'))
        self.assertIn('FROM "/REPLACE_WITH_ABSOLUTE_PATH/selected-model.gguf"', modelfile)
        self.assertNotIn('\nTEMPLATE', modelfile)
        self.assertNotIn('\nSYSTEM', modelfile)

    def test_split_uses_first_shard_and_documents_merge_and_missing(self):
        files, _ = self.generate({'model-Q4-00002-of-00003.gguf': b'x', 'model-Q4-00001-of-00003.gguf': b'x'})
        guide = self.profile(files)
        self.assertIn('MODEL_REL=model-Q4-00001-of-00003.gguf', guide)
        self.assertIn('model-Q4-00003-of-00003.gguf', guide)
        self.assertIn('llama-gguf-split --merge', guide)
        self.assertIn('missing shard blocks loading', guide)

    def test_artifact_profiles_are_independent(self):
        files, runtime = self.generate({'model-Q4.gguf': b'x', 'model-Q8.gguf': b'y', 'model.safetensors': b'z'})
        profiles = [n for n in files if '/artifacts/' in n and n.endswith('RUNNING.md')]
        self.assertEqual(len(profiles), 3)
        self.assertEqual(len(set(profiles)), 3)
        overview = files['archive-provenance/runtime/RUNNING.md']
        for artifact in runtime['artifacts']:
            self.assertIn(artifact['id'], overview)
        for name in profiles:
            self.assertIn(name.removeprefix('archive-provenance/runtime/'), overview)

    def test_no_generic_example_for_unknown_image_quantized_adapter_or_custom_code(self):
        cases = [({'model.safetensors': b'x'}, {}),
                 ({'model.safetensors': b'x', 'config.json': {'architectures': ['ImageModel']}, 'tokenizer.json': {}}, {'pipeline_tag': 'text-to-image'}),
                 ({'model.safetensors': b'x', 'config.json': {'architectures': ['TextModel'], 'quantization_config': {'bits': 4}}, 'tokenizer.json': {}}, {'pipeline_tag': 'text-generation'}),
                 ({'adapter_model.safetensors': b'x', 'adapter_config.json': {'base_model_name_or_path': 'owner/base'}}, {'pipeline_tag': 'text-generation'}),
                 ({'model.safetensors': b'x', 'config.json': {'architectures': ['TextModel'], 'auto_map': {'AutoModel': 'custom.Model'}}, 'tokenizer.json': {}}, {'pipeline_tag': 'text-generation'})]
        for contents, card in cases:
            with self.subTest(card=card):
                files, _ = self.generate(contents, card)
                guide = self.profile(files)
                self.assertNotIn('```python', guide)
                self.assertIn('No generic runnable source example', guide)
                self.assertNotIn('trust_remote_code=True', guide)

    def test_conditional_transformers_example_is_local_offline_and_valid_python(self):
        files, _ = self.generate({'config.json': {'architectures': ['TextModel']},
                                 'tokenizer.json': {}, 'model.safetensors': b'x'},
                                {'library_name': 'transformers', 'pipeline_tag': 'text-generation'})
        guide = self.profile(files)
        script, = re.findall(r'```python\n(.*?)\n```', guide, re.S)
        ast.parse(script)
        self.assertIn('local_files_only=True', script)
        self.assertIn('trust_remote_code=False', script)
        self.assertIn('HF_HUB_OFFLINE', script)
        self.assertIn('torch.float32', script)
        self.assertIn('CPU-only', guide)
        self.assertIn('competing formats', guide)
        self.assertIn('TORCH_VERSION', guide)
        self.assertNotIn('requirements-lock.txt', '\n'.join(files))

    def test_multimodal_source_has_review_only_profile(self):
        files, _ = self.generate({'config.json': {'architectures': ['VisionText'], 'vision_config': {}},
                                 'model.safetensors': b'x', 'tokenizer.json': {}},
                                {'pipeline_tag': 'text-generation'})
        self.assertNotIn('```python', self.profile(files))
        self.assertIn('model-specific review', self.profile(files))

    def test_shell_metacharacters_are_quoted_and_profile_paths_are_safe(self):
        filename = 'model $(touch PWNED) \' Q4.gguf'
        files, _ = self.generate({filename: b'x'})
        assignment = next(line for line in self.profile(files).splitlines() if line.startswith('MODEL_REL='))
        self.assertEqual(shlex.split(assignment)[0], 'MODEL_REL=' + filename)
        for name in files:
            self.assertNotIn('touch', name)
            self.assertNotIn('..', Path(name).parts)
        self.assertFalse((self.root / 'PWNED').exists())

    def test_empty_selection_still_has_restore_and_review_instructions(self):
        files, _ = self.generate({'README.md': b'card'})
        overview = files['archive-provenance/runtime/RUNNING.md']
        self.assertIn('No main artifact', overview)
        self.assertIn('sha256sum -c', overview)
        self.assertIn('shasum -a 256', overview)
        self.assertIn('zstd -dc', overview)
        self.assertEqual(len(files), 1)

    def test_writer_is_idempotent_and_rejects_changed_staged_guides(self):
        files, runtime = self.generate({'model.gguf': b'x'})
        archive.write_runtime_guides(self.root, runtime)
        archive.write_runtime_guides(self.root, runtime)
        for name, content in files.items():
            self.assertEqual((self.root / name).read_text(), content)
        path = self.root / 'archive-provenance/runtime/RUNNING.md'
        path.write_text('changed')
        with self.assertRaisesRegex(SystemExit, 'staged runtime guide differs'):
            archive.write_runtime_guides(self.root, runtime)


if __name__ == '__main__':
    unittest.main()
