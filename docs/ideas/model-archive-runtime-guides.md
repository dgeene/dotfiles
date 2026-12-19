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
- `scripts/ai/README.md` covers preservation and restoration, but runtime guides
  are not automatically bundled with snapshots.
- Tests: `tests/test_archive_hf_model.py`, `tests/test_archive_hf_integration.py`,
  and `tests/test_model_catalog.py`.
- A review found empty model-card metadata from CLI 1.25.1 for a repository whose
  Hub API returned populated metadata. Explicit SDK card serialization preserves it.
- Source layout, full repository selection, and valid hashes do not establish
  runtime compatibility. Ancestral base models are not necessarily inference dependencies.

## Proposed changes

User decisions: proceed with Hub integration hardening (phase 1) and independently
inspect existing archives for additive backfill. Preserve existing sealed bytes.
The following later phases remain recommendations, not authorization to implement.

1. **Hub hardening — implemented:** use SDK metadata with explicit card serialization;
   preflight CLI capabilities; record tool versions and normalized card metadata;
   validate responses; add offline and opt-in live contract tests.
2. **Artifact/dependency manifest:** identify runnable groups within mixed repositories,
   source/quantized weights, GGUF shards, adapters, and multimodal components. Separate
   ancestry, runtime requirements, and conversion inputs. Flag unknowns explicitly.
3. **Portable bundled run guides:** generate applicable Ollama, llama.cpp, and source-runtime
   profiles before sealing. Include exact artifacts, template/tokenizer requirements,
   version information, setup and local-path loading commands, and hardware caveats.
   Do not fabricate dependency locks or verified compatibility. llama.cpp generally
   needs supported GGUF artifacts, not arbitrary raw checkpoints.
4. **Validation and existing archives:** create separate checksummed companion bundles
   bound to existing snapshot hashes, never alter sealed archives. Record portable
   runtime test evidence and add catalog guide links and readiness statuses.

Suggested future files beneath `archive-provenance/`: `runtime.json` and
`runtime/RUNNING.md`, with applicable runtime-specific profiles. These are not implemented.

## Scope

Phase 1 changes downloads only; offline verification, sync, and packaging remain
SDK-free. No automatic inference, conversion, dependency downloads, deployment,
NAS synchronization, or retroactive archive mutation.

Later recommended initial runtime scope: text models in Ollama, llama.cpp, and
Transformers. Other tasks must be explicitly unresolved or use reviewed task-specific
profiles (for example, image models are not causal language models).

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
- Companion bundle schema, storage layout, and copying/catalog behavior need design.
- Runtime profiles and compatibility/version matrices require model-specific review.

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

Remaining phases are still proposed. An archived software version is not a promise
that all future CLI/SDK releases or all model architectures are compatible.
