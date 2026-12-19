# Working on pyxsd-catalog

- This repository owns the official manifests, packaged resources, adapters,
  runners, and their tests. The pyxsd core owns schema engines, discovery,
  verification, planning, and execution APIs.
- Catalog adapters and runners use the documented core facades and supported
  public modules for runtime and typing imports. Ask for a narrow core export
  when a public interface is missing; do not import its private implementation.
- Keep the base distribution dependency-free and providers lazy. Probes report
  unavailable capabilities and remediation. Discovery, probes, and execution
  must never install packages, acquire executables, or provision prerequisites.
- Preserve manifest, provider, and resource IDs. Publish a new record revision
  for changed semantics. Preserve pins, provenance, and upstream notices.
  Prefer schema-backed XML for new document representations when the upstream
  format provides a grammar. Validate at the boundary.
- Rendered artifacts must carry no library branding, including generator
  comments and metadata. Keep pinned third-party files byte-for-byte.
- Use the explicit candidate wheel and real-tool gates in
  [CONTRIBUTING.md](CONTRIBUTING.md). Keep synthetic tests and installed-wheel
  proofs useful independently. Require 100% statement and branch coverage on
  changed lines, and keep tests portable to Python 3.11–3.15.
- Keep developer-local data, paths, and environments out of the project and
  release artifacts. Use `git rm` only for intended tracked-file removal.
  Commit, push, or publish only with the applicable authorization.
