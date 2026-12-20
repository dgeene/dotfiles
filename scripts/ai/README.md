# AI model archives

`archive-hf-model` preserves commit-pinned Hugging Face snapshots for later use,
plus separate GGUF inference artifacts. The default workflow downloads, checks
against the Hub, seals the local snapshot, copies it to NAS staging, verifies the
copy against the source hashes, then publishes the destination directory and
saves NAS checksums. Snapshots are ordinary uncompressed directories.

Choose the stages you need:

| Invocation | Result |
|---|---|
| No stage flags, or `--all` | Download, verify, copy to NAS, and save checksums. |
| `--download` | Download and seal a local snapshot with local checksums. No NAS copy. |
| `--sync` | Copy an existing local snapshot to NAS, verify it, and save NAS checksums. |
| `--checksum` | Verify an existing NAS snapshot and create missing checksum files. |
| `--verify` | Check an existing snapshot against its saved checksums; NAS is the default target. |
| `--archive` | Package an existing local snapshot as an optional uncompressed `.tar`. Add `--compression zstd` for compression. |

Explicit stage flags can be combined, for example `--download --sync`. `--all`
runs only the standard download/sync/checksum workflow and cannot be combined
with other stage flags. To archive to NAS later, use `--sync`; `--archive` selects
local tar packaging, which is separate from the NAS directory copy.

Original model weights can run on supported GPU runtimes directly. GGUF is a
runtime format, and quantization is a separate precision/size tradeoff. Prefer
the publisher's original released precision as the source for future conversions.
Neither a `.safetensors` extension nor this archive tool certifies original
precision, lineage, or compatibility with a particular converter/runtime.

## Requirements

- Python 3.9+ for offline operations; no additional Python packages for sync,
  verification, conversion recording, or packaging.
- For downloads: `huggingface_hub` in the Python interpreter running the script,
  supporting `HfApi.model_info(expand=...)`, and `hf` supporting
  `download --local-dir --revision` and
  `cache verify --local-dir --revision --fail-on-missing-files`.
  The CLI's required options and version are checked before download. Authentication
  uses standard saved Hub login or `HF_TOKEN`; do not put credentials in recipes
  or command arguments. `HF_ENDPOINT` must be an HTTP(S) URL without embedded
  credentials, query, or fragment.

The SDK retrieves metadata and explicitly serializes model-card fields: some CLI
versions lose these fields in `hf models info --format json`. A CLI installed in
an isolated environment does not make the SDK available to system Python. Use a
virtual environment, or (with `uv` available):

```sh
uv run --with huggingface_hub python scripts/ai/archive-hf-model Qwen/Qwen3-8B --download
```

Run that example from the checkout root. Use a Python version supported by the
installed SDK (recent SDK releases may require newer Python than offline operations).
CLI and SDK versions may differ; both are recorded. Compatibility is capability-based,
not a guarantee that every past or future release works. See development checks
below for the opt-in live contract test.
Additional requirements:

- For NAS/backup copies: `rsync` (including the older macOS version).
- For `.tar.zst`: `zstd`. Uncompressed `.tar` needs only Python.

The implementation supports Linux/macOS without requiring systemd, GNU tar,
or a particular GPU. NAS paths refer to locally mounted storage, not `host:path`
rsync destinations. The NAS root must already exist for `--sync` (including the
default workflow); `--backup-root` must exist whenever supplied. `--download`
alone needs neither NAS storage nor rsync. Mount the intended storage before
copying; an existing directory alone does not prove a NAS is mounted.

Run examples from `scripts/ai/`, or use the script's path from the checkout root.
Run `./archive-hf-model --help` for all options.
Replace `/mounted/...` and `/storage/...` examples with your actual storage paths,
and `FULL_COMMIT` placeholders with the archived revision's full 40-character SHA.

## Storage and immutability

Local storage defaults to `$XDG_DATA_HOME/hf-model-archives`, falling back to
`~/.local/share/hf-model-archives`. NAS defaults to `/mnt/ai-models`.
Override with `--local-root` / `HF_MODEL_DOWNLOAD_ROOT` and `--nas-root` /
`AI_MODELS_NAS_ROOT`. Choose a persistent disk with enough free space for the
source, staged copies, and any optional tar archive.

```text
<root>/
├── source/huggingface/<owner>/<model>/<full-commit>/
│   ├── config.json, tokenizer files, weights, model card, license, ...
│   └── archive-provenance/
│       ├── request.json
│       ├── download-<id>.json
│       ├── runtime.json          # Candidate artifacts and dependency assessment
│       ├── runtime/
│       │   ├── RUNNING.md        # Portable restore/setup overview
│       │   └── artifacts/<id>/   # Per-artifact guides and applicable examples
│       └── snapshot.json
├── inference/gguf/<owner>/<model>/<full-commit>/
│   ├── download/                 # GGUF files downloaded from this repo/commit
│   └── <conversion-name>/        # Local conversion of this source commit
└── metadata/checksums/
    ├── source/huggingface/<owner>/<model>/<commit>.sha256
    └── inference/gguf/<owner>/<model>/<commit>/<artifact>.sha256
```

The same relative paths apply on local, NAS, and backup storage. The owner is
the actual repository owner, including third-party quantization publishers.
Locally converted outputs use the source repository identity and commit.
`download` is reserved and cannot be a local conversion name.

Published snapshots are immutable **to this tool**, not protected by filesystem
permissions: reruns verify and reuse matching snapshots; conflicting files,
selections, or recipes fail without replacement. Old revisions retain their
bytes. Do not edit files inside a published snapshot or run converters there.
Use a separate working/output directory. `--rsync-delete` is retired and rejected.
`--force-download` can refresh an unfinished download, but cannot overwrite a
published snapshot.

A filtered selection occupies its own immutable snapshot. To archive another
selection of the same repository commit, supply a different positional
`model_name`, such as `Qwen3-8B-Q4_K_M` or `Qwen3-8B-Q8_0`. This changes the
`<model>` directory component, not the repository identity. Use the same
`model_name` for later sync, checksum, and verification stages, including when
supplying `--local-model-dir`.

Auto layout routes GGUF-only weights to `inference/gguf`; source weights, mixed
repositories, and unknown selections use `source/huggingface`. `--layout` changes
routing, not filtering. GGUF layout rejects recognized source-format weights.
Offline stages locate existing organized snapshots automatically; specify
`--layout source` or `--layout gguf` if both layouts exist for the same model/revision.

Old flat or mutable owner/model directories are not moved, deleted, or silently
adopted. Download the desired revision into a fresh snapshot to establish its
provenance. `--local-model-dir` can select a new exact download destination, or
an existing **sealed** snapshot for offline operations. Existing unmanaged
folders are rejected; a tar operation cannot reconstruct their original revision.

## Download and source checks

These examples archive complete publisher repositories from
[Qwen](https://huggingface.co/Qwen/Qwen3-8B) and
[Mistral](https://huggingface.co/mistralai/Mistral-7B-Instruct-v0.3).
Without `--include` / `--exclude`, every repository file is selected, including
any alternative weight formats or duplicate representations the publisher supplies.

```sh
# Source model: download, verify, copy to NAS, and save checksums
./archive-hf-model Qwen/Qwen3-8B --nas-root /mounted/ai-models

# Another publisher's source model, using the same workflow
./archive-hf-model mistralai/Mistral-7B-Instruct-v0.3 --nas-root /mounted/ai-models

# Local snapshot only, resolving a branch/tag or full commit
./archive-hf-model Qwen/Qwen3-8B --revision main --download

# Require the structural source checks to pass without warnings
./archive-hf-model Qwen/Qwen3-8B --download --require-source-complete
```

For GGUF, select the desired quantization instead of downloading every variant.
The examples below use filenames from the
[Qwen GGUF repository](https://huggingface.co/Qwen/Qwen3-8B-GGUF/tree/main) and a
[third-party Mistral GGUF repository](https://huggingface.co/bartowski/Mistral-7B-Instruct-v0.3-GGUF/tree/main):

```sh
# Publisher-provided Q4_K_M GGUF, downloaded and copied to NAS
./archive-hf-model Qwen/Qwen3-8B-GGUF Qwen3-8B-Q4_K_M \
  --include 'Qwen3-8B-Q4_K_M.gguf' --include 'README.md' \
  --include 'LICENSE*' --include 'params' --nas-root /mounted/ai-models

# Third-party Q5_K_M GGUF, with its model card and available conversion metadata
./archive-hf-model bartowski/Mistral-7B-Instruct-v0.3-GGUF Mistral-7B-Instruct-v0.3-Q5_K_M \
  --include 'Mistral-7B-Instruct-v0.3-Q5_K_M.gguf' --include 'README.md' \
  --include 'LICENSE*' --include '*.imatrix' --nas-root /mounted/ai-models
```

Filters are case-sensitive and apply to paths relative to the repository root;
quote patterns so your shell does not expand them. Inspect the repository file
list before choosing a filename. For split GGUFs, include every shard of the
selected variant, plus any required projector/encoder files for multimodal models.
`--include 'LICENSE*'` preserves matching files only when present; review notices
about missing terms. GGUF and filtered snapshots produce assessment notices in
normal mode, so do not use `--require-source-complete` for these examples.
Check that weights were selected: a mistyped weight pattern can still match only
the separately included metadata files and publish a snapshot with warnings.

Each download resolves a full commit before selecting or fetching files. It
records repository URLs, selected files, UTC invocation times, sizes, local
SHA-256 hashes, format labels, declared model-card lineage, archiver/Python/CLI/SDK
versions, and normalized Hub metadata including the complete returned card fields.
Empty or absent structured card metadata is explicitly marked unknown and produces
an assessment warning; it is not treated as proof that no lineage or terms exist.
This also makes `--require-source-complete` fail until reviewed using normal mode.
Existing sealed snapshots are never enriched in place; their provenance stays unchanged. Times refer to
the invocation and may include reuse of cached bytes. Mutable `.cache` metadata
is removed from the tool-owned staging directory before publication.

`hf cache verify` checks downloaded bytes against the pinned Hub revision before
publication. Full-repository selections also require no missing upstream files.
Filtered selections are checked against their selected file list locally and do
not require unselected files. `--skip-upstream-verification` explicitly skips
only this online verification, records that decision, and retains local and
transfer integrity checks.

The sealed `snapshot.json` contains an exact file/hash inventory and a
`source_assessment` report. Checks include:

- Whether filters omitted repository files.
- Whether selected weight indexes reference missing shards (always fatal).
- Presence of recognized weights, root config, tokenizer vocabulary, model card,
  and license files.
- Declared architecture, dtype, quantization configuration, and adapter/base
  dependencies. Missing or uncertain dependencies produce notices.

These are structural checks, not a test load or an inspection of tensor precision.
Full snapshots preserve custom code, chat templates, processors, and vision/audio
components when the repository supplies them, but external dependencies and
architecture-specific requirements still need review. No repository code is run.
`--require-source-complete` makes all assessment warnings fatal, including filtered
selections, GGUF artifacts, and unresolved adapter base requirements. Model-card
`base_model` ancestry alone is not treated as an inference dependency. Some valid
repositories will therefore need normal mode and manual review.

For adapters, archive the base model separately and attach its exact identity:

```sh
./archive-hf-model owner/adapter --download \
  --base-model-dir /storage/source/huggingface/owner/base/FULL_BASE_COMMIT
```

Repeat `--base-model-dir` for multiple dependencies. Each supplied snapshot is
verified; its repository, commit, and manifest hash are recorded. A missing or
mismatched declared base is reported. The base weights are not duplicated inside
the adapter snapshot and must be copied/backed up separately. An adapter remains
flagged as non-standalone, even when its base dependency is recorded.

## Artifact and dependency manifest

New downloads and newly recorded conversions include
`archive-provenance/runtime.json` (schema version 1), generated before sealing.
It is covered by snapshot hashes, verified copies, and tar packaging. No new CLI
flag or package is required for this structural assessment; no tensor files or
repository Python modules are loaded. The manifest drives the bundled run guides
below; it is **not proof that a model can run**.

The manifest describes candidate artifacts independently of directory layout:

- Each single GGUF or standard `-00001-of-00002.gguf` shard group is a separate
  artifact. Different quantizations and subdirectories stay separate, including
  repositories containing both GGUF and source weights. Missing numbered shards
  are listed even if the upstream selection was filtered.
- Source weight indexes define checkpoint groups. Conventional unindexed source
  shards are grouped heuristically with a warning. Separate weight formats remain
  separate groups. A `quantization_config` marks a declared quantized checkpoint;
  `.safetensors` alone never certifies original precision.
- `adapter_model*` weights identify candidate adapters. Their `adapter_config.json`
  declares required base weights where available. Nonstandard adapter names remain
  uncertain rather than silently inferred to be standalone.
- Filename-based tokenizer, chat-template, processor, custom-code, and multimodal
  components are recorded as supporting-file candidates. Recognized projectors
  and encoders are not presented as standalone main GGUFs. Associations are not
  verified; root support files may be shared, while a root architecture declaration
  is not automatically applied to arbitrary nested weights.
- Local custom-code references from `auto_map` are checked for candidate module
  files; external code repositories are unresolved dependencies. Imports and
  transitive package dependencies are not inspected or executed.
- Omitted support-file candidates are listed for each group. Their applicability
  may be unknown: a missing projector is not automatically required for text-only
  use, and tokenizer files may be embedded in GGUF rather than separate files.

Each artifact records its ID, kind, files, optional weight index, declared metadata,
`missing_files`, support candidates, dependencies, and warnings. `structural_status`
is `missing_files` or `needs_review`; `runtime_compatibility` is always `untested`.
No absence of warnings is a runtime certification. GGUF architecture, embedded
metadata, tensor types, and adapter status are not parsed in this phase. Unrecognized
formats and auxiliary-only/metadata-only selections are explicitly reported.
Metadata inspection uses a 4 MiB per-JSON-file bound in the artifact assessment;
oversized metadata is reported as uninspected, not assumed complete.

Dependency relationships have separate meanings:

| Relationship | Meaning |
| --- | --- |
| `ancestry` | Model-card lineage; does not imply that the ancestor is needed for inference. |
| `runtime` | An adapter base, declared custom-code reference, or candidate supporting file. |
| `conversion_input` | Source snapshot, converter identity, dependency lock files, and calibration inputs recorded for a local conversion—not automatically inference dependencies. |

`--base-model-dir` supplies verified identities (repository, commit, snapshot hash).
An exact declared revision match is `pinned_snapshot_supplied`, not a compatibility
claim. A supplied base whose requested revision is a branch/tag or unspecified is
`revision_unresolved`; absent matches are `unresolved`. Model/code dependencies
are never automatically downloaded or copied with the dependent snapshot.

Missing indexed source shards remain fatal as before. Other identified missing
files are reported in the runtime manifest and download assessment; normal mode
can preserve incomplete material with warnings. `--require-source-complete` rejects
these download-assessment warnings, but is **not** a general runtime-ready gate and
does not certify all runtime-manifest warnings. Conversion recording preserves its
assessment without executing the recorded recipe or testing the output.

Existing sealed snapshots are reused unchanged, even if they have no `runtime.json`.
Do not add one by hand: it would invalidate their inventory/baseline. Separate,
hash-bound companion bundles for old snapshots are supported by `model-backfill`
below; catalog scans link embedded and companion guides without claiming inference
compatibility.

## Bundled run guides

New downloads and conversion imports also contain
`archive-provenance/runtime/RUNNING.md`. Open this after restoring a snapshot; it
links to a guide for each artifact under `runtime/artifacts/<stable-id>/RUNNING.md`.
The ID is derived from the artifact identity, not a guessed model name. Each guide
includes the exact artifact assessment, missing files, candidate dependencies,
software prerequisites, memory/backend caveats, and a restore-test checklist.
These files are sealed, copied and packaged with the model, so no dotfiles checkout
is needed to read them. No inference framework is installed or executed by archiving.

All generated recipes are **suggested and untested**, not publisher-attested or
compatibility-certified. No known-good runtime version or lockfile is invented.
Select compatible runtime commits/package versions from the archived model card
and runtime documentation, then record a successful test outside the sealed snapshot.
The download CLI/SDK versions do not identify a tested inference environment.

- **GGUF:** a per-artifact guide contains llama.cpp source/build prerequisites,
  a reviewed-commit placeholder, CPU CLI and localhost server examples using the
  selected local GGUF, GPU/backend guidance, split-file and multimodal caveats.
  Split examples pass the first shard and require the complete shard set.
- **Ollama:** the GGUF guide explains local installation/service, import/run commands,
  additional disk usage, architecture/template checks and split-file handling.
  An adjacent `Modelfile.example` is inert: copy it to a working directory and
  replace its absolute-path placeholder. No TEMPLATE, stop tokens or SYSTEM prompt
  are guessed. Use an unused local model name. Projector/adapter pairing remains
  unresolved where metadata does not establish it.
- **Source checkpoints:** a conditional Transformers completion example is included
  only for declared text-generation checkpoints with an architecture, candidate
  tokenizer, safetensors weights, no identified missing files, and no detected
  custom-code/multimodal requirement. Loading uses local paths, offline flags,
  `trust_remote_code=False` and `use_safetensors=True`. The conservative CPU float32
  example can require much more RAM than the archived precision. Dependencies are
  installed only in a separate virtual environment after choosing compatible versions.
  Directory loading selects the runtime's default weight representation; prepare a
  reviewed working copy when alternative representations coexist.
- **Other source artifacts:** adapters, declared quantized checkpoints, unknown tasks,
  image/audio/multimodal models, custom-code models and pickle-based weights receive
  review instructions rather than a generic runnable example. Adapter bases and
  frameworks, quantization kernels, task pipelines/processors and custom code need
  model-specific review. Source profiles explain optional supported conversion to
  GGUF without assuming every architecture or source precision can be converted.

The guides never download missing model dependencies automatically, enable remote
code, modify a snapshot, or expose a server publicly. Example commands are for
manual use after review. Define `MODEL_ROOT` as the absolute restored snapshot path
and `WORK` as a separate absolute writable directory; replace all version/path
placeholders first. Install software online before an offline restore drill.

Guide generation resumes idempotently in unfinished staging directories when the
contents match; conflicts fail without replacing files. Already sealed snapshots
are reused unchanged, including those with a runtime manifest but no guides.
Do not retrofit files into them by hand; use the companion backfill workflow below.

## Backfill existing snapshots without changing them

`bin/model-backfill` (implementation: `scripts/ai/backfill-hf-model`) creates
immutable, checksummed companion directories for existing sealed snapshots.
It needs only Python 3.9+ offline; `--check-hub` additionally needs the SDK in that
Python environment. Run these examples from the checkout root:

```sh
# By default, fully rehash this model before creating its companion.
./bin/model-backfill --archive-root /storage/hf-model-archives \
  /storage/hf-model-archives/source/huggingface/owner/model/FULL_COMMIT

# Explicitly process all sealed snapshots in one storage root.
./bin/model-backfill --archive-root /storage/hf-model-archives --all

# Optional: query metadata at the exact archived commit, never current main.
./bin/model-backfill --archive-root /storage/hf-model-archives \
  --check-hub /storage/hf-model-archives/source/huggingface/owner/model/FULL_COMMIT
```

The root defaults to `HF_MODEL_DOWNLOAD_ROOT` or the archiver's XDG data default.
There are no automatic model downloads, inference runs or NAS copies. Snapshot
files and their external checksum baselines are never created, edited or replaced.
A mismatching existing baseline stops backfill. A missing external baseline remains
`missing`; matching embedded hashes cannot reconstruct its historical authenticity.

Offline recovery uses matching archived download records and simple archived
model-card frontmatter, recording source fields and hashes. Richer structured
metadata takes precedence over simple card fields; complex YAML remains unknown.
`--check-hub` explicitly fetches full card metadata and the file list at the sealed
commit, records the SDK version and configured endpoint, and requires an exact
commit match. Saved URLs never select the endpoint; mismatching endpoints fail.
Authentication uses normal HF settings. Backfill does not rewrite original
provenance or pretend it recovered the original download environment.

Companions live outside all model snapshots:

```text
<root>/metadata/companions/<snapshot-manifest-sha256>/
├── <companion-manifest-sha256>/
│   ├── companion.json             # Binding, evidence, document hashes
│   ├── RUNNING.md                 # Start here; MODEL_ROOT is the MODEL snapshot
│   ├── metadata-recovery.json     # Field sources and effective metadata
│   ├── archive-provenance/
│   │   ├── runtime.json
│   │   └── runtime/...            # Per-artifact suggested guides
│   └── test-records/...           # Optional user-reported inference records
└── <companion-manifest-sha256>.sha256
```

Each bundle is bound to the original `snapshot.json` SHA-256; its own manifest and
adjacent checksum sidecar protect companion bytes. Creation stages files before
publication. Existing bundles/baselines must match and are never overwritten.
Different metadata, generator versions, or evidence produce another content-addressed
bundle rather than replacing an earlier assessment. Full fresh verification includes
a new check time and can therefore produce another bundle. Reusing identical
historical evidence and metadata reuses the same bundle. Retain bundles according
to your preservation policy; the tool does not remove older assessments.

Open the companion's top-level `RUNNING.md`. `MODEL_ROOT` must point to the original
or restored **model snapshot**, not the companion directory. Keep snapshot and
companion together. A companion does not fill absent model files, license terms,
projectors or dependencies, and its guides remain suggested/untested.

### Reuse a previous full verification report

Large archives can explicitly reuse a completed JSONL verification report instead
of rehashing weights. Metadata is still hashed now. The report must contain one
matching `snapshot_complete` result (relative snapshot path, snapshot manifest SHA,
correct file count, `internal_integrity: verified`, empty errors, and UTC `time`)
and an `event: finished` record, with no failure event:

```sh
./bin/model-backfill --archive-root /storage/hf-model-archives --all \
  --verification-report /path/to/completed-verification.jsonl
```

This is recorded as **historical, user-supplied evidence**, not current weight
verification or independent attestation. A report for a different manifest, incomplete
run, mismatched inventory count, or failed check is rejected. Reports are not
cryptographically authenticated. File sets, metadata hashes and existing external
baseline consistency are checked again. Changed weights may require a fresh full
verification; historical evidence cannot detect later corruption in unread weights.

### Record an actual runtime test

Inference is opt-in and manual. Test the intended restored artifact using its
reviewed guide after installing a compatible runtime. Do not enable arbitrary
remote code automatically. Save a **non-secret** JSON report outside the snapshot:

```json
{
  "snapshot_sha256": "FULL_SNAPSHOT_MANIFEST_SHA256",
  "artifact_id": "EXACT_ID_FROM_RUNTIME_JSON",
  "runtime": {"name": "ACTUAL_RUNTIME", "version": "ACTUAL_VERSION_OR_COMMIT"},
  "command": ["ACTUAL_EXECUTABLE", "ACTUAL_ARGUMENT"],
  "environment": {"os": "ACTUAL_OS", "architecture": "ACTUAL_ARCH", "device": "ACTUAL_DEVICE"},
  "outcome": "passed",
  "tested_at": "ACTUAL_UTC_TIMESTAMP"
}
```

Also record context, concurrency, quantization, template, accelerator drivers,
offload settings, peak RAM/VRAM and speed when relevant. Import the record for one
selected snapshot using repeatable `--test-record /path/to/test.json` along with
its usual backfill options. The snapshot hash and artifact ID must match. Both
passed and failed results are preserved as **user-reported**, never independently
attested; importing a report does not run anything or change generated recipes to
"tested". Test reports may contain sensitive paths/prompts; review before importing.

### Verify and copy companions

```sh
./bin/model-backfill --verify-companion /storage/hf-model-archives/metadata/companions/SNAPSHOT_HASH/BUNDLE_HASH
```

This verifies companion bytes and their sidecar, not the original model weights.
Standard `archive-hf-model --sync` and tar packaging operate on snapshots only;
they **do not automatically carry external companions**. After copying and verifying
the model snapshot separately, copy its companion to an existing separate storage
root with the same relative layout:

```sh
./bin/model-backfill --archive-root /storage/hf-model-archives \
  --verify-companion /storage/hf-model-archives/metadata/companions/SNAPSHOT_HASH/BUNDLE_HASH \
  --copy-to /mounted/ai-models
```

`--copy-to` can also accompany backfill creation. It requires the matching snapshot
manifest already at the destination, copies only companion documents and the sidecar,
verifies their hashes and refuses conflicting existing data. This is **not model
weight verification**: perform the ordinary snapshot/NAS verification separately.
The target root must exist, be separate and non-overlapping; confirm that intended
storage is mounted. No mounts, source deletion, pruning or retention changes occur.

Rerun `model-catalog` after creation or copying; it links companions by snapshot
hash, including relocated or mirrored copies. Preserve the entire companion bundle
and its adjacent sidecar when making independent backups or tar packages of metadata.

## Verified NAS and independent copies

### Download now, copy to NAS later

The download stage creates a sealed local snapshot and local checksums. It does
not require the NAS to be mounted. This example chooses an explicit local root
and reuses it when copying later:

```sh
# Stage 1: download and verify locally
./archive-hf-model Qwen/Qwen3-8B --download \
  --local-root "$HOME/models/hf-archives"

# Stage 2: after mounting the NAS, copy the already downloaded revision
./archive-hf-model Qwen/Qwen3-8B --sync --revision FULL_COMMIT \
  --local-root "$HOME/models/hf-archives" --nas-root /mounted/ai-models
```

Replace `FULL_COMMIT` with the commit directory in stage 1's final `Local` path,
or read `repository_commit` in that snapshot's
`archive-provenance/snapshot.json`. For this source model, the local path is
`$HOME/models/hf-archives/source/huggingface/Qwen/Qwen3-8B/FULL_COMMIT`.
`--sync` performs no Hub lookup or download: it verifies the snapshot, copies it,
and writes NAS checksums. A separate `--checksum` flag is unnecessary. The local
snapshot remains in place.

Alternatively, provide the exact sealed directory printed by stage 1; the tool
reads the revision and layout from its manifest:

```sh
./archive-hf-model Qwen/Qwen3-8B --sync \
  --local-model-dir "$HOME/models/hf-archives/source/huggingface/Qwen/Qwen3-8B/FULL_COMMIT" \
  --nas-root /mounted/ai-models
```

The same two stages work for a selected GGUF. Preserve the custom `model_name`
when copying later; download filters do not need to be repeated for `--sync`:

```sh
# Stage 1: local GGUF snapshot only
./archive-hf-model Qwen/Qwen3-8B-GGUF Qwen3-8B-Q4_K_M --download \
  --include 'Qwen3-8B-Q4_K_M.gguf' --include 'README.md' \
  --include 'LICENSE*' --include 'params' --local-root "$HOME/models/hf-archives"

# Stage 2: use this GGUF repository's commit, not the source model's commit
./archive-hf-model Qwen/Qwen3-8B-GGUF Qwen3-8B-Q4_K_M --sync \
  --revision FULL_GGUF_COMMIT --local-root "$HOME/models/hf-archives" \
  --nas-root /mounted/ai-models
```

The GGUF snapshot is under
`inference/gguf/Qwen/Qwen3-8B-Q4_K_M/FULL_GGUF_COMMIT/download/` on both roots.
Its commit appears immediately before `/download/` in the final `Local` path.
For sync/checksum/verification stages, `--revision` must be the **full commit SHA**
unless supplied via a sealed `--local-model-dir`; these stages never resolve
`main` online. Continue using your selected roots on subsequent commands, or set
`HF_MODEL_DOWNLOAD_ROOT` and `AI_MODELS_NAS_ROOT` as machine-local defaults.

### Independent copies and verification

The following examples use the configured/default local and NAS roots:

```sh
# Also preserve an independent directory copy
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT \
  --sync --backup-root /mounted/second-storage

# Copy from an existing NAS snapshot when local storage is unavailable
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT \
  --checksum --backup-root /mounted/second-storage
```

`--backup-root` adds a verified copy when combined with download, conversion,
sync, checksum, or archive stages. With no stage flags it adds to the default
workflow. Roots must be separate and non-overlapping; the tool cannot establish
whether two paths are on physically independent devices. Choose independent
storage and retain it according to your backup policy. Directory copies and tar
packaging do not automatically provide offsite protection or NAS snapshots.

Transfers verify the source snapshot, copy into a hidden sibling directory, and
compare the destination's exact file set and hashes against the source before a
same-filesystem rename publishes it. Saved checksum files also cover the embedded
manifest. Existing destinations must match; corruption never becomes a new baseline.
`--checksum` verifies the sealed NAS snapshot and creates missing checksums, but
never replaces an existing checksum baseline.

Interrupted downloads and copies remain in hidden `.*.download-partial` or
`.*.copy-partial` directories. Rerun with the same full revision, model name,
roots, and download selection/options to resume; `main` may have moved since the
interruption. For an unfinished download, the pinned commit is recorded in the
staging directory's `archive-provenance/request.json` under `commit`. Publication
locks prevent concurrent writers; after a killed process, remove an empty stale
`.lock` directory only after confirming no writer is running. Conflicting staging
requests must be reviewed and moved aside manually. Published data is never
removed automatically. Directory publication is atomic, but this is not a
power-loss durability guarantee for every filesystem or NAS implementation.

Periodically verify saved copies, including the external checksum baseline:

```sh
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT --verify
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT --verify --verify-target local
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT --verify \
  --verify-target backup --backup-root /mounted/second-storage
```

Verification-only operations do not create missing baselines or copy data.
Checksums detect changes; they are not signatures against an attacker who can
replace both data and manifests. Hashing and verification read large files in
full, potentially several times; budget disk/NAS bandwidth accordingly.

## Record a local GGUF conversion

Run conversion/quantization in a separate workspace with a converter that supports
the architecture. Preserve the original source snapshot. Keep dependency locks,
converter commit, commands, environment versions, and any calibration data or
importance matrix used. Multimodal outputs may need separate projector/encoder
files; include all runtime artifacts in the output directory.

Create a local JSON recipe, replacing the descriptive placeholders with actual
paths, versions, commits, and commands:

```json
{
  "name": "q4-k-m",
  "source_directory": "/storage/source/huggingface/Qwen/Qwen3-8B/FULL_SOURCE_COMMIT",
  "converter": {
    "repository": "https://github.com/ggml-org/llama.cpp",
    "commit": "FULL_40_CHARACTER_CONVERTER_COMMIT"
  },
  "commands": [
    ["python", "convert_hf_to_gguf.py", "source", "--outfile", "work/model-bf16.gguf", "--outtype", "bf16"],
    ["build/bin/llama-quantize", "work/model-bf16.gguf", "outputs/model-Q4_K_M.gguf", "Q4_K_M"]
  ],
  "environment": {"python": "ACTUAL_VERSION", "platform": "ACTUAL_OS_AND_ARCHITECTURE"},
  "dependency_files": ["requirements-lock.txt"],
  "calibration_files": []
}
```

`source_directory`, `dependency_files`, and `calibration_files` paths are relative
to the recipe file unless absolute. Entries in `commands` are recorded verbatim;
include the original working directory in `environment` when it matters. The recipe
must contain exactly the top-level keys shown. The converter commit must be a
full lowercase SHA. `dependency_files` must be nonempty; use
`calibration_files: []` when no calibration was used. Otherwise list the data and
importance-matrix files to preserve. Only include non-secret files and commands.

```sh
./archive-hf-model Qwen/Qwen3-8B \
  --record-conversion /work/recipe.json --local-model-dir /work/outputs --sync

./archive-hf-model Qwen/Qwen3-8B --revision FULL_SOURCE_COMMIT \
  --conversion-name q4-k-m --verify
```

`--record-conversion` alone imports locally; the example also adds `--sync` to copy
the result to NAS. The input `--local-model-dir` is the converter's output directory;
the imported snapshot is published under `--local-root` in the GGUF layout.

Import verifies the source snapshot, copies the existing GGUF outputs, bundles
and hashes dependency/calibration files and the source manifest, then seals a
separate conversion snapshot. It records commands and environment as
**user-reported**, never executes them, and does not attest that the reported
commands produced the outputs. Use a new conversion name if any output, recipe,
or input changes. Downloaded third-party GGUF provenance records its publisher's
revision; it does not invent a conversion recipe.

## Markdown download catalog

`model-catalog` scans local and NAS storage offline by default and creates or updates a
Markdown catalog. The offline scan needs only Python 3.9+ and does not modify model snapshots.
Run it from the repository root:

```sh
# Scan both roots; write LOCAL_ROOT/MODEL-CATALOG.md
./bin/model-catalog --local-root /storage/hf-model-archives --nas-root /mounted/ai-models

# Scan just local storage using the archiver's existing defaults/environment
./bin/model-catalog --local-only

# Save a combined catalog on both storage systems
./bin/model-catalog --local-root /storage/hf-model-archives --nas-root /mounted/ai-models \
  --output /storage/hf-model-archives/MODEL-CATALOG.md \
  --output /mounted/ai-models/MODEL-CATALOG.md

# Read-only preview; --nas-only similarly limits scanning to the NAS
./bin/model-catalog --local-only --stdout
```

The implementation is `scripts/ai/catalog-hf-models`; `bin/model-catalog` is a
symlink to it. Both entry points accept the same flags. Roots use the same
`HF_MODEL_DOWNLOAD_ROOT`, `AI_MODELS_NAS_ROOT`, and XDG defaults as the archiver.
With `--nas-only`, the default output is `NAS_ROOT/MODEL-CATALOG.md`.
For remote storage, run the command on that machine or use a locally mounted
path; roots are filesystem paths, not SSH URLs.

The index includes a model overview and a section per revision/artifact with:

- A short excerpt from the archived model card, with a metadata-based fallback.
- Repository/revision links, source versus GGUF artifacts, formats, and filename
  quantization labels. Identical snapshot manifests share an entry listing both
  local and NAS copies; different revisions, selections, and recipes stay separate.
- Declared architecture/dtype, base model, task, language, license, recorded
  conversion tool, download timestamps, and readiness warnings where available.
- Each copy's directory, file count, total file size, and weight-file size.
  Sizes are logical file sizes, not disk allocation or runtime memory estimates.
- A separate filename/size list for `.tar` and `.tar.zst` packages.

The scan covers `source/huggingface` and `inference/gguf`, plus packages under
`archives`. Older weight/config directories within these layouts are listed as
**unsealed**, with unknown revisions and path-inferred repository names. Arbitrary
flat directories and the Hugging Face Hub cache are not cataloged. Hidden staging
directories and nested directory symlinks are skipped; a symlink for the storage
root itself is supported. Model cards/configs are read in bounded amounts;
weights are only statted, and tar packages are never decompressed.

Runtime sections link embedded guides and hash-bound external companions. They
show candidate artifacts, missing files, unresolved runtime dependencies, recorded
integrity evidence, external model-baseline status and user-reported inference
records separately. All matching companion versions are shown; the catalog does
not silently pick one as authoritative or turn a claimed test into certified support.
Companion documents and their adjacent baselines are verified during the scan;
malformed, missing or changed companion metadata aborts before replacing the catalog.

This is a catalog, not model-weight checksum verification: sealed entries have a
manifest, but the scan does not prove their model bytes match. Historical model
verification evidence is labeled as such; verifying small companion documents is
not a new model integrity check. Missing/extra recorded files are
flagged. Model-card prose and metadata are publisher declarations, not independently
verified capabilities or hardware requirements. Simple scalar/list card fields
are supported without requiring a YAML library; complex YAML remains unknown.

Rerun the command to refresh the catalog after downloads, copies, or removals.
Each output is replaced atomically only after a successful scan. Missing roots,
unreadable files, or malformed metadata cause failure and preserve the previous
catalog. Use `--local-only` when the NAS is unavailable instead of publishing an
incomplete combined catalog. Ensure the NAS is actually mounted: an existing
empty mount directory cannot be distinguished from an intentionally empty archive.

Outputs must end in `.md` and stay outside model directories. The command only
replaces files bearing its generated-file marker, protecting unrelated Markdown
documents. Generated catalogs should live on storage outside this repository;
keep personal notes in a separate file because refresh replaces generated content.

### Check whether archived revisions are behind upstream

Add `--check-upstream` to query Hugging Face metadata and include an upstream
status column and detailed comparison for each sealed snapshot:

```sh
# Refresh the combined local/NAS index, including upstream status
./bin/model-catalog --check-upstream

# Check local archives and preview the result without writing an index
./bin/model-catalog --local-only --check-upstream --stdout

# Explicitly compare every archived repository against main
./bin/model-catalog --check-upstream --upstream-revision main
```

Online checks require the `huggingface_hub` Python package **in the interpreter
running the catalog**. This may already be installed with `hf`; an isolated
`hf` installation via pipx or `uv tool` does not make it importable in every
Python environment. If needed, create a virtual environment, install a compatible
`huggingface_hub` there, and invoke the script with that environment's Python.
For example, with `uv` available:

```sh
uv run --with huggingface_hub python scripts/ai/catalog-hf-models \
  --local-only --check-upstream
```

The SDK uses its normal `HF_TOKEN` / saved Hub login and `HF_ENDPOINT` settings.
Credentials are never written into the catalog. A saved source URL that does
not match the configured endpoint is skipped rather than automatically contacting
a server named by archive metadata. Without `--check-upstream`, the SDK is not
imported and there are no network or authentication calls.

The comparison includes:

- **Tracked revision:** `--upstream-revision` overrides all models. Otherwise the
  most recent matching download record's branch/tag is used. A missing record or
  a pinned SHA falls back to `main`, explicitly labeled in the result. A saved tag
  remains a tag comparison; use `--upstream-revision main` to check a moving branch.
- **Latest SHA and check time:** the selected ref is resolved once per repository
  per scan. History and file-tree requests are pinned to that SHA so a branch
  update during the scan cannot mix revisions.
- **Commits behind:** `Current` means the SHAs match. Otherwise the complete Hub
  histories are compared, counting commits reachable from the selected revision
  but not the archived revision. This avoids relying on download dates or a
  commit's position in a date-sorted list. If the archived SHA is absent from
  that history, the status is `Diverged/unknown ancestry` and the count stays
  unknown; it is never guessed from timestamps.
- **Changed files:** added, removed, and modified paths are detected by comparing
  upstream Git blob IDs, including LFS pointer blobs. Categories distinguish
  weights/indexes, runtime/config/tokenizer files, documentation/license files,
  and other changes. This is a comparison of two upstream trees, not a checksum
  comparison against the local bytes. A metadata-only change to an LFS pointer
  may count as a changed file even when its tensor payload is unchanged.
- **Selection impact:** each changed path is marked if it was previously archived.
  The comparison still shows newly added files and changes outside filtered
  selections. It lists up to 100 changed paths, with category totals covering all
  changes. An empty file diff can occur even when commit history advanced.

Downloaded third-party GGUFs are compared against **their publisher's repository**.
Locally converted GGUFs compare the recorded **source repository and source commit**,
using the embedded source manifest to identify previously archived paths. That
checks whether the source changed; it does not check for newer converter software,
re-run quantization, or promise that a new conversion would be better. Unsealed
downloads have no authoritative revision and are not compared. Tar packages are
still only listed by filename and size.

Requests read repository metadata only: no model files are downloaded, no weights
are read, and snapshots remain unchanged. Matching local/NAS copies and repeated
repository revisions reuse request results within the scan. The SDK handles
pagination; repositories with long histories or many files can take longer.

Authentication errors, missing repositories/revisions, rate limits, timeouts,
and incomplete responses are rendered as **Unavailable/Unknown**, with the check
time. A history failure can leave file differences available, and a file-tree
failure can leave a commits-behind count available; missing results are never
rendered as zero changes. Such per-repository failures do not abort the catalog
update: a successful scan exits zero and includes explicit failure notes. A
missing SDK or local scan failure still aborts before replacing the index.

Each catalog regeneration is a fresh report. A later offline scan omits upstream
results instead of retaining stale statuses. Upstream checks do not refresh
snapshots automatically; use the archiver to preserve a new revision separately.

## Find candidates for your hardware

`bin/model-fit` (implementation: `scripts/ai/select-archived-models`) produces a
read-only hardware shortlist from embedded runtime manifests or verified companion
metadata. Run it **where the archive is accessible**, passing the target machine's
memory; the command need not run on the GPU machine. For example, on the archive
host or against mounted storage:

```sh
# Example RTX 3070 8 GiB + 32 GiB system RAM; replace RAM with the actual total.
./bin/model-fit --archive-root /storage/hf-model-archives \
  --vram 8 --ram 32 --provider ollama

# Inspect every quantization, including exclusions/review-only cases.
./bin/model-fit --archive-root /storage/hf-model-archives \
  --vram 8 --ram 32 --provider ollama --all-variants --show-all

# Full artifact paths, guide links, assumptions, and evidence for automation.
./bin/model-fit --archive-root /storage/hf-model-archives \
  --vram 8 --ram 32 --provider ollama --json
```

Python 3.9+ only; no SDK, network calls, weight reads, GPU detection, runtime
installation or writes. Root defaults match `HF_MODEL_DOWNLOAD_ROOT` and XDG data
storage. All memory arguments are **GiB**. Supported runtime names are `ollama`,
`llama.cpp`, `lmstudio`, `transformers`, and `vllm`; this is local-runtime screening,
not a remote API provider lookup. Snapshots without runtime profiles are reported
as unassessed; create companions with `model-backfill` first.

Defaults reserve 1 GiB GPU memory and 4 GiB system RAM. The estimated loaded budget
is `selected weight size × 1.1 + 1 GiB` for runtime/cache overhead. Change these
assumptions with `--gpu-reserve`, `--ram-reserve`, `--weight-factor` and
`--runtime-overhead`. **KV-cache size is not calculated from context or architecture**;
longer context, concurrency, loading-time peaks, drivers, and model-specific buffers
can exceed the allowance. System RAM conservatively budgets the full loaded weights
even for GPU candidates. This is a screening heuristic, not a measured memory model.
Apple unified memory is not modeled: do not count the same physical memory twice.

Results distinguish GPU candidates, CPU/offload candidates, insufficient memory,
incomplete artifacts, unresolved dependencies and runtime-review cases. Known
PrismML/custom ternary quantizations or fork requirements are flagged rather than
assumed supported in stock Ollama/llama.cpp. This is deliberately not a complete
runtime compatibility database. Only an imported matching passed test record is
labeled **user-reported**, with its runtime version; that does not establish support
for a different machine or release. Missing or conflicting profiles remain uncertain.

The default shortlist includes GGUF memory candidates for GGUF runtimes. Raw/source
models for Transformers/vLLM are review-only (`--show-all`) because task, dtype,
dequantization and kernel requirements are not established by disk size. Adapters
and auxiliary/projector/draft files are not standalone model recommendations.
Multimodal candidates are estimated for **text-only** use; projector/vision/audio
memory and correct pairing need separate review.

By default, choose the largest artifact at the best memory tier per repository,
then show up to 10 rows; **file size is not a model-quality ranking**. Revisions can
share a repository; inspect the JSON commit/artifact paths for exact selection.
Use `--all-variants` to list them separately and `--limit 0` for unlimited output.
You must still test architecture/quantization support in your actual runtime.

## Hardware requirements for inference

An archived model needs both a compatible runtime/GPU and enough memory to run.
The archive tool preserves metadata but does not calculate hardware requirements
or test runtime compatibility.

1. Inspect the snapshot's `README.md` for the publisher's usage instructions and
   dependencies. Check `config.json` for architecture, `dtype` / `torch_dtype`,
   and `quantization_config`. The `source_assessment` in
   `archive-provenance/snapshot.json` summarizes declared values and warnings;
   these declarations are not verified tensor precision. Identify the exact GGUF
   variant or complete set of weight shards you intend to load, including any
   required base model or multimodal components.
2. Estimate weight memory as `total parameters × bits per parameter ÷ 8` bytes.
   For an 8-billion-parameter model, theoretical weights alone require:

   | Precision | Approximate weight memory (decimal GB) |
   |---|---:|
   | FP32 | 32 GB |
   | FP16 / BF16 | 16 GB |
   | 8-bit | 8 GB |
   | 4-bit | 4 GB |

   These are not total VRAM requirements. Quantization metadata, runtime working
   memory, and the KV cache add overhead. Longer context and more simultaneous
   requests can substantially increase memory use. Use actual selected weight
   sizes to refine the estimate, allowing for the runtime's loaded precision;
   compressed tar size does not estimate runtime memory. For mixture-of-experts
   models, use total parameters for weight storage, not just active parameters.
   See the [Hugging Face cache documentation](https://huggingface.co/docs/transformers/main/en/kv_cache).
3. Check that your runtime version supports the exact model architecture,
   quantization, GPU, drivers, and operating system. For example,
   [llama.cpp](https://github.com/ggml-org/llama.cpp) runs supported GGUF models
   using backends such as NVIDIA CUDA and Apple Metal, and supports CPU execution
   and mixed CPU/GPU loading. Offloading requires sufficient system RAM and can
   reduce speed. On Apple silicon, budget available unified memory shared with
   the OS and other applications. Enough memory alone does not prove compatibility.
4. Test the exact artifact at your intended context length and concurrency.
   Record peak memory and generation speed; loading successfully does not prove
   the model is fast enough for your use. These estimates concern inference;
   training and fine-tuning have different memory requirements.

Keep a test record outside the sealed snapshot, such as under
`$XDG_STATE_HOME/hf-model-archives` (default `~/.local/state/hf-model-archives`).
Record the model revision and artifact, quantization, runtime/version, OS/driver,
GPU and VRAM (or Mac/unified memory), system RAM, context length, concurrency,
offloading settings, peak memory, and measured speed. Do not edit the published
snapshot to add hardware notes.

## Optional packaging and restore checks

Ordinary uncompressed directories remain the default storage format; the standard
workflow does not create a tar archive. `--archive` optionally packages a snapshot
as an uncompressed `.tar`. Compression is not required for preservation, checksums,
or verification. Enable zstd only when its storage/transfer savings justify the
extra compression/decompression work; measure savings on your actual artifacts.

```sh
# Optional uncompressed tar (no zstd dependency)
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT --archive

# Opt in to zstd compression
./archive-hf-model Qwen/Qwen3-8B --revision FULL_COMMIT --archive --compression zstd
```

Archives default beside the local snapshot, named
`<model>-<commit>[-<artifact>].tar`, or `.tar.zst` with `--compression zstd`.
`--archive-dir` / `--archive-path`
choose another location outside the snapshot; explicit filenames must end in
`.tar` or `.tar.zst`, which determines their compression even when `--compression`
is supplied. An explicit `.tar.zst` path also opts into compression. Existing archives are
verified and reused, never overwritten. Archive publication requires filesystem
hard-link support for the temporary and final archive in the same directory.

Creation reads back every archived file and compares it with the source inventory
before publishing. By default it also creates `<archive>.sha256`.
`--no-archive-checksum` explicitly omits that sidecar. `--archive-checksum` validates
an existing archive internally before initializing a missing sidecar; it cannot
establish the historical authenticity of an archive whose baseline was lost.

Copy the archive and its sidecar together, then verify both the archive hash and
all embedded file hashes, without extracting:

```sh
./archive-hf-model Qwen/Qwen3-8B --verify-archive \
  --archive-path /mounted/second-storage/Qwen3-8B-FULL_COMMIT.tar
```

For a restore drill, extract the verified archive into a fresh empty directory:

```sh
mkdir /storage/restore-check
tar -xf /mounted/second-storage/Qwen3-8B-FULL_COMMIT.tar -C /storage/restore-check
```

For an optionally compressed archive, verify its `.tar.zst` path above, then
extract into a fresh empty directory:

```sh
mkdir /storage/restore-check-zstd
zstd -dc /mounted/second-storage/Qwen3-8B-FULL_COMMIT.tar.zst \
  | tar -xf - -C /storage/restore-check-zstd
```

Source archives contain a top-level commit directory; GGUF archives contain the
artifact directory (`download` or the conversion name). Preserve the external
checksum tree too. From the restored snapshot directory, `sha256sum -c` with the
saved snapshot `.sha256` validates the restored files (macOS: `shasum -a 256 -c`).
Test loading/converting a restored model with its intended runtime as a separate
compatibility check. Keep the original and an independent verified copy until
your restore and retention requirements are satisfied; the tool never deletes them.

## Development checks

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
```

Run from the repository root. Tests use small temporary fixtures and mocked Hub
calls; rsync transfers and tar/zstd restore checks run locally when available.
The default suite makes no Hub requests.

Opt in to actual SDK/CLI contract checks (public model metadata, a small README
file in temporary storage, repeated include/exclude options, and upstream verification;
no weights or model code are loaded):

```sh
HF_ARCHIVE_LIVE_TESTS=1 PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -s tests -p 'test_archive_hf_integration.py'
```

Live checks require network access, `hf`, and the SDK in that Python environment.
Use public-Hub endpoint settings. Authentication follows the usual HF environment.
Run these checks when upgrading either CLI or SDK; CLI help checks alone cannot
prove download/filter semantics. Hub failures report access/revision/rate-limit or
network/compatibility guidance without copying raw SDK HTTP exception details.
Downloads and upstream verification still use the CLI's own diagnostics. Interrupted
downloads remain staged for an explicit retry; transient errors are never treated
as successful metadata or permission to skip verification.
