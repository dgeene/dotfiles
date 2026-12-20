# Dotfiles

Setup: run `./install.sh --dry-run`, then `./install.sh` (add `--with-shell` to append
managed blocks to your existing `~/.zshrc`/`~/.zshenv`; nothing is replaced).
Machine-specific settings go in `~/.config/dotfiles/local.zsh` and `local.zshenv`.
From this checkout, run `/skill:dotfiles-setup` in Pi or `/dotfiles-setup` in Claude Code
for guided setup. The shared skill reports missing dependencies and asks before
installing packages or applying changes. For Bash on Linux, omit `--with-shell`;
that flag is for zsh only.

Media commands include `png-to-jpeg`, `video-to-gif`, and `video-to-mp4` for
converting legacy videos to browser-friendly MP4 files for copyparty. See the
[media guide](scripts/media/README.md) for installation, usage, and GPU options.

`cdarchive` provides Linux optical-media preparation, explicit logical ISO
acquisition/resume with GNU ddrescue, and standalone archive verification.
Raw CD imaging remains planned. See the [CDArchive guide](docs/guides/cdarchive.md).

Model archives preserve immutable repository revisions, verified NAS/backup
copies, and separate GGUF conversions with reproducible recipe records using
[archive-hf-model](scripts/ai/README.md). Optional tar archives include content
verification and restore guidance, with compression available via
`--compression zstd` (default: uncompressed). The guide also explains how to assess
GPU compatibility and inference memory requirements. Existing model directories
are left in place. Use `./bin/model-backfill --help` to add checksummed runtime-guide
companions to sealed archives without changing their contents.

Use `./bin/model-fit --vram 8 --ram 32 --provider ollama` where the archive is
available to shortlist memory-fit candidates (not guaranteed runtime compatibility).

Run `./bin/model-catalog` to update a Markdown catalog of local and NAS model
downloads, or `./bin/model-catalog --local-only` to scan local storage only.
Add `--check-upstream` to report newer Hugging Face commits and changed-file
categories (requires the `huggingface_hub` Python package).
See the [catalog guide](scripts/ai/README.md#markdown-download-catalog) for custom
roots, mirrored indexes, and read-only previews.

See the [fine-tuning guide](docs/guides/fine-tuning-source-models.md) for hardware,
custom training data, a complete QLoRA walkthrough, evaluation, and GGUF quantization.

Future implementation plans live in [docs/ideas](docs/ideas/README.md), with an
index, a handoff template, and proposed features for later AI implementation.

Machine specific configurations

To avoid turning a .zshrc into a giant pile of conditionals...

```text
shell/
├── env.sh
├── aliases.sh
├── functions.sh
└── hosts/
    ├── macos.sh
    ├── linux.sh
    └── server.sh
```

Then
```shell
case "$(uname -s)" in
    Darwin)
        source "$DOTFILES/shell/hosts/macos.sh"
        ;;
    Linux)
        source "$DOTFILES/shell/hosts/linux.sh"
        ;;
esac
```
