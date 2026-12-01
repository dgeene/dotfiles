# CDArchive — Optical Media Preservation Utility

Status: ready
Last reviewed: 2026-11-30

## Implementation progress

The user authorized beginning implementation in stages. Stage 1 (milestones 1–2,
plus basic read-only inspection) is implemented. The overall plan remains `ready`
because archive lifecycle and imaging milestones are still outstanding; it is
not marked fully implemented.

Current source and documentation:

* [Command implementation](../../scripts/media/cdarchive), exposed through the
  [bin symlink](../../bin/cdarchive) and the unchanged installer.
* [Operator/setup guide](../guides/cdarchive.md) and
  [unit tests](../../tests/test_cdarchive.py).
* `doctor`, `drives`, `inspect`, XDG JSON configuration, bounded dependency
  probes, JSON output, validated optical-device selection and advisory destination
  checks are available. No files/state are created and no imaging commands run.
* Repository conventions: Python standard library, unittest, executable scripts
  in `scripts/media/`, relative command symlinks in `bin/`. No new dependency or
  bootstrap behavior was introduced.

Stage boundaries (implementation recommendation, following the original milestones):

1. **Implemented:** CLI/configuration/dependencies/discovery and basic inspection.
2. **Next:** archive lifecycle, schema v1 metadata, safe manifests and standalone
   `verify`, with corrupt/missing/unexpected-file and malicious-path tests.
3. **Pending:** validated ddrescue ISO acquisition and identity-checked resume.
4. **Pending:** validated Redumper raw acquisition and artifact/CUE validation.
5. **Pending:** optional DiscImageCreator only if validated, complete operator
   workflow, and manual integration matrix.

Validation for stage 1: 25 hardware-free tests pass, covering discovery parsing,
dependency failures/timeouts, selection ambiguity, device/symlink rejection,
configuration validation/precedence, output path checks, conservative media
classification, and interruption handling. Actual `lsblk` discovery was exercised
on Linux x86_64, Python 3.12.2, util-linux 2.39.3; no optical drive is visible.
Hardware, imaging, second-drive resume and NAS behavior remain untested.
The full repository unittest suite passes (118 tests), and `git diff --check`
passes. An installer dry run includes the new command; existing Neovim and
WirePlumber destination conflicts produce its expected exit 2 and were left
untouched. Nothing was installed or committed.

Open implementation questions for later stages: which installed backend releases
and drive combinations can be validated; how to establish ISO eligibility and
resume identity reliably; and the final explicit acknowledgement interface for
lossy CD ISO fallback. Stage 1 leaves media type and track/session layout unknown
and does not make these decisions implicitly. Redumper upstream currently uses a
generic SCSI device on Linux; future imaging must map and validate that device
separately from the optical block device reported here.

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
