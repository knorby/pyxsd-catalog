# AGENTS.md

Instructions and steering for AI coding agents working in this repository.

This is a general-purpose starter template. Customize per project and keep this
file updated as conventions evolve.

---

## Setup

### System requirements

Before installing pre-commit hooks, ensure the following are available on the
system:

1. **pre-commit** — install via `pipx install pre-commit` or
   `brew install pre-commit`.
2. **gitleaks** — install via `brew install gitleaks` or see
   <https://github.com/gitleaks/gitleaks>. The hook uses the
   system-installed binary (`gitleaks-system` hook ID) for lightweight
   regex-based secret scanning.
3. **Go toolchain** — required for the TruffleHog hook, which pre-commit builds
   from source in an isolated GOPATH on first run (slow; cached afterward).
   Install via `brew install go` or see <https://go.dev/dl/>.
4. **Python 3** — required for `psf/black` and `pre-commit/pygrep-hooks`.
   Removable if the Python block is deleted from `.pre-commit-config.yaml`
   (see [Adding and removing hooks](#adding-and-removing-hooks)).
5. **shellcheck** is **not** a system dependency — `shellcheck-py` ships its
   own bundled binary.

### Install hooks

```bash
pre-commit install          # wire hooks into .git/hooks/
pre-commit run --all-files  # validate against the entire repo
```

### Adding and removing hooks

- **Prefer existing hooks.** Always check the pre-commit hooks index
  (<https://pre-commit.com/hooks.html>) and the featured repositories
  (<https://pre-commit.com/hooks.html#featured-hooks>) before writing a custom
  hook. Existing, maintained hooks are preferred over custom ones.
- **If no existing hook can satisfy a requirement**, flag this in your output
  and request input before adding a custom hook.
- **Python hooks** (`psf/black`, `pre-commit/pygrep-hooks`,
  `requirements-txt-fixer`): remove the marked block in
  `.pre-commit-config.yaml` if the repository will never use Python.
- **TruffleHog**: replaceable with another secret scanner if preferred. Both
  gitleaks and TruffleHog run in pre-commit. If CI-based secret scanning is
  also desired (e.g. to catch secrets when hooks are skipped), add a workflow
  in `.github/workflows/` and document it here.
- **Hook revisions** are pinned. Bump deliberately and review changelogs.
- Reference: <https://pre-commit.com/hooks.html>

---

## Testing and CI

- Add tests for the project in a `tests/` directory (or the
  language-appropriate equivalent). Pick a test framework that fits the project.
- **GitHub Actions** is the recommended way to run tests in CI. Create workflow
  files in `.github/workflows/`. A typical pattern:

  ```yaml
  # .github/workflows/tests.yml
  name: Tests
  on:
    push:
      branches: [main]
    pull_request:
      branches: [main]
  jobs:
    test:
      runs-on: ubuntu-latest
      steps:
        - uses: actions/checkout@v4
        # - setup language runtime
        # - install dependencies
        # - run test command
  ```

- pre-commit hooks run locally only (via `pre-commit install`). They are **not**
  run in GitHub Actions in this template. If CI enforcement of pre-commit is
  desired, add a workflow that runs `pre-commit run --all-files` and document it
  here.
- Optional security scanning additions (free for public repos): CodeQL
  (<https://github.com/github/codeql-action>), gitleaks-action
  (<https://github.com/gitleaks/gitleaks-action>), Semgrep
  (<https://github.com/returntocorp/semgrep-action>). Add workflows in
  `.github/workflows/` if desired and document them here.
- Add a "Testing" section to `README.md` once a test runner is configured.

---

## Guardrails and steering rules

These rules are mandatory. Follow them strictly.

### Git operations

- Do **not** perform git write operations — `commit`, `push`, `amend`, `tag`,
  create PRs — unless explicitly asked by the user.

### File removal

- `rm` is intentionally blocked in this environment. Do **not** attempt to
  bypass this restriction (no `find -delete`, `python -c "os.remove(...)"`,
  shell tricks, or alternative deletion methods).
- Use `git rm` for tracked files that need removal.
- If untracked files need removal, or if your action is required to remove
  something, **stop** and flag what needs to be removed and why in your output.

### Licensing

- Do **not** add a `LICENSE` file, license headers, or any licensing declarations
  without explicit user instruction.
- This applies broadly: build configs, package manifests (e.g. `license` fields
  in `pyproject.toml`, `package.json`, etc.), boilerplate, comments, and
  anywhere else a license might appear. Committing an unintentional license is
  not acceptable. If a license field is required by a tool's schema, leave it
  blank or omit it and flag it in your output for the user to decide.

### Documentation

- Keep `AGENTS.md` and `README.md` up to date as part of any change that
  affects setup, conventions, or project structure.
- Use the `docs/` directory for higher-level design notes, architecture, and
  decision records (ADRs). See `docs/README.md` for the ADR template.
- Treat `docs/` as living documentation. Create an ADR in `docs/decisions/` for
  significant design decisions.

### Before declaring done

- Run configured lint, typecheck, and test commands if present for the project.
- Verify that `AGENTS.md` and `README.md` still reflect the current state of the
  repository.
