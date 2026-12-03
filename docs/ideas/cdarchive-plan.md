# CDArchive — Optical Media Preservation Utility

Status: ready
Last reviewed: 2026-12-02

## Implementation progress

The user authorized staged implementation, then requested the next stage and a
handoff, then explicitly assigned stage 3. **Stages 1–3 are implemented**
(original milestones 1–4, with tests and docs). The overall plan remains `ready`
because raw acquisition and the manual integration matrix are still outstanding.

Current source and documentation:

* [Command implementation](../../scripts/media/cdarchive), exposed through the
  [bin symlink](../../bin/cdarchive) and the unchanged installer.
* [Archive lifecycle/fixity module](../../scripts/media/cdarchive_archive.py).
* [ISO acquisition/resume module](../../scripts/media/cdarchive_iso.py) and
  [ISO tests](../../tests/test_cdarchive_iso.py).
* [Operator/setup guide](../guides/cdarchive.md),
  [preparation tests](../../tests/test_cdarchive.py), and
  [archive tests](../../tests/test_cdarchive_archives.py).
* `doctor`, `drives`, `inspect`, XDG JSON configuration, bounded dependency
  probes, JSON output, validated optical-device selection and advisory destination
  checks remain available. `init`, `finalize`, `verify` (including recursive), and
  `manifest-refresh` remain available. `backup` and `resume` now run GNU ddrescue
  for explicitly selected, validated logical ISO acquisition. Raw imaging is pending.
* Repository conventions: Python standard library, unittest, executable scripts
  in `scripts/media/`, relative command symlinks in `bin/`. No new dependency or
  bootstrap behavior was introduced.

Stage boundaries (implementation recommendation, following the original milestones):

1. **Implemented:** CLI/configuration/dependencies/discovery and basic inspection.
2. **Implemented:** archive lifecycle, schema v1 metadata, safe manifests,
   standalone verification, and additions-only manifest refresh with audit history.
3. **Implemented:** ddrescue ISO acquisition and identity-checked resume;
   synthetic/real-backend tests pass, optical hardware remains untested.
4. **Next:** validated Redumper raw acquisition and artifact/CUE validation.
5. **Pending:** optional DiscImageCreator only if validated, complete operator
   workflow, and manual integration matrix.

Validation for stage 1: 25 hardware-free tests pass, covering discovery parsing,
dependency failures/timeouts, selection ambiguity, device/symlink rejection,
configuration validation/precedence, output path checks, conservative media
classification, and interruption handling. Actual `lsblk` discovery was exercised
on Linux x86_64, Python 3.12.2, util-linux 2.39.3; no optical drive is visible.
Optical hardware, real second-drive resume and NAS behavior remain untested.
The stage 1 full repository unittest suite passed (118 tests). Its installer
dry run includes the new command; existing Neovim and
WirePlumber destination conflicts produce its expected exit 2 and were left
untouched. See below for the stage 2 outcome and handoff.

Open implementation questions for later stages: which raw backend releases and
drive combinations can be validated, and how far the restricted ISO media/drive
support can safely expand after hardware testing. Stage 3 defines ISO eligibility,
resume confirmation and CD limitation acknowledgement as described below.
The basic `inspect` command still leaves media type/layout unknown; acquisition
uses stricter MMC probes. Redumper upstream currently uses a
generic SCSI device on Linux; future imaging must map and validate that device
separately from the optical block device reported here.

### Stage 2 outcome and interfaces

Implementation decisions made by the agent within the authorized stage:

* `init --title ... --output ROOT [--category ...]` creates an exclusive unique
  staging directory at `ROOT/CATEGORY/slug--12-hex-id/`, with `disc/`, `logs/`,
  `scans/`, schema v1 metadata and README. Duplicate titles become separate
  attempts. Finalization seals the same directory without directory renames.
* `finalize ARCHIVE [--status needs_review|incomplete]` requires a nonempty disc
  payload, updates lifecycle metadata and publishes SHA256SUMS last. It cannot
  mark acquisition complete and returns 4 even after successfully saving hashes.
  Interrupted writes retain payloads; an absent manifest means unsealed.
* `verify ARCHIVE [--recursive]` needs no optical tools or local configuration.
  Missing/changed files return 5; unsealed/incomplete/review status or additions
  return 4; malformed schema/manifest returns 2; I/O failures return 1. Recursive
  verification continues after errors and aggregates the highest exit code.
  Acquisition and independent results are reported as recorded claims, not rerun.
* `manifest-refresh ARCHIVE --reason TEXT` accepts additions only after old hashes
  pass. It preserves the exact previous manifest and a UTC audit event containing
  reason, added paths and old/new digests in `.cdarchive-history/UNIQUE-ID/`.
  History is outside the hashed set, travels with the archive, and is not
  authenticated. Failed publication may leave an unapplied event; compare digests.
* Write commands support dry runs. Metadata separates `operator_supplied`, `media`,
  `source_drive`, `backend`, and `verification` objects. Unknown observations stay
  null. Creation time is not dump time. Consult `new_metadata()` and
  `validate_metadata()` before extending the schema.
* Module interfaces: `initialize`, `finalize`, `verify`, `refresh`,
  `locked_archive`, descriptor-based file access, `inventory`, `hash_inventory`,
  and `atomic_write`. At stage 2 there was no backend completion API; stage 3 adds
  the separate ISO `seal_result` path. Public `finalize` retains its conservative
  behavior for manually supplied files.
* Schema `complete` requires recorded acquisition evidence, backend name/version,
  attempts, image format, zero read errors and complete recovery. These are only
  consistency checks; a backend must establish the actual acquisition evidence.
* No-follow POSIX file/directory access rejects symlinks and special files.
  Hard-linked files and problematic checksum names are rejected. Hashing streams
  in 1 MiB chunks, compares identity/timestamps and rescans the file set. Metadata
  and manifest limits are 1 MiB and 16 MiB respectively.
* Nonblocking directory advisory locks serialize cooperating operations without
  lock files. They do not stop external applications writing. Mutation requires
  hard links, atomic file rename and fsync; actual NAS behavior is unvalidated.
  No new package dependencies, installer changes, or machine installation.

Stage 2 results (2026-11-30): **53 CDArchive tests and all 146 repository tests
passed** on Linux x86_64. GNU `sha256sum -c` compatibility and execution through
an installed-style symlink were exercised. `git diff --check` passed. No packages
were installed and no changes were committed.

Validation commands:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_cdarchive*.py' -v
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
git diff --check
```

Tests use synthetic archives and temporary directories, including compatibility
with GNU `sha256sum -c` when present. Coverage includes schema/metadata, duplicate
titles/collisions, malicious manifests, symlinks/hard links/FIFOs, changing files,
read-only copied archives, recursive failures, locks, interrupted finalization,
failed refresh publication, refusal to rebaseline corruption, and audit retention.
No optical hardware, imaging backend, media classification, or NAS was validated.

### Stage 3 implementation outcome (2026-12-02)

Completion audit: stage 3 code and automated validation are complete within the
documented restricted ISO scope. **All 176 repository tests passed**, including
83 CDArchive tests (30 new ISO-stage tests) and the real GNU ddrescue 1.30
synthetic-file acquisition/resume test. `git diff --check`, new-file syntax and
whitespace checks, CLI help, and version checks passed. Real optical media,
second-drive and NAS acceptance remain open; this is not full hardware validation.
No package was installed, no real disc was imaged, and no changes were committed.

* CLI version 0.3.0 adds `backup --format iso --media data-dvd|mode1-cd` and
  `resume ARCHIVE --device ... --confirm-disc-identity`. Both use GNU ddrescue;
  raw selection is explicitly rejected. CD fallback additionally requires
  `--acknowledge-iso-limitations`; uncertain/contradictory media is refused.
* `cdarchive_iso.py` uses Linux SG_IO read-only commands with a native ctypes
  `sg_io_hdr_t` layout, verified against system C headers on this Linux host.
  GET CONFIGURATION, READ CAPACITY(10), READ DISC INFORMATION and BLKSSZGET
  establish profile, finalized single session/track, capacity and 2048-byte sectors.
  CD additionally requires matching TOC/start/lead-out and Mode 1-specific READ CD.
  No filesystem signature substitutes for layout evidence.
* Supported profile whitelist: DVD 0x10/0x11/0x14/0x1b/0x2b; CD 0x08/0x09/0x0a
  under the stricter checks. This intentionally excludes many unusual/open or
  random-writable layouts. Do not widen eligibility without fixtures and hardware
  evidence. Read-only MMC failure has no force bypass.
* The adapter version-gates GNU ddrescue 1.27–1.30 and checks required flags.
  Two passes use fixed `disc/disc.iso` / `logs/disc.map`, no-scrape then recovery,
  2048-byte sectors, bounded retries 0–10, capacity limit and input-size checking.
  Direct I/O is read-tested first; `--no-direct` is an explicit buffered retry.
* Actual read-only device open and advisory drive locking precede imaging.
  Mounts are rechecked before each pass. Archive/source descriptors are pinned
  for the child via `/proc/self/fd`; no shell, source writes, sudo, or auto-unmount.
  Free-space policy reserves a full image plus max(10%,64 MiB), even on resume.
* Strict map parsing requires the complete contiguous, sector-aligned domain.
  Completion requires both passes succeeding, all bytes recovered, exact image
  size, matching recovered image samples, and at least one original source
  fingerprint still matching. Zero exit status alone is insufficient. If all
  original samples are unreadable, retain recovery but do not claim complete.
* Samples at start/sector 16/midpoint/end plus available label/layout are identity
  evidence, not unique revision proof. Resume always requires physical disc/revision
  confirmation; an observed mismatch cannot be overridden. A changed/unidentifiable
  last drive additionally requires `--confirm-drive-change` (serial when available).
* Resume validates original fixed pair, map/image consistency, recovered samples,
  and saved fixity if sealed. Unexpected additions or corruption block reopening.
  Previous metadata/map/manifest are saved in `.cdarchive-history/resume-ID/`
  before unsealing. Hard-killed unsealed runs have no whole-image fixity baseline;
  map/image/sample checks and explicit operator review are still required.
* Metadata retains `iso_acquisition` (paths, original identity, last drive, recovery
  summary), backend/version, UTC dump time, executed argv and attempt records.
  Logs include combined stdout/stderr and map snapshots per pass. `read_errors`
  means outstanding failed sectors; cumulative attempts remain in backend logs.
  `seal_result` is an ISO-specific completion path; it must not be reused to
  certify a raw dump without raw artifact/error validation.
* Ctrl-C/SIGTERM while a backend runs requests SIGINT for map save, escalates
  to SIGTERM/SIGKILL if necessary, and seals stopped partial recovery when possible.
  If a child cannot be stopped, do not seal; manual intervention is required.
  Fatal kills/write failures can leave unsealed archives with partial data retained.

Sources checked: [GNU ddrescue 1.30 manual](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html),
Linux `linux/cdrom.h` / `scsi/sg.h`, and the
[Linux CD driver](https://github.com/torvalds/linux/blob/master/drivers/cdrom/cdrom.c).
GNU ddrescue 1.30 was built from upstream source **under /tmp only**, without
installation, to test real acquisition and resume on synthetic regular files.
Other accepted releases need integration testing. Real optical profiles,
damaged media, second-drive recovery and NAS behavior remain untested.

Repeat validation with an installed or temporary backend:

```sh
CDARCHIVE_TEST_DDRESCUE=/path/to/ddrescue PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -s tests -p 'test_cdarchive*.py' -v
```

Without that environment variable the integration test uses PATH's ddrescue, or
skips when unavailable. Synthetic probes never write to real block devices.

### Remaining stages: implementation handoff

**Stage 4 — Redumper raw acquisition (next).**

* Validate a supported upstream release's flags and real output fixtures; record
  versions and drive restrictions. Map the optical block device to its Linux
  generic SCSI device and validate the relationship and access permissions.
* Preserve all backend outputs unchanged. Validate nonempty artifacts, multiple
  tracks, CUE references and error reports. Unsafe CUE paths must fail without
  reading outside the archive. Unrecognized output/unexplained errors remain
  `needs_review`, including after process exit 0.
* Reuse lifecycle/locks/logging from stage 3; provide raw selection without ISO
  fallback. Raw resume stays disabled unless documented and tested; otherwise
  start a separate attempt and retain all prior results.
* Acceptance/tests: single/mixed-mode fixtures, missing tracks, malicious CUEs,
  failed/incomplete output, and preserved supporting files. Manual healthy CD,
  mixed-mode CD, marginal disc and supported-drive checks still required.

**Stage 5 — optional adapter and operator integration.**

* Add DiscImageCreator only after validating executable spelling, syntax, outputs
  and drive requirements; otherwise explicitly leave it future work.
* Complete the operator guide: physical inspection, metadata/scans, backend
  selection, partial recovery, independent second-dump/reference comparisons,
  derived working copies, NAS-copy verification and periodic checks. Do not
  execute old software or upload archives automatically.
* Run the repository suite and section 11's manual matrix. Record exact tested
  platforms/backend versions and mark unavailable hardware cases untested.
  Validate actual NAS locking/durability and verification after copying; mocks
  do not establish hardware or network-filesystem compatibility.

Stage 3 code is implemented; before relying on it operationally, run healthy DVD,
single-track Mode 1 CD, damaged-disc, interrupted recovery and second-drive tests
and verify the copied archive on the actual NAS. Keep these hardware acceptance
items open even when synthetic tests pass. Then implement Redumper as the first
raw backend. Stages 4–5 describe remaining work, not completed features.
Continue within the user's authorization when assigned the next stage.

## 1. Mission

Implement a Linux-first CLI utility named `cdarchive` for long-term preservation of OEM restore discs, driver CDs, magazine demo discs, shareware, PC games and data DVDs. Preserve original disc characteristics where supported, record provenance, verify integrity, and make archives usable independently of this utility.

The remaining sections describe the full target design; only the stage recorded
above is implemented. Proposed commands below are not all available yet.

## 2. Repository integration

Before writing code, inspect AGENTS.md, README, existing script directories, Python tooling, tests and bootstrap conventions. Follow existing patterns. Do not restructure unrelated dotfiles or add mandatory global dependencies. Expose `cdarchive` through the repository's existing PATH installation mechanism. Prefer Python 3.10+ standard library (argparse, pathlib, subprocess, hashlib, json, logging, shutil, datetime). Use pytest if already supported. Do not require root for the application itself.

Use XDG_CONFIG_HOME (default ~/.config) for optional configuration and XDG_STATE_HOME (default ~/.local/state) for optional application state. Store preservation logs with each archive, not only in application state. Never commit images, personal metadata, credentials or machine-specific paths to Git.

## 3. Preservation formats and backends

| Media | Preferred master | Backend |
|---|---|---|
| Ordinary CD-ROM | Raw BIN/CUE with supporting files | Redumper or DiscImageCreator |
| Mixed-mode/audio CD | BIN/CUE, track layout and supported subchannel information | Redumper or DiscImageCreator |
| Protected/unusual CD | Raw dump plus all backend-produced supporting files | Compatible preservation backend and drive |
| Ordinary data DVD | ISO plus recovery map | GNU ddrescue |
| Confirmed simple single-track Mode 1 CD, fallback | ISO plus recovery map | GNU ddrescue |

ISO is a logical data image, not a full raw CD preservation master. Never silently substitute ISO for raw CD imaging. Raw dumps are not guaranteed to capture every physical property or copy-protection mechanism. Preserve original backend output, including logs, CUE, track files, subchannel data and error reports when produced. Do not promise support for every drive, multisession layout or protected disc. Do not convert the master in place.

Implement Redumper first for raw CD imaging, with DiscImageCreator as an optional subsequent backend. Validate actual command syntax against upstream documentation and installed versions; do not invent flags or assume backend output names. Record supported versions and drive limitations. If raw dumping cannot be validated, fail explicitly and retain diagnostic information. Do not claim a raw dump is complete merely because the process exited successfully.

References for implementation (verify against current releases):
- https://github.com/superg/redumper
- https://github.com/saramibreak/DiscImageCreator
- https://wiki.redump.info/Disc_Dumping_Guide_(MPF)
- https://wiki.redump.info/Optical_Disc_Drives%3A_CD_Compatibility_Technical_Details
- https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html

## 4. CLI contract

Proposed interface (adjust to repository conventions, document changes):

```sh
cdarchive doctor
cdarchive doctor --backend redumper
cdarchive drives
cdarchive inspect --device /dev/sr0
cdarchive backup --device /dev/sr0 --title 'PC Gamer July 2001' --category magazine-demo --output /path/to/archive
cdarchive backup --device /dev/sr0 --title 'Dell ResourceCD' --format iso --backend ddrescue --output /path/to/archive
cdarchive resume /path/to/incomplete/archive
cdarchive verify /path/to/archive
cdarchive verify /path/to/archive-root --recursive
```

Support `--help`, `--version`, `--dry-run`, `--verbose`, optional `--non-interactive`, and metadata flags for publisher, date, part number, revision, disc number, condition and notes. Require explicit device selection when multiple drives exist. Never select a disk based only on its name. In noninteractive mode fail on ambiguity or missing required values. Use explicit `--format iso` for lossy CD fallback and require acknowledgement of its limitations. Do not provide automatic fallback from raw to ISO.

Suggested exit codes: 0 success, 1 operational failure, 2 invalid arguments/configuration, 3 missing dependency, 4 incomplete/unverified dump, 5 checksum mismatch. Document and test these.

## 5. Dependency and environment checks

Implement a reusable dependency registry with executable name, purpose, required modes, version probe and installation guidance. Use shutil.which and bounded subprocess version probes. Distinguish missing, installed, unsupported version, and present but unusable.

- `lsblk`: optical device discovery (util-linux).
- `udevadm`: optional device identity details (udev).
- `blkid`: optional filesystem label/type probe (util-linux).
- `ddrescue`: GNU ddrescue ISO backend (Ubuntu package `gddrescue`, not `dd_rescue`).
- `redumper`: raw CD backend; upstream release or documented build.
- `DiscImageCreator`: optional alternative backend; confirm executable spelling for supported release.
- `eject`: optional disc ejection, never required for imaging.
- Python hashlib: SHA-256 generation and verification; external sha256sum not required.

Ubuntu example: `sudo apt install gddrescue util-linux` (install optional packages only as needed). Do not install dependencies automatically, download binaries silently, or execute sudo internally. Print actionable guidance for missing tools. A missing optional backend must not block an unrelated command. `verify` should work without an optical drive or imaging tools. Doctor should report device permissions, output directory writability and selected backend availability. Check actual device access at runtime; explain group/udev permissions without suggesting world-writable devices.

## 6. Device discovery and safety

Use structured `lsblk` output to identify optical devices (TYPE rom), model, size, mountpoints and read-only state where available. Resolve symlinks and validate the selected device is an optical block device. Reject regular disks, partitions and output paths that are devices. Some backend access methods may require additional drive identifiers; map them explicitly and validate them.

Inspect media using read-only probes and backend capabilities. Record detected media type, label, track/session information where available and drive model/firmware. Do not infer a single-track disc solely from an ISO9660 filesystem signature. If classification is uncertain, require a raw workflow or explicit operator review.

Check mounted filesystems; instruct the operator to unmount before raw imaging if necessary. Never force unmount. Check free space conservatively, allowing for temporary and supporting files. Avoid overwriting existing archives, concurrent use of the same drive, path traversal in titles and unsafe symlink handling. Use argument arrays, never shell=True. Handle Ctrl-C and subprocess cleanup; preserve partial results. Never issue disc-writing commands.

## 7. Archive structure

```text
optical-archive/
  magazine-demo/
    pc-gamer-2001-07-disc-01/
      disc/                 # Original backend image and track files
      logs/                 # Backend output, command records, recovery maps
      scans/                # Optional disc, sleeve and packaging photos
      metadata.json         # Machine-readable provenance
      README.txt            # Human-readable summary and limitations
      SHA256SUMS            # Relative paths, excludes itself
```

Use stable, sanitized identifiers. Never rename individual BIN files without updating and validating CUE references; preferably preserve backend names. Use a unique staging directory and explicit status: in_progress, incomplete, needs_review, complete. Finalize only after validation and checksum generation. Keep staging on the same filesystem when possible; do not assume every network filesystem has identical atomicity or locking guarantees.

Metadata schema version 1: archive ID, title, category, publisher, publication date (allow unknown/partial dates), part number, revision, disc number, physical condition, notes, media type, volume label, detected track/session layout, source drive model/firmware, dump timestamp UTC, backend/version, executed arguments, image format, dump attempts, read errors, recovery status, verification results, known limitations and operator-supplied information. Distinguish observed facts from guesses. Never invent missing metadata. Do not collect unrelated host information or secrets.

## 8. Imaging implementation

### Raw CD backend

Create an adapter interface for dependency checks, inspection, command construction, execution, result discovery and validation. Use the backend's documented raw dumping mode and supported drive options. Capture stdout/stderr and preserve generated logs. Validate nonempty expected artifacts, CUE references and reported errors; support multiple track files. Treat unsupported media, unexplained errors or unrecognized output as needs_review. Where possible compare a second independent dump or documented track hashes against known Redump entries. A database mismatch is not necessarily corruption (different revisions exist). Do not require Internet access.

### GNU ddrescue ISO backend

For confirmed ordinary 2048-byte logical-sector data media, use a two-pass workflow, with the same image and mapfile for both passes:

```sh
ddrescue -n -b2048 /dev/sr0 disc/disc.iso logs/disc.map
ddrescue -d -r3 -b2048 /dev/sr0 disc/disc.iso logs/disc.map
```

These are illustrative commands, not commands to execute blindly. Validate sector size, source and destination, installed version and direct-I/O support. If direct I/O is unsupported, allow a documented retry without `-d`. Make retry count configurable and bounded. Do not truncate or overwrite a partial image during resume. Use GNU ddrescue mapfile status (or documented ddrescuelog functionality) to determine whether all expected data was recovered. A zero exit code alone is insufficient. Any unrecovered regions must be disclosed and prevent a complete status. Preserve the mapfile even for successful dumps. Do not use this method for mixed-mode/audio discs or as a claim of complete raw preservation.

### Resume

For ddrescue, resume only against the original image/mapfile pair and after checking the source disc identity as far as possible (layout, label, capacity, sampled readable data if feasible). Require operator confirmation if identity cannot be established. Never combine sectors from different revisions. Permit a different optical drive for the same disc with explicit confirmation. For raw backends, only resume when documented and tested; otherwise start a separate attempt without destroying previous artifacts.

## 9. Integrity and verification

Generate SHA-256 for all finalized archive payload files, metadata, README, logs and scans present at finalization, excluding SHA256SUMS itself and transient files. Use streaming hashing. Use relative paths compatible with `sha256sum -c SHA256SUMS`; handle or reject problematic filenames safely. Verify missing, changed and unexpected files; distinguish unexpected additions from corrupted files. Reject manifest paths escaping the archive. Do not rewrite manifests during verification. Document an explicit manifest-refresh procedure for intentional additions, preserving prior manifests or audit history outside the hashed set.

Separate three concepts in output: successful acquisition (backend/media validation), fixity (files match saved hashes), and independent verification (second dump or trusted reference match). Hashes alone do not prove a disc was correctly read. Verify again after copying to NAS. Incomplete archives may have their own checksums but must remain clearly marked incomplete.

## 10. Operator preservation procedure

1. Identify the disc. Record title, OEM part number, revision, magazine issue/date and disc number. Photograph label, sleeve and packaging; note scratches or damage.
2. Inspect physical condition. Handle by edges, clean gently from center outward if necessary. Do not spin cracked, delaminating or mechanically unsafe discs.
3. Run `cdarchive doctor`, then `cdarchive drives` and `cdarchive inspect`. Select the correct drive and media format.
4. Dump healthy CDs with the raw backend and ordinary data DVDs with ISO/ddrescue. Use explicit ISO fallback only for suitable data CDs. Retain all backend files and logs.
5. Review read errors, track layout and status. Retry marginal discs with a different compatible drive when safe. For rare discs, independently dump again and compare meaningful track hashes or logical data, accounting for documented drive offsets and backend normalization. Never erase the only partial recovery.
6. Add scans and finalize the archive manifest. Verify locally. Test a derived working copy or read-only mount in an isolated environment when practical; do not run old installers automatically.
7. Copy the entire archive directory to NAS, then verify the destination. Keep at least one independent backup, ideally following 3-2-1 (three copies, two media types, one offsite). NAS parity is not a backup. Keep the original disc in a suitable case, cool, dry and out of direct sunlight.
8. Periodically run recursive verification (e.g. quarterly or annually). Investigate failures using known-good copies; never regenerate checksums merely to hide corruption. Preserve masters unchanged; make derived ISO files, virtual-drive mounts or burned working copies separately.

Optional public preservation: check Redump for identification and Internet Archive for existing collections. Only distribute images when authorized; OEM and magazine discs may contain copyrighted software or license keys. Keep sensitive scans and metadata private.

## 11. Testing and acceptance criteria

Unit-test dependency discovery, CLI parsing, device validation, safe paths, metadata serialization, manifest generation/verification, command construction, backend failure handling, interrupted runs, insufficient space, missing permissions, duplicate titles and incomplete mapfiles. Mock subprocesses; do not require hardware in CI. Use temporary directories and synthetic backend fixtures. Include malicious CUE/manifest path and symlink cases. Ensure no test writes to real block devices.

Manual integration matrix: healthy single-track CD, mixed-mode CD, ordinary DVD, scratched readable data CD, interrupted ddrescue run, second-drive resume, missing backend, mounted disc, and NAS copy/verification. Mark untested hardware cases explicitly. Do not claim hardware compatibility from mocked tests.

Acceptance: user can discover drives, diagnose dependencies, create a non-overwriting archive, see backend errors, resume supported recoveries, verify hashes independently, and distinguish incomplete from complete images. Raw mode must preserve track information; ISO fallback must be explicit. Documentation must allow a new Linux host to reproduce the workflow without relying on undocumented local settings.

## 12. Implementation milestones

1. Inspect repository and report intended file locations and conventions.
2. Implement CLI, configuration, dependency registry, doctor and drive discovery.
3. Implement archive lifecycle, metadata, manifests and verify command.
4. Implement ddrescue ISO backend, recovery status and resume.
5. Implement Redumper raw backend using verified upstream syntax and fixtures; document drive compatibility.
6. Add optional DiscImageCreator adapter if validated; otherwise document it as future work.
7. Add tests, operator guide, installation instructions and example commands. Run existing repository lint/test checks.
8. Report changed files, test results, hardware validation still needed, assumptions and known limitations. Do not claim completion of untested functionality.

## 13. Scope boundaries

No GUI, database server, automatic package installation, automatic disc execution, mandatory cloud service, automatic upload, destructive disc operations or copy-protection bypass implementation. NAS is a configurable destination, not a hardcoded dependency. Start with Ubuntu-compatible Linux; document other distributions as tested. Prefer maintainable small modules over a large framework. Ask before changing existing bootstrap behavior or introducing dependencies that affect unrelated dotfiles.
