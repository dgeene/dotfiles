# CDArchive: optical media preparation

Stage 1 provides read-only `doctor`, `drives`, and `inspect` commands on Linux.
Requires Python 3.10+ (standard library only) and util-linux `lsblk` with JSON and
`MOUNTPOINTS` support. `blkid` is optional for inspection. No root application,
Python package installation, automatic dependency installation, or network access
is required. Other operating systems cannot discover drives yet.

**Backup, resume, archive creation, and checksum verification are not implemented
yet.** An installed backend does not mean its imaging behavior or drive support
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

All commands in this stage are read-only, including without `--dry-run`.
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
No configuration, state, logs, or archives are created in this stage; machine
paths belong in local configuration, not Git.

## Exit status and validation

* `0`: requested diagnostics/discovery completed (review warnings).
* `1`: operational failure, unsupported environment, or unusable required tool.
* `2`: invalid arguments/configuration, ambiguous selection, or unsafe path/device.
* `3`: missing required dependency.
* `130`: interrupted by Ctrl-C.

Codes `4` (incomplete acquisition) and `5` (checksum mismatch) are reserved for
future stages. Doctor reports all available checks and returns the highest
applicable error code when several checks fail. Inspection warnings alone do
not certify a disc or fail the command.

Run the hardware-free tests from the checkout:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_cdarchive.py' -v
```

Stage 1 was exercised on Linux x86_64 with Python 3.12.2 and util-linux 2.39.3,
without a visible optical drive. Optical responses and permissions are tested
with synthetic fixtures. No drive, media, imaging backend, or NAS compatibility
has been established by these tests.

Probe syntax references: [lsblk documentation](https://man7.org/linux/man-pages/man8/lsblk.8.html),
[Redumper version option](https://github.com/superg/redumper/blob/main/options.ixx).
Imaging command syntax and output validation must be checked again when those
adapters are implemented.
