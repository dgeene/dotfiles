# Model archive runtime guides and Hub compatibility

Status: proposed
Last reviewed: 2026-12-18

## Goal

Preserve enough information with each source checkpoint or GGUF artifact to
restore it, identify its runtime and dependencies, and run it in the future.
Distinguish integrity, dependency completeness, and tested inference compatibility.

## Current behavior

- `scripts/ai/archive-hf-model` preserves pinned immutable snapshots, manifests,
  upstream verification, independent copies, and conversion provenance.
- `scripts/ai/catalog-hf-models` catalogs snapshots and optionally checks upstream.
- `scripts/ai/README.md` covers preservation, restoration and bundled suggested
  runtime guides. New snapshots include guides; legacy snapshots stay unchanged.
- Tests: `tests/test_archive_hf_model.py`, `tests/test_archive_hf_integration.py`,
  and `tests/test_model_catalog.py`.
- A review found empty model-card metadata from CLI 1.25.1 for a repository whose
  Hub API returned populated metadata. Explicit SDK card serialization preserves it.
- Source layout, full repository selection, and valid hashes do not establish
  runtime compatibility. Ancestral base models are not necessarily inference dependencies.

## Proposed changes

User decisions: implement Hub integration hardening (phase 1), the artifact/dependency
manifest (phase 2), and bundled run guides (phase 3); independently inspect existing
archives for additive backfill. Preserve existing sealed bytes. Phase 4's companion
bundle implementation and catalog integration remain proposed.

1. **Hub hardening — implemented:** use SDK metadata with explicit card serialization;
   preflight CLI capabilities; record tool versions and normalized card metadata;
   validate responses; add offline and opt-in live contract tests.
2. **Artifact/dependency manifest — implemented:** identify candidate groups within mixed repositories,
   source/quantized weights, GGUF shards, adapters, and multimodal components. Separate
   ancestry, runtime requirements, and conversion inputs. Flag unknowns explicitly.
3. **Portable bundled run guides — implemented:** generate applicable Ollama, llama.cpp, and source-runtime
   profiles before sealing. Include exact artifacts, template/tokenizer requirements,
   version information, setup and local-path loading commands, and hardware caveats.
   Do not fabricate dependency locks or verified compatibility. llama.cpp generally
   needs supported GGUF artifacts, not arbitrary raw checkpoints.
4. **Validation and existing archives:** create separate checksummed companion bundles
   bound to existing snapshot hashes, never alter sealed archives. Record portable
   runtime test evidence and add catalog guide links and readiness statuses.

`archive-provenance/runtime.json` is implemented for new downloads and conversion
imports. `runtime/RUNNING.md` and per-artifact profiles are implemented for new
snapshots; companion bundles for legacy snapshots remain future work.

## Scope

Phase 1 changes downloads; phase 2 adds structural manifests before sealing new
downloads/conversion imports. Phase 3 bundles inert documentation and conditional
runtime examples, not tested compatibility or software packages. Offline verification,
sync, and packaging remain
SDK-free. No automatic inference, conversion, dependency downloads, deployment,
NAS synchronization, or retroactive archive mutation.

Implemented initial runtime scope: suggested GGUF Ollama/llama.cpp profiles and
conditional safetensors Transformers text-generation examples. Other tasks are
explicitly unresolved and require reviewed task-specific profiles (for example,
image models are not causal language models).

## Constraints

- Retain commit pinning, staged publication, immutable snapshots, and checksum safety.
- Keep secrets out of provenance, guides, and error messages.
- No executing repository model code or enabling `trust_remote_code` automatically.
- Portable Linux/macOS instructions, relative paths, and explicit software prerequisites.
- Newly required SDK is isolated in a virtual environment or uv invocation; no system pip changes.
- CLI/SDK versions may differ. Capability checks are not a universal version guarantee.
- Archived runtime instructions must distinguish suggested, publisher-documented, and tested.

## Acceptance criteria

- Metadata serialization preserves returned base model, license, and library fields.
- Missing capabilities/invalid metadata fail before large downloads.
- New download records contain tool versions and normalized Hub metadata.
- Empty structured card metadata is reported as unknown, not assumed absent lineage.
- Old snapshots remain reusable without rewriting provenance.
- Future restored archives provide artifact-specific run instructions without requiring
  this dotfiles checkout; missing dependencies and untested profiles remain explicit.

## Validation

Phase 1: mocked malformed/empty metadata, unsafe paths/endpoints, HTTP errors,
CLI capabilities/timeouts, version recording, and existing immutability/resume tests.
Opt-in live test resolves public metadata, downloads only README with repeated
include/exclude filters, and verifies it against the pinned Hub revision.

Later phases: single/split/mixed GGUF, source checkpoints, adapters, multimodal and
custom-code fixtures; missing components; restored-copy offline inference smoke tests
on representative small models with explicit opt-in. Do not count integrity checks
as inference validation.

## Open questions

- Preserve only instructions/version locks, or also optional software source, wheels,
  binaries, and container images? Pins alone do not guarantee future availability.
- Recommended publication policy: warnings by default, optional strict runtime-ready gate.
- Recommended inference testing: opt-in only; archive creation must not execute model code.
- Runtime manifest schema version 1 is implemented; companion bundle wrapping,
  storage layout, and copying/catalog behavior still need design.
- Generated suggested profiles do not supply known-good runtime versions; tested
  compatibility/version matrices and task-specific extensions require model-specific review.

## Implementation outcome

Phase 1 completed locally on 2026-12-18:

- SDK `HfApi.model_info` replaces CLI metadata JSON, with explicit `card_data.to_dict()`.
- CLI preflight checks required download/verification flags and records CLI version;
  provenance also records SDK/Python/archiver versions and normalized metadata.
- Metadata validation and redacted SDK error guidance added. Empty cards produce notices.
- Download Python environment now requires `huggingface_hub`; offline stages do not.
- All 189 repository tests passed (2 skipped); 12 opt-in boundary/live tests passed
  using CLI and SDK 2.8.0. Live checks downloaded only a public README, not weights.
- No existing archives changed. No deployment to archive hosts or backfill generation.

Phase 2 completed locally on 2026-12-18:

- New downloads/conversion imports include a sealed `archive-provenance/runtime.json`
  with separate source/GGUF/shard groups, quantization declarations, adapter bases,
  candidate support files, omitted/missing files, and untested compatibility status.
- Ancestry, runtime requirements, and conversion inputs have separate relationship
  types. Model-card lineage no longer causes the source assessment to require ancestors.
- Adapter dependencies retain supplied verified repo/commit/manifest identities;
  unresolved revisions stay unresolved. Local/external custom-code references are
  assessed without execution. Multimodal file pairing remains explicitly uncertain.
- No new dependencies, model loading, inference tests, or GGUF header parser.
  Filename/config heuristics do not certify architecture support or runtime completeness.
- Legacy sealed snapshots remain unchanged; interrupted pre-seal manifest generation
  can resume when the assessment matches. No companion backfill or host deployment.
- All 215 repository tests ran successfully (2 skipped), including 22 artifact fixtures
  and integration tests for sealing, legacy reuse, conversion inputs, and resume.
  `git diff --check` passed. Documentation describes schema/status meanings and limits.

Phase 3 completed locally on 2026-12-18:

- New downloads/conversion imports bundle `archive-provenance/runtime/RUNNING.md`
  and per-artifact `runtime/artifacts/<stable-id>/RUNNING.md` profiles before sealing.
- GGUF profiles include llama.cpp CPU build/CLI/localhost server suggestions and
  Ollama setup/import/run guidance with inert `Modelfile.example` placeholders.
  Split loading/merging, template and multimodal pairing caveats remain explicit.
- Conditional Transformers examples require declared text generation, architecture,
  candidate tokenizer, safetensors, and no detected missing/custom-code/multimodal
  requirements. Examples are local/offline, remote-code-disabled, safetensors-only,
  CPU float32. Other source artifacts receive task/dependency review instructions.
- Runtime versions are unresolved placeholders; no fake lockfile or tested claim.
  Software is not installed, model code is not executed, and no inference is run.
- Guides include portable restore/checksum instructions, prerequisites, memory/backend
  cautions, external dependency review and an external inference-test record checklist.
- Generated shell data is quoted, profile directories are derived from artifact IDs,
  staging resume is idempotent, and conflicting guides fail without replacement.
- Existing sealed snapshots stay unchanged. No companion backfill or remote deployment.
- All 225 repository tests ran successfully (2 skipped); 9 guide fixtures plus archive
  integration checks cover generated Python syntax, quoting, split/mixed artifacts,
  review-only cases, resume, legacy reuse, conversion imports, tar preservation and
  hash tamper detection. `git diff --check` passed. No live inference compatibility test.

Phase 4 is still proposed. An archived software version is not a promise that all
future CLI/SDK releases or all model architectures are compatible.
