# repo-template

A general-purpose starter template for GitHub repositories with sane pre-commit
defaults and AI-agent steering.

## What's included

- **`.pre-commit-config.yaml`** — whitespace/EOL fixers, merge-conflict checks,
  YAML/JSON/TOML validation, shebang checks, AWS credential and private-key
  detection, gitleaks + TruffleHog secret scanning, shellcheck, Python (black +
  pygrep-hooks), and `no-commit-to-branch` to protect `main`/`master`.
- **`AGENTS.md`** — setup instructions and steering rules for AI coding agents.
- **`docs/`** — living documentation directory for architecture and decisions
  (ADRs).
- **`.github/workflows/`** — empty; add GitHub Actions workflows for testing
  and CI per project (see `AGENTS.md`).

## Getting started (for humans)

```bash
# 1. Clone the repo (or use it as a template on GitHub)
git clone <repo-url>
cd <repo-name>

# 2. Install pre-commit
pipx install pre-commit       # or: brew install pre-commit

# 3. Install Go (required once for the TruffleHog hook build)
brew install go                   # macOS; see https://go.dev/dl/ otherwise

# 4. Install gitleaks (secret scanner for pre-commit)
brew install gitleaks             # or see https://github.com/gitleaks/gitleaks

# 5. Install the git hooks
pre-commit install

# 6. Run all hooks against all files to verify
pre-commit run --all-files
```

The first run installs all hook environments and builds TruffleHog from source
(a few minutes). Subsequent runs are cached and fast.

## Customizing

- **Python hooks** (`psf/black`, `pre-commit/pygrep-hooks`,
  `requirements-txt-fixer`): remove the marked block in `.pre-commit-config.yaml`
  if the repository will never use Python.
- **gitleaks**: uses the system-installed binary (`brew install gitleaks`).
  Replaceable with another secret scanner if preferred — see
  the [pre-commit hooks index](https://pre-commit.com/hooks.html).
- **TruffleHog**: managed golang hook (built from source on first run, then
  cached). Requires the Go toolchain. Replaceable with another secret scanner
  if preferred — see the [pre-commit hooks index](https://pre-commit.com/hooks.html).
- **bashate** (bash style lint): not included by default. To add, see the
  commented block in `.pre-commit-config.yaml`.
- **Hook revisions**: pinned to specific versions. Bump deliberately and review
  changelogs.
- **Branch protection**: `no-commit-to-branch` is a local guard only. Also
  enable GitHub branch protection rules on `main` (Settings → Branches).

## Documentation

- [`AGENTS.md`](AGENTS.md) — instructions and steering for AI coding agents.
- [`docs/`](docs/) — design notes, architecture, and decision records.

<!-- TODO: Replace project name and description above with project-specific values. -->
<!-- TODO: Add a "Testing" section once a test runner is configured. -->
