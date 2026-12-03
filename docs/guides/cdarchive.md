# CDArchive: optical media archives

Stages 1–3 provide read-only `doctor`, `drives`, and `inspect`, archive lifecycle
and verification, and GNU ddrescue ISO `backup`/`resume`. Requires Python 3.10+
(standard library only). Linux discovery requires util-linux `lsblk` with JSON
and `MOUNTPOINTS` support; `blkid` is optional for inspection. No root application,
Python package installation, automatic dependency installation, or network access
is required. Archive operations require POSIX directory access, no-follow file
opens, and advisory locks; writes also require hard links and atomic file rename.
Linux has been tested. Other operating systems cannot discover drives yet;
macOS archive operations have not been exercised.

**Raw CD imaging is not implemented yet.** ISO acquisition and resume are
implemented for the restricted media layouts below. Real optical drives/media
have not been tested. See the [staged plan](../ideas/cdarchive-plan.md).

## Installation and commands

From the checkout, use `./bin/cdarchive` directly, or use the existing
`./install.sh --dry-run` / `./install.sh` workflow to link repository commands into
`$HOME/.local/bin`. The installer also installs other configured repository
components. To install only this command, from the checkout:

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/bin/cdarchive" "$HOME/.local/bin/cdarchive"
export PATH="$HOME/.local/bin:$PATH"
```

An existing link/file is not overwritten by this command.

```sh
cdarchive --help
cdarchive --version
cdarchive doctor
cdarchive doctor --backend redumper --output /path/to/archive-root
cdarchive doctor --backend ddrescue
cdarchive drives
cdarchive drives --json
cdarchive inspect --device /dev/sr0
cdarchive inspect --device /dev/sr0 --json --dry-run
```

Substitute a device reported by `drives`; the name alone is not evidence that it
is optical. Inspection accepts one automatically only when exactly one optical
drive is visible. With multiple drives, `--device` or a configured device is
required. `doctor` reports all visible optical drives unless given `--device`.

`doctor`, `drives`, and `inspect` are read-only, including without `--dry-run`.
They never image, mount, unmount, eject, or write to media. `inspect` may read
filesystem signatures from the selected device via `blkid --probe`; it bypasses
the blkid cache. `--dry-run` still performs these read-only probes. Probes can
spin up a drive. `--verbose` logs probe arguments to stderr; `--non-interactive`
explicitly selects the existing no-prompt behavior. Common flags are accepted
before or after the subcommand. `--json` emits the report as JSON on stdout;
fatal errors go to stderr.

## Diagnostics and interpretation

`doctor` reports executable presence, version probe results, architecture, device
access permissions, mountpoints, and optionally destination permissions/free
space. Dependency statuses are `missing`, `installed`, `unsupported` (unrecognized
implementation or absent required lsblk capabilities), and `unusable` (execution
failure, empty response, or timeout). It only requires lsblk and an explicitly
selected backend; missing optional tools do not fail diagnostics.

For Ubuntu, util-linux provides lsblk/blkid; GNU ddrescue is packaged as
`gddrescue`, distinct from `dd_rescue`. Install these yourself when needed.
Redumper should come from an [upstream release or build](https://github.com/superg/redumper).
DiscImageCreator is deferred pending a validated adapter and executable contract.

No optical drives produces an empty discovery list. Doctor can succeed without
a drive but explicitly warns that hardware readiness was not checked. An explicit
invalid device fails. Device permission checks use access permissions only; they
cannot guarantee successful acquisition or backend-specific SCSI access. Check
optical-device group membership and local udev rules when access is denied; do
not make devices world-writable. Mounted media is reported for manual unmounting
before a future raw dump.

Destination checks reject files, devices, parent traversal, and symlinks anywhere
in the path. For a nonexistent directory they check its nearest existing parent.
They create no directories or test files. Permission/free-space results are
advisory: read-only mounts, ACLs, quotas, concurrent changes, and network storage
can still prevent a future write. `doctor` does not estimate imaging requirements;
`backup` and `resume` perform their own conservative capacity-based space check.

Inspection reports drive model/firmware, byte capacity and mountpoints from
lsblk, plus a filesystem label/type when blkid can obtain them. Missing probes,
empty drives, unreadable signatures, or timeouts leave unavailable fields null
with warnings. Media type, track layout, and session count remain unknown.
An ISO9660 signature does **not** establish a simple single-track Mode 1 CD, a
DVD, or suitability for ISO imaging. No raw-to-ISO fallback exists.

## Optional machine-local configuration

Create `$XDG_CONFIG_HOME/cdarchive/config.json` (default
`~/.config/cdarchive/config.json`) yourself, or pass `--config PATH`:

```json
{
  "backend": "redumper",
  "probe_timeout": 10
}
```

Optional `device` and `output` string keys provide local defaults for commands
that accept those options. CLI values override configuration. Backend must be
`redumper` or `ddrescue`; probe timeout must be an integer from 1 to 60 seconds
per subprocess. Unknown keys and malformed configuration fail with exit 2.
Configuration and XDG state are never created automatically. Machine paths belong
in local configuration, not Git. `init` and `backup` honor the configured output
root; backup defaults to ddrescue even when doctor has a different configured backend.
`verify`, `finalize`, `manifest-refresh`, and `resume` use their explicit archive argument
and ignore local configuration (including `--config`), so a broken machine
configuration cannot block archive verification.

## Logical ISO acquisition and recovery

Requires Linux, readable optical block-device access (including read-only MMC
commands via SG_IO), `/proc/self/fd`, and GNU ddrescue **1.27–1.30**, including
patch releases. The version/capability gate is checked before imaging; 1.30 was
tested against synthetic regular files. Other accepted releases still need
integration testing. Ubuntu's package is `gddrescue`; do not substitute `dd_rescue`.
No dependencies are installed automatically and sudo is never invoked.

For an operator-reviewed ordinary data DVD:

```sh
cdarchive backup --device /dev/sr0 --title 'Example Resource DVD' \
  --category driver-disc --format iso --backend ddrescue --media data-dvd \
  --output /path/to/archive-root --dry-run
# Remove --dry-run after reviewing the detected identity, commands and destination.
```

For an explicitly chosen simple Mode 1 data-CD fallback:

```sh
cdarchive backup --device /dev/sr0 --title 'Example Data CD' \
  --format iso --backend ddrescue --media mode1-cd \
  --acknowledge-iso-limitations --output /path/to/archive-root
```

ISO preserves logical data, **not raw CD sectors, subchannels, audio, all original
disc characteristics or copy-protection information**. `--format iso` and
`--media` are required; CD fallback additionally requires acknowledgement. Neither
operator declaration nor acknowledgement overrides contradictory device evidence.
`--format raw` is rejected until a raw adapter is implemented. Metadata flags
such as publisher/date/part number/revision/disc number/condition/notes match `init`.

Eligibility is checked using read-only MMC GET CONFIGURATION, READ CAPACITY(10)
and READ DISC INFORMATION, plus the kernel logical sector size. Only finalized,
single-session, single-track media with **2048-byte logical sectors** is accepted.
DVD profiles are limited to DVD-ROM (0x10), DVD-R sequential (0x11), DVD-RW
sequential (0x14), DVD+R (0x1b), and DVD+R DL (0x2b). DVD-RAM, random-writable
media, Blu-ray, unsupported profiles, open sessions, and uncertain layouts fail.
CD-ROM/R/RW profiles additionally need a single data track starting at LBA 0,
matching lead-out/capacity, and a successful Mode 1-specific READ CD. No filesystem
signature is used to establish these properties. Unsupported firmware responses
fail safely; there is no force-eligibility flag. Protected/unusual discs need the
future raw workflow. The ordinary `inspect` command remains the lighter stage-one
probe; acquisition performs these stricter checks itself.

`backup` creates a unique archive and retains `disc/disc.iso`, `logs/disc.map`,
combined stdout/stderr per pass, per-pass map snapshots, and provenance in
`metadata.json`. It performs a no-scrape first pass, then a recovery pass with
`--retry-passes=3` by default (`--retries` accepts 0–10). Both use the same image
and map, a 2048-byte sector size, a capacity limit and input-size checking.
No truncation/force option is used. Source and archive directory descriptors
are pinned for child processes; argument arrays are used without a shell.

The second pass uses direct I/O by default. A read-only aligned test checks direct
access before acquisition. If the host/drive cannot satisfy it, or reading the
test area fails, retry explicitly with `--no-direct`; this uses buffered reads
for the second pass and is recorded in command provenance. There is no silent
fallback. A later backend direct-I/O failure leaves partial results; resume with
`--no-direct` after review.

Mounted sources (including discovered child mounts) are refused. Unmount manually;
the command never forces unmounts. Advisory locking of the optical node prevents
cooperating cdarchive acquisitions from sharing the drive across different archive
destinations. Permissions are checked by actual read-only opens, not elevated
privileges. Keep automounting/external writers and physical media changes stopped.
Source capacity, mounts, layout and available sector fingerprints are rechecked
between passes, and layout/fingerprints again after acquisition.

Free space must cover **the full image capacity plus the larger of 10% or 64 MiB**,
even when resuming a partly allocated image. This intentionally conservative
requirement covers additional logs/map/history but cannot predict quotas or
concurrent consumption. Failure to save diagnostics/checksums can leave an
unsealed archive; partial files are retained.

Completion requires both passes to succeed, an exact-size image, a valid map
covering every expected byte with recovered (`+`) blocks, matching recovered
image samples, and passing source identity rechecks with at least one readable
matching original fingerprint. If all original fingerprints are unreadable,
recovery is retained but cannot be marked complete automatically.
Gaps, overlaps, unaligned blocks, wrong capacity and malformed
maps are refused. Zero process exit codes alone do not certify recovery.
Incomplete/error runs return 4 and remain incomplete even if their checksums
match. `read_errors` records outstanding failed sectors, not cumulative failed
read attempts; backend logs retain the latter. Completion means successful
logical acquisition with saved hashes, **not independent verification**.

## Resume the original ISO/map pair

```sh
cdarchive verify /path/to/incomplete/archive --json
cdarchive resume /path/to/incomplete/archive --device /dev/sr0 \
  --confirm-disc-identity --dry-run
cdarchive resume /path/to/incomplete/archive --device /dev/sr0 \
  --confirm-disc-identity
# For a changed drive, add --confirm-drive-change.
# For explicit buffered recovery, add --no-direct.
```

Resume always requires an explicit device and `--confirm-disc-identity`: check the
physical disc, part number and revision against the archive first. Automated
checks compare media layout/capacity, an available label, and SHA-256 samples at
the start, sector 16, midpoint and final sector. Sample reads can be unavailable
on damaged discs, and identical samples do not prove two revisions identical;
operator confirmation remains necessary even when all samples match. Any observed
layout/label/sample mismatch is a hard refusal that confirmation flags cannot
override. Different or unidentifiable drives require `--confirm-drive-change`
as well; model/firmware/device path and available serial identify the last drive.

Only cdarchive-created incomplete ddrescue ISO archives can resume. Complete
archives are immutable through this command. Paths must be the original fixed
`disc/disc.iso` and `logs/disc.map`; no alternate image/map selection is provided.
Missing pairs, inconsistent image length/recovered ranges, symlinks, malformed
provenance, or mismatching recovered image samples fail before writing.
If sealed, all saved hashes must pass and unexpected additions must first be
handled with manifest refresh. Corrupted saved files are never rebaselined.

Before unsealing, resume preserves the previous metadata, map and any manifest
under `.cdarchive-history/resume-ID/`, with a UTC event. A new attempt is recorded
in metadata; previous logs and per-pass maps remain. ddrescue updates only the
original pair without truncation. Each stopped attempt is resealed where possible.
For a hard-killed, unsealed run, map/image consistency and recovered sample checks
still apply, but no saved whole-image fixity check is possible; review carefully.

Ctrl-C/SIGTERM during a backend pass requests a graceful stop so ddrescue can save
its map, then escalates to termination/kill if needed. A stopped partial recovery
is retained and normally sealed with incomplete status (exit 130 for interruption).
If the backend cannot be stopped, the archive remains unsealed and the command
reports that manual intervention is needed; do not resume while that process lives.
Do not use `finalize` or manifest refresh to bypass resume's identity checks.

## Archive creation and sealing

The `init`/`finalize` workflow can preserve **existing, separately acquired files**
without certifying their acquisition. These commands do not read a disc for you.
From any directory:

```sh
cdarchive init --title 'Example resource disc' --category driver-disc \
  --publisher 'Example publisher' --date 2001-07 --disc-number 1 \
  --part-number P123 --revision B --condition 'Light scratches' \
  --notes 'Label photographed' --output /path/to/archive-root --json
```

Use the returned `archive` path for subsequent commands. The layout is
`ROOT/CATEGORY/sanitized-title--UNIQUE-ID/`, containing `disc/`, `logs/`, `scans/`,
`metadata.json`, and `README.txt`. The unique directory is staging while metadata
says `in_progress`. Duplicate titles create separate attempts; an exact path
collision fails without replacing anything. Finalization keeps this directory
name, so no archive directory is renamed over an existing destination.

Metadata schema version 1 separates `operator_supplied` details from observations
under `media`, `source_drive`, and `backend`. Unknown values remain null. It also
reserves executed arguments, attempts, read errors, recovery status, UTC dump
time, acquisition evidence, independent verification, and limitations for future
backends. Creation time is not a dump timestamp. Publication dates accept YYYY,
YYYY-MM, YYYY-MM-DD, or `unknown`. Disc numbers must be 1–9999; category names
must be lowercase kebab-case. Review supplied details before sealing.

Copy original image/track files into `disc/`, backend logs and recovery maps into
`logs/`, and optional label/packaging scans into `scans/`. Preserve backend names,
especially CUE references. Manual finalization does not validate CUEs, image formats or
media readability. Retain your original files until you have verified the archive.

```sh
cdarchive finalize /path/to/archive --dry-run
cdarchive finalize /path/to/archive                   # needs_review, exit 4
cdarchive verify /path/to/archive --json              # matches, but still exit 4
# For known partial recoveries, instead finalize with --status incomplete.
```

`finalize` requires a nonempty regular file under `disc/`, valid metadata, and
`README.txt`. It updates lifecycle status and UTC finalization time, then streams
SHA-256 hashes for every file, including metadata, README, logs, scans, and hidden
files. It publishes `SHA256SUMS` last. Empty directories are not hashed. The
manifest itself and the reserved `.cdarchive-history/` audit directory are outside
the hashed set. Filenames must be UTF-8 and cannot contain control characters,
backslashes, colons, or traversal components. Symlinks, multiply linked files,
devices, FIFOs, and other special files are rejected, including in audit history.
Copy files normally rather than creating hard links.

Finalization only accepts `needs_review` (default) or `incomplete`, returns exit 4,
and **never marks acquisition complete**. Any existing verification evidence is
retained; sealing itself records no successful acquisition or independent check.
A saved manifest prevents re-finalization. Keep masters unchanged after sealing.

All mutating commands honor `--dry-run`; validation and hashing still run, but
they write nothing. Init previews use a provisional unique name. Cooperating
cdarchive operations use nonblocking advisory directory locks; a busy archive
fails rather than waits. Keep external writers stopped during finalization,
verification and refresh: these locks do not prevent other applications writing.
File identity/size/timestamp checks catch observed changes but are not a filesystem
snapshot or protection against a hostile concurrent writer.

Ctrl-C or write failures retain payloads. If finalization stops before manifest
publication, verify reports an unsealed archive; review it and retry finalize.
A forced kill can leave `.cdarchive-tmp-*` files. Inspect and move those outside
the archive before retrying; the utility will not silently discard them. A
partially failed init can leave a directory requiring manual review. Filesystem
locking, durability, and hard-link behavior must be tested on the actual NAS;
local synthetic tests do not establish network-filesystem compatibility.

## Verification and intentional additions

```sh
cdarchive verify /path/to/archive
cdarchive verify /path/to/archive-root --recursive --json
# Also works without cdarchive, from inside a sealed archive:
sha256sum -c SHA256SUMS
```

Verification is read-only and requires no optical drive, imaging tool, network,
or machine-local configuration. It reports changed, missing, and unexpected files
separately and never rewrites the manifest. Recursive verification discovers
archives by their metadata/manifest or staging identifier, skips descending into
their payloads, and continues reporting other archives after a failure. It does
not follow collection symlinks. A renamed/copied archive can be verified; verify
the destination after copying to NAS. `sha256sum -c` checks listed files but does
not detect unexpected additions or evaluate acquisition status.

The report separates `fixity`, recorded `acquisition`, and recorded
`independent_verification`. Even a matching file set can remain incomplete.
Acquisition/reference evidence is not rerun or authenticated by `verify`; a
manifest and its metadata can be replaced together. Keep trusted independent
copies. Control files have limits: 1 MiB metadata and 16 MiB manifest.

To add scans or other new files intentionally **without changing any saved file**:

```sh
cdarchive verify /path/to/archive --json
cdarchive manifest-refresh /path/to/archive --reason 'Added label and sleeve scans' --dry-run
cdarchive manifest-refresh /path/to/archive --reason 'Added label and sleeve scans'
cdarchive verify /path/to/archive --json
```

Refresh first verifies every previously recorded hash. Changed or missing files
block refresh; it cannot rebaseline corruption or accept metadata edits. With
additions, it saves the exact old manifest plus `event.json` (reason, UTC time,
added paths, old/new manifest digests) under `.cdarchive-history/UNIQUE-ID/` before
replacing `SHA256SUMS`. This audit history travels with the archive but is outside
the hashed set and is not authenticated. No additions means no changes. A failed
refresh may leave an audit event whose new manifest was never published; compare
its recorded new digest to the current manifest. Retry only after review.

For a corrected master or changed provenance, keep the existing archive and
start a new attempt instead of regenerating its manifest to hide differences.

## Exit status and validation

* `0`: requested operation succeeded; acquisition has complete logical recovery
  when using backup/resume. Review warnings and independent-verification status.
* `1`: operational failure, unsupported environment, or unusable required tool.
* `2`: invalid arguments/configuration, ambiguous selection, or unsafe path/device.
* `3`: missing required dependency.
* `4`: unsealed/incomplete/needs-review archive, unexpected additions, missing
  nonempty disc payload, or recorded independent mismatch. Finalize returns 4
  even when it successfully saves checksums, because acquisition remains unverified.
* `5`: saved files are missing or their hashes differ.
* `130`: interrupted by Ctrl-C (or SIGTERM during a backend pass).

Doctor and recursive verification return the highest applicable error code when
several checks fail. Malformed manifests/schema or unsafe archive entries fail
with 2; filesystem access failures produce 1. Inspection warnings alone do not
certify a disc or fail the command. Verification returns 0 only for a matching,
fully covered file set with a nonempty disc payload and metadata recording a
complete validated acquisition (and no recorded independent mismatch). The
ddrescue adapter can produce acquisition records; independent matching is
reported separately and need not have been performed for exit 0.

Run the hardware-free tests from the checkout:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_cdarchive*.py' -v
```

Stage 1 was exercised on Linux x86_64 with Python 3.12.2 and util-linux 2.39.3,
without a visible optical drive. Optical responses and permissions are tested
with synthetic fixtures. No optical drive, media, or NAS compatibility
has been established by these tests.

Stage 2 tests cover lifecycle, schema/metadata, GNU checksum compatibility,
corruption/deletion/additions, refresh audit and refusal to rebaseline,
read-only copies, traversal/symlinks/hard links/special files, recursive failures,
locks, changed files, and interrupted writes using synthetic archives.

Stage 3 includes real GNU ddrescue 1.30 tests using synthetic regular files for
acquisition and partial resume, plus mocked MMC responses and a native C ABI
check for SG_IO where a compiler is available. To enable the real-backend test,
put ddrescue on PATH or set `CDARCHIVE_TEST_DDRESCUE` to its executable path.
Real optical single-track CD/DVD, damaged media, second-drive recovery and NAS
testing remain outstanding. No test writes to real block devices.

Probe syntax references: [lsblk documentation](https://man7.org/linux/man-pages/man8/lsblk.8.html),
[Redumper version option](https://github.com/superg/redumper/blob/main/options.ixx).
ISO references checked for this implementation:
[GNU ddrescue 1.30 manual](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html)
(invocation, optical media, mapfile structure and direct I/O),
[Linux optical driver](https://github.com/torvalds/linux/blob/master/drivers/cdrom/cdrom.c),
and the native Linux `linux/cdrom.h` / `scsi/sg.h` headers. Recheck syntax and
output fixtures before widening the supported version/media range.
