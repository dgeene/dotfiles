# CDArchive: optical media archives

Stages 1–2 provide read-only `doctor`, `drives`, and `inspect`, plus `init`,
`finalize`, `verify`, and `manifest-refresh` for archives. Requires Python 3.10+
(standard library only). Linux discovery requires util-linux `lsblk` with JSON
and `MOUNTPOINTS` support; `blkid` is optional for inspection. No root application,
Python package installation, automatic dependency installation, or network access
is required. Archive operations require POSIX directory access, no-follow file
opens, and advisory locks; writes also require hard links and atomic file rename.
Linux has been tested. Other operating systems cannot discover drives yet;
macOS archive operations have not been exercised.

**Optical imaging (`backup`) and resume are not implemented yet.** An installed
backend does not mean its imaging behavior or drive support
has been validated. See the [staged plan](../ideas/cdarchive-plan.md).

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
can still prevent a future write. Required imaging space is not yet estimated.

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
in local configuration, not Git. `init` also honors the configured output root.
`verify`, `finalize`, and `manifest-refresh` use their explicit archive argument
and ignore local configuration (including `--config`), so a broken machine
configuration cannot block archive verification.

## Archive creation and sealing

This stage can preserve **existing, separately acquired files** without certifying
their acquisition. It does not read a disc for you. From any directory:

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
especially CUE references. This stage does not validate CUEs, image formats or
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

* `0`: requested diagnostics/discovery completed (review warnings).
* `1`: operational failure, unsupported environment, or unusable required tool.
* `2`: invalid arguments/configuration, ambiguous selection, or unsafe path/device.
* `3`: missing required dependency.
* `4`: unsealed/incomplete/needs-review archive, unexpected additions, missing
  nonempty disc payload, or recorded independent mismatch. Finalize returns 4
  even when it successfully saves checksums, because acquisition remains unverified.
* `5`: saved files are missing or their hashes differ.
* `130`: interrupted by Ctrl-C.

Doctor and recursive verification return the highest applicable error code when
several checks fail. Malformed manifests/schema or unsafe archive entries fail
with 2; filesystem access failures produce 1. Inspection warnings alone do not
certify a disc or fail the command. Verification returns 0 only for a matching,
fully covered file set with a nonempty disc payload and metadata recording a
complete validated acquisition (and no recorded independent mismatch). Stage 2
does not produce such acquisition records itself; independent matching is
reported separately and need not have been performed for exit 0.

Run the hardware-free tests from the checkout:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_cdarchive*.py' -v
```

Stage 1 was exercised on Linux x86_64 with Python 3.12.2 and util-linux 2.39.3,
without a visible optical drive. Optical responses and permissions are tested
with synthetic fixtures. No drive, media, imaging backend, or NAS compatibility
has been established by these tests.

Stage 2 tests cover lifecycle, schema/metadata, GNU checksum compatibility,
corruption/deletion/additions, refresh audit and refusal to rebaseline,
read-only copies, traversal/symlinks/hard links/special files, recursive failures,
locks, changed files, and interrupted writes using synthetic archives.

Probe syntax references: [lsblk documentation](https://man7.org/linux/man-pages/man8/lsblk.8.html),
[Redumper version option](https://github.com/superg/redumper/blob/main/options.ixx).
Imaging command syntax and output validation must be checked again when those
adapters are implemented.
