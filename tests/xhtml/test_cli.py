"""Confined WeasyPrint CLI transport and the runtime hook it stages.

The CLI is never run unconstrained: the executable and its confinement profile
come from trusted provider configuration, one package is staged in a private
workspace, and the run is accepted only when the staged hook proves that the
patched renderer produced the exact returned PDF. The hook itself gives the
staged primary its logical base, serves same-origin members from the staged
files, strips the renderer's generator marker, and fails the render on any
WeasyPrint ERROR log record.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd.pipeline import AdapterExecutionError
from pyxsd.pipeline.errors import CapabilityUnavailable
from pyxsd.providers.local import LocalProcessError, ProcessResult
from pyxsd_catalog.xhtml.adapters import _cli as cli
from pyxsd_catalog.xhtml.adapters import _cli_hook as hook
from xhtml.fakes import (
    ARTICLE_BASE_URI,
    ARTICLE_MEMBER,
    ARTICLE_SVG,
    ARTICLE_XHTML,
    FAKE_PDF,
    article_package,
    install_fake_cli,
    run,
)

DOCS = "https://doc.courtbouillon.org/weasyprint/stable/first_steps.html"


# ---------------------------------------------------------------------------
# Remediation and display-only guidance
# ---------------------------------------------------------------------------


def test_remediations_name_the_configuration_keys_and_docs():
    remediation = cli.cli_remediation()
    assert "paths['weasyprint-cli']" in remediation.summary
    assert "environment['PYXSD_WEASYPRINT_CLI']" in remediation.summary
    assert "worker PATH is never consulted" in remediation.summary
    assert "paths['weasyprint-sandbox-profile']" in cli.profile_remediation().summary
    assert "sandbox-exec" in cli.confinement_remediation().summary
    for remediation in (
        cli.cli_remediation(),
        cli.profile_remediation(),
        cli.confinement_remediation(),
    ):
        assert remediation.adapter_id == "pyxsd-catalog-weasyprint"
        assert remediation.capabilities == ("render.xhtml.pdf",)
        assert remediation.configuration_keys == ("provider_paths", "environment")
        assert remediation.documentation_links == (DOCS,)


def test_unavailable_wraps_the_remediation():
    remediation = cli.cli_remediation()
    caught = cli._unavailable("no tool", remediation)
    assert caught.code == "capability-unavailable"
    assert str(caught) == "no tool"
    assert caught.adapter_id == "pyxsd-catalog-weasyprint"
    assert caught.capabilities == ("render.xhtml.pdf",)
    assert caught.remediation is remediation


def test_platform_and_environment_helpers(monkeypatch):
    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert cli.platform_name() == "linux"
    assert cli.environment_path({"PATH": "/bin"}) == "/bin"
    assert cli.environment_path({"PATH": 7}) is None
    assert cli.environment_path({}) is None


# ---------------------------------------------------------------------------
# Resolving the executable and the profile from trusted configuration
# ---------------------------------------------------------------------------


def test_configured_value_prefers_paths_then_environment_then_process(monkeypatch):
    monkeypatch.setenv("PYXSD_TEST_VALUE", "process")
    unset = object()
    key = ("weasyprint-cli", "PYXSD_WEASYPRINT_CLI")
    monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", "process")
    assert cli._configured_value({}, {}, *key) == "process"
    assert cli._configured_value({}, {"PYXSD_WEASYPRINT_CLI": "env"}, *key) == "env"
    assert cli._configured_value({"weasyprint-cli": "path"}, {}, *key) == "path"
    # Presence decides: an explicitly configured empty value still wins.
    assert cli._configured_value({"weasyprint-cli": ""}, {}, *key) == ""
    assert cli._configured_value({}, {"PYXSD_WEASYPRINT_CLI": None}, *key) is None
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI")
    sentinel = cli._configured_value({}, {}, "weasyprint-cli", "PYXSD_TEST_UNSET")
    assert sentinel is cli._UNSET
    assert unset is not sentinel


def test_cli_identity_and_profile_digest(tmp_path):
    target = tmp_path / "tool"
    target.write_bytes(b"#!/bin/sh\n")
    identity = cli.cli_identity(str(target))
    assert identity is not None and len(identity) == 4
    assert cli.cli_identity(str(tmp_path / "missing")) is None
    assert cli.profile_digest(None) is None
    profile = tmp_path / "profile.sb"
    profile.write_text("(version 1)", encoding="utf-8")
    assert cli.profile_digest(str(profile)) == sha256(b"(version 1)").hexdigest()
    assert cli.profile_digest(str(tmp_path / "missing")) is None


def test_executable_candidate_requires_an_absolute_executable_file(tmp_path):
    script = tmp_path / "tool"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o700)
    assert cli._executable_candidate(str(script)) == str(script)
    assert cli._executable_candidate("tool") is None
    assert cli._executable_candidate(7) is None
    assert cli._executable_candidate(str(tmp_path)) is None
    script.chmod(0o600)
    assert cli._executable_candidate(str(script)) is None


def test_resolve_cli_never_falls_back_from_a_configured_value(monkeypatch, tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    real = tools / "weasyprint"
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    real.chmod(0o755)
    on_path = {"PATH": str(tools)}
    assert cli.resolve_cli({}, on_path) == str(real)
    assert cli.resolve_cli({}, {"PATH": ""}) is None
    assert cli.resolve_cli({}, {"PATH": 7}) is None
    assert cli.resolve_cli({}, {}) is None
    # A configured but unusable value blocks fallback to the PATH lookup.
    assert cli.resolve_cli({"weasyprint-cli": str(tmp_path / "absent")}, on_path) is None
    assert cli.resolve_cli({"weasyprint-cli": "weasyprint"}, on_path) is None
    assert cli.resolve_cli({}, {**on_path, "PYXSD_WEASYPRINT_CLI": "relative"}) is None
    # The process environment is consulted only when the context has no slice.
    monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", str(real))
    assert cli.resolve_cli({}, {}) == str(real)
    assert cli.resolve_cli({}, on_path) == str(real)
    monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", "relative")
    assert cli.resolve_cli({}, on_path) is None


def test_resolve_profile_file(monkeypatch, tmp_path):
    monkeypatch.delenv("PYXSD_WEASYPRINT_SANDBOX_PROFILE", raising=False)
    assert cli.resolve_profile_file({}, {}) is None
    profile = tmp_path / "profile.sb"
    profile.write_text("(version 1)", encoding="utf-8")
    assert cli.resolve_profile_file({"weasyprint-sandbox-profile": str(profile)}, {}) == str(
        profile
    )
    monkeypatch.setenv("PYXSD_WEASYPRINT_SANDBOX_PROFILE", str(profile))
    assert cli.resolve_profile_file({}, {}) == str(profile)
    # A configured but unusable value never falls back to the process value.
    with pytest.raises(CapabilityUnavailable, match="not a readable file"):
        cli.resolve_profile_file({}, {"PYXSD_WEASYPRINT_SANDBOX_PROFILE": 7})
    with pytest.raises(CapabilityUnavailable, match="not a readable file"):
        cli.resolve_profile_file({"weasyprint-sandbox-profile": str(tmp_path / "x")}, {})
    monkeypatch.setenv("PYXSD_WEASYPRINT_SANDBOX_PROFILE", str(tmp_path / "missing"))
    with pytest.raises(CapabilityUnavailable, match="not a readable file"):
        cli.resolve_profile_file({}, {})


# ---------------------------------------------------------------------------
# Confinement
# ---------------------------------------------------------------------------


@pytest.fixture
def darwin(monkeypatch):
    monkeypatch.setattr(cli, "platform_name", lambda: "darwin")
    monkeypatch.setattr(cli, "_sandbox_exec", lambda: "/usr/bin/sandbox-exec")


def test_confinement_on_darwin(darwin):
    assert cli.check_confinement(None, None) == ("sandbox-exec", "/usr/bin/sandbox-exec")
    # A supplied profile file is accepted on darwin.
    assert cli.check_confinement("/profiles/x.sb", None) == (
        "sandbox-exec",
        "/usr/bin/sandbox-exec",
    )


def test_confinement_needs_sandbox_exec_on_darwin(monkeypatch):
    monkeypatch.setattr(cli, "platform_name", lambda: "darwin")
    monkeypatch.setattr(cli, "_sandbox_exec", lambda: None)
    with pytest.raises(CapabilityUnavailable, match="sandbox-exec is unavailable"):
        cli.check_confinement(None, None)


def test_sandbox_exec_and_bwrap_lookup(monkeypatch, tmp_path):
    # The darwin sandbox executable is only used when it exists and is executable.
    monkeypatch.setattr(cli, "_SANDBOX_EXEC_PATH", "/nonexistent/sandbox-exec")
    assert cli._sandbox_exec() is None
    fake_sandbox = tmp_path / "sandbox-exec"
    fake_sandbox.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_sandbox.chmod(0o755)
    monkeypatch.setattr(cli, "_SANDBOX_EXEC_PATH", str(fake_sandbox))
    assert cli._sandbox_exec() == str(fake_sandbox)
    # bwrap is looked up on the configured PATH string only.
    tools = tmp_path / "bin"
    tools.mkdir()
    bwrap = tools / "bwrap"
    bwrap.write_text("#!/bin/sh\n", encoding="utf-8")
    bwrap.chmod(0o755)
    assert cli._bwrap(str(tools)) == str(bwrap)
    assert cli._bwrap(None) is None
    assert cli._bwrap("") is None
    assert cli._bwrap(str(tmp_path / "empty")) is None


def test_confinement_on_linux_uses_bwrap(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "platform_name", lambda: "linux")
    bwrap = tmp_path / "bwrap"
    bwrap.write_text("#!/bin/sh\n", encoding="utf-8")
    bwrap.chmod(0o755)
    monkeypatch.setattr(cli, "_bwrap", lambda path_env: str(bwrap) if path_env else None)
    assert cli.check_confinement(None, "/bin") == ("bwrap", str(bwrap))
    with pytest.raises(CapabilityUnavailable, match="bwrap is unavailable"):
        cli.check_confinement(None, None)
    with pytest.raises(CapabilityUnavailable, match="requires darwin sandbox-exec"):
        cli.check_confinement("/profiles/x.sb", "/bin")


def test_confinement_on_an_unsupported_platform(monkeypatch):
    monkeypatch.setattr(cli, "platform_name", lambda: "win32")
    with pytest.raises(CapabilityUnavailable, match="no confinement profile is supported"):
        cli.check_confinement(None, None)


def test_supplied_profile_rules():
    assert cli._strip_sbpl_comments("; (allow network*)\n(deny network*)") == " \n(deny network*)"
    assert cli._supplied_profile_network_denied("(deny network*)")
    assert cli._supplied_profile_network_denied("; (allow network*)\n(deny network*)")
    assert cli._supplied_profile_network_denied("(deny ; note\n network*)")
    for text in (
        "(version 1)",
        "(allow network*)",
        "(deny network*) (allow network*)",
        "(deny network*) (allow default)",
        "(deny network*) (allow network-outbound)",
        "(deny network*) (allow network-inbound)",
        "(deny network*) (allow network-bind)",
        "(allow ; note\n network*) (deny network*)",
        # A pattern inside a quoted string can only reject, never accept.
        '(deny network*) "x (allow network*) y"',
        # Backslash escapes inside a quoted string keep the string open.
        '(deny network*) "a\\"b" (allow network*)',
    ):
        assert cli._supplied_profile_network_denied(text) is False, text


def test_strip_sbpl_comments_keeps_escapes_and_quotes_inside_strings():
    # A backslash inside a quoted string escapes the next character; the
    # string then closes, so the following allow rule is a real allow rule.
    text = '(deny network*) "a\\"b" ; (allow network*)'
    assert cli._strip_sbpl_comments(text).rstrip() == '(deny network*) "a\\"b"'
    # The escaped quote closes the string, so the allow rule is a comment.
    assert cli._supplied_profile_network_denied(text) is True
    # An escaped backslash leaves the closing quote meaningful too.
    text = '(deny network*) "a\\\\" ; (allow network*)'
    assert cli._strip_sbpl_comments(text).rstrip() == '(deny network*) "a\\\\"'
    assert cli._supplied_profile_network_denied(text) is True
    # Without the comment marker the same allow rule denies the profile.
    assert cli._supplied_profile_network_denied('(deny network*) "a\\\\" (allow network*)') is False


def test_check_supplied_profile(tmp_path):
    profile = tmp_path / "profile.sb"
    profile.write_text("(version 1)\n(deny network*)\n", encoding="utf-8")
    cli.check_supplied_profile(str(profile))
    profile.write_text("(version 1)\n(allow network*)\n", encoding="utf-8")
    with pytest.raises(CapabilityUnavailable, match="does not explicitly deny network"):
        cli.check_supplied_profile(str(profile))
    profile.write_bytes(b"(deny network*) \xff")
    with pytest.raises(CapabilityUnavailable, match="could not be read"):
        cli.check_supplied_profile(str(profile))
    with pytest.raises(CapabilityUnavailable, match="could not be read"):
        cli.check_supplied_profile(str(tmp_path / "missing.sb"))


def test_darwin_profile_text(tmp_path):
    outside = tmp_path / "outside"
    quoted = tmp_path / 'odd"root'
    text = cli.darwin_profile_text(tmp_path, [str(outside), str(quoted)])
    assert text.startswith("(version 1)\n(deny default)\n(allow process*)\n(allow sysctl-read)\n")
    assert f'(deny file-read* (subpath "{outside.resolve()}"))' in text
    assert f'(deny file-read* (subpath "{cli._sbpl_escape(str(quoted.resolve()))}"))' in text
    assert f'(allow file-write* (subpath "{tmp_path.resolve()}"))' in text
    assert (
        text.index("(deny file-read*")
        < text.index("(allow file-read*)")
        < text.index("(allow file-write*")
    )
    assert text.endswith("(deny network*)\n")
    assert cli._sbpl_escape('a\\b"c\nd\re\tf') == 'a\\\\b\\"c\\nd\\re\\tf'


def test_build_profile_uses_the_platform_default(darwin, tmp_path):
    profile = cli.build_profile(
        workspace=tmp_path, denied_roots=(), profile_file=None, path_env=None
    )
    assert profile.kind == "sandbox-exec"
    assert profile.argv_prefix[0] == "/usr/bin/sandbox-exec"
    assert profile.argv_prefix[1] == "-p"
    assert "(deny network*)" in profile.argv_prefix[2]
    assert profile.argv_prefix[3] == "--"
    assert profile.read_roots == ("/",)
    assert profile.write_roots == (str(tmp_path.resolve()),)
    assert profile.network is False
    with pytest.raises(ValueError, match="denied roots must be absolute paths"):
        cli.build_profile(
            workspace=tmp_path, denied_roots=("relative",), profile_file=None, path_env=None
        )


def test_build_profile_substitutes_placeholders_in_a_supplied_profile(darwin, tmp_path):
    profile_file = tmp_path / "template.sb"
    outside = tmp_path / "outside"
    profile_file.write_text(
        "(version 1)\n(deny default)\n{denied_roots}\n"
        '(allow file-write* (subpath "{workspace}"))\n(deny network*)\n',
        encoding="utf-8",
    )
    profile = cli.build_profile(
        workspace=tmp_path,
        denied_roots=(str(outside),),
        profile_file=str(profile_file),
        path_env=None,
    )
    text = profile.argv_prefix[2]
    assert f'(deny file-read* (subpath "{outside.resolve()}"))' in text
    assert f'(allow file-write* (subpath "{tmp_path.resolve()}"))' in text
    assert "{workspace}" not in text and "{denied_roots}" not in text
    assert profile.denied_roots == (str(outside.resolve()),)
    profile_file.write_text(
        '(version 1)\n(deny file-read* (subpath "{denied_root}"))\n(deny network*)\n',
        encoding="utf-8",
    )
    profile = cli.build_profile(
        workspace=tmp_path,
        denied_roots=(str(outside),),
        profile_file=str(profile_file),
        path_env=None,
    )
    assert f'(subpath "{outside.resolve()}")' in profile.argv_prefix[2]
    with pytest.raises(AdapterExecutionError, match="singular") as caught:
        cli.build_profile(
            workspace=tmp_path,
            denied_roots=(str(outside), str(tmp_path / "other")),
            profile_file=str(profile_file),
            path_env=None,
        )
    assert caught.value.reason == "conversion"
    profile_file.write_text("(version 1)\n(allow default)\n", encoding="utf-8")
    with pytest.raises(AdapterExecutionError, match="does not explicitly deny network"):
        cli.build_profile(
            workspace=tmp_path, denied_roots=(), profile_file=str(profile_file), path_env=None
        )
    with pytest.raises(AdapterExecutionError, match="could not be read") as caught:
        cli.build_profile(
            workspace=tmp_path, denied_roots=(), profile_file=str(tmp_path), path_env=None
        )
    assert isinstance(caught.value.__cause__, OSError)


def test_build_profile_uses_bwrap_on_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "platform_name", lambda: "linux")
    bwrap = tmp_path / "bwrap"
    bwrap.write_text("#!/bin/sh\n", encoding="utf-8")
    bwrap.chmod(0o755)
    monkeypatch.setattr(cli, "_bwrap", lambda path_env: str(bwrap))
    denied = tmp_path / "denied"
    profile = cli.build_profile(
        workspace=tmp_path, denied_roots=(str(denied),), profile_file=None, path_env="/bin"
    )
    assert profile.kind == "bwrap"
    assert profile.argv_prefix == (
        str(bwrap),
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        str(denied.resolve()),
        "--bind",
        str(tmp_path.resolve()),
        str(tmp_path.resolve()),
        "--unshare-net",
        "--die-with-parent",
        "--chdir",
        str(tmp_path.resolve()),
        "--",
    )


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------


def test_member_parts_accept_only_safe_relative_paths():
    assert cli._member_parts("assets/images/figure.svg") == ["assets", "images", "figure.svg"]
    for uri in ("../x", "/x", "a//b", "a/./b", "a/../b", "output.pdf", ".pyxsd-cli-hook/x", ""):
        with pytest.raises(AdapterExecutionError, match="unsafe resource URI") as caught:
            cli._member_parts(uri)
        assert caught.value.reason == "conversion"
        assert "Supply the WeasyPrint CLI executable" in str(caught.value)
    with pytest.raises(AdapterExecutionError, match="unsafe resource URI"):
        cli._member_parts(7)


def test_staging_writes_members_under_their_paths(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    cli._prepare_workspace_dirs(workspace)
    assert all((workspace / name).is_dir() for name in ("tmp", "home", "cache"))
    member = SimpleNamespace(uri="assets/figure.svg", read_bytes=lambda: ARTICLE_SVG)
    cli._stage_resources(workspace, [member])
    assert (workspace / "assets" / "figure.svg").read_bytes() == ARTICLE_SVG
    primary = cli._stage_primary(workspace, "docs/index.xhtml", ARTICLE_XHTML)
    assert primary == workspace / "docs" / "index.xhtml"
    assert primary.read_bytes() == ARTICLE_XHTML
    wrapper = cli._write_wrapper(workspace, '/opt/tools/we"asy $print')
    assert wrapper == workspace / ".pyxsd-weasyprint-cli"
    assert wrapper.stat().st_mode & 0o777 == 0o700
    text = wrapper.read_text(encoding="utf-8")
    assert text.startswith(
        "#!/bin/sh\nexport DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib:/usr/local/lib\n"
    )
    assert 'exec "/opt/tools/we\\"asy \\$print" "$@"' in text
    environment = cli._curated_environment(workspace)
    assert environment == {
        "TMPDIR": str(workspace / "tmp"),
        "HOME": str(workspace / "home"),
        "XDG_CACHE_HOME": str(workspace / "cache"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
    }
    assert cli._stderr_tail(b"  boom \n") == "boom"


def test_write_cli_hook_stages_the_hook_and_its_configuration(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    hook_dir = cli._write_cli_hook(
        workspace,
        base_uri=ARTICLE_BASE_URI,
        members={ARTICLE_MEMBER: "application/xhtml+xml", "styles/site.css": None},
        activation_token="token-1",
    )
    assert hook_dir == workspace / ".pyxsd-cli-hook"
    source = Path(hook.__file__).read_text(encoding="utf-8")
    assert (hook_dir / "_cli_hook.py").read_text(encoding="utf-8") == source
    sitecustomize = (hook_dir / "sitecustomize.py").read_text(encoding="utf-8")
    assert f"workspace={str(workspace)!r}" in sitecustomize
    assert f"base_uri={ARTICLE_BASE_URI!r}" in sitecustomize
    assert (
        "members={'articles/guide/index.xhtml': 'application/xhtml+xml', 'styles/site.css': None}"
        in sitecustomize
    )
    assert f"activation=({str(hook_dir / 'active')!r}, 'token-1')" in sitecustomize
    assert sitecustomize.index("import _cli_hook") < sitecustomize.index("_cli_hook.install()")


# ---------------------------------------------------------------------------
# Output validation and the probe
# ---------------------------------------------------------------------------


def test_output_limit_must_be_a_positive_integer():
    assert cli._output_limit({}) == cli._MAX_PDF_BYTES
    assert cli._output_limit({"max_output_bytes": 10}) == 10
    for limit in (True, "x", 0, -1, 1.5):
        with pytest.raises(AdapterExecutionError, match="invalid max_output_bytes budget"):
            cli._output_limit({"max_output_bytes": limit})


def test_read_output_validates_the_produced_pdf(tmp_path, monkeypatch):
    with pytest.raises(AdapterExecutionError, match="produced no output file"):
        cli._read_output(tmp_path, 100)
    (tmp_path / "output.pdf").mkdir()
    with pytest.raises(AdapterExecutionError, match="produced no output file"):
        cli._read_output(tmp_path, 100)
    (tmp_path / "output.pdf").rmdir()
    (tmp_path / "output.pdf").write_bytes(FAKE_PDF)
    assert cli._read_output(tmp_path, 100) == FAKE_PDF
    with pytest.raises(AdapterExecutionError, match="exceeds max_output_bytes=4"):
        cli._read_output(tmp_path, 4)
    (tmp_path / "output.pdf").write_bytes(b"not-a-pdf")
    with pytest.raises(AdapterExecutionError, match="does not start with %PDF magic"):
        cli._read_output(tmp_path, 100)
    (tmp_path / "output.pdf").write_bytes(FAKE_PDF)
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(OSError("sealed")))
    with pytest.raises(AdapterExecutionError, match="could not be read") as caught:
        cli._read_output(tmp_path, 100)
    assert isinstance(caught.value.__cause__, OSError)


def test_conversion_failures_never_retry_or_fall_back(monkeypatch, tmp_path):
    from pyxsd_catalog.xhtml.adapters.weasyprint import WeasyPrintCliTransform

    fake, executable = install_fake_cli(monkeypatch, tmp_path)
    transform = WeasyPrintCliTransform(cli=str(executable), profile_file=None, path_env=None)
    # A process failure is reported with the confinement guidance.
    fake.error = LocalProcessError("killed")
    with pytest.raises(AdapterExecutionError, match="did not complete: killed") as caught:
        run(transform, article_package())
    assert "The WeasyPrint CLI requires a confinement profile" in str(caught.value)
    assert len(fake.calls) == 1
    # A nonzero exit is reported with its stderr tail.
    monkeypatch.setattr(
        cli, "run_local", lambda spec, *, input, limits: ProcessResult(3, b"", b"boom\n")
    )
    with pytest.raises(AdapterExecutionError, match="exited with status 3: boom"):
        run(transform, article_package())
    # A relative denied root cannot be prepared and starts no process.
    with pytest.raises(AdapterExecutionError, match="could not be prepared") as caught:
        run(
            WeasyPrintCliTransform(
                cli=str(executable), profile_file=None, path_env=None, denied_roots=("relative",)
            ),
            article_package(),
        )
    assert isinstance(caught.value.__cause__, ValueError)
    assert "denied roots must be absolute paths" in str(caught.value)
    # A denied staging read is reported before any process starts.
    unreadable = SimpleNamespace(
        uri="assets/x.svg", read_bytes=lambda: (_ for _ in ()).throw(OSError("sealed"))
    )
    with pytest.raises(AdapterExecutionError, match="could not be prepared") as caught:
        cli.run_cli_conversion(
            cli=str(executable),
            profile_file=None,
            denied_roots=(),
            path_env=None,
            base_uri=ARTICLE_BASE_URI,
            document_uri="index.xhtml",
            document_media_type="application/xhtml+xml",
            xhtml=b"<html/>",
            resources=[unreadable],
            budgets={},
        )
    assert "sealed" in str(caught.value)


def test_conversion_output_is_bounded(monkeypatch, tmp_path):
    fake, executable = install_fake_cli(monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError, match="exceeds max_output_bytes=4"):
        cli.run_cli_conversion(
            cli=str(executable),
            profile_file=None,
            denied_roots=(),
            path_env=None,
            base_uri=ARTICLE_BASE_URI,
            document_uri="index.xhtml",
            document_media_type="application/xhtml+xml",
            xhtml=b"<html/>",
            resources=[],
            budgets={"max_output_bytes": 4},
        )
    # The budget is validated before the CLI runs.
    with pytest.raises(AdapterExecutionError, match="invalid max_output_bytes budget"):
        cli.run_cli_conversion(
            cli=str(executable),
            profile_file=None,
            denied_roots=(),
            path_env=None,
            base_uri=ARTICLE_BASE_URI,
            document_uri="index.xhtml",
            document_media_type="application/xhtml+xml",
            xhtml=b"<html/>",
            resources=[],
            budgets={"max_output_bytes": 0},
        )
    assert len(fake.calls) == 1


def test_probe_cli_reports_whether_the_confined_cli_answers(monkeypatch, tmp_path):
    fake, executable = install_fake_cli(monkeypatch, tmp_path)
    assert cli.probe_cli(cli=str(executable), profile_file=None, path_env=None) is True
    (call,) = fake.calls
    assert call["spec"].argv[-1] == "--version"
    assert call["limits"].timeout_seconds == cli._PROBE_TIMEOUT_SECONDS
    fake.error = LocalProcessError("killed")
    assert cli.probe_cli(cli=str(executable), profile_file=None, path_env=None) is False
    fake.error = None
    monkeypatch.setattr(cli, "platform_name", lambda: "win32")
    assert cli.probe_cli(cli=str(executable), profile_file=None, path_env=None) is False


# ---------------------------------------------------------------------------
# The staged hook: packaged member URLs and generator marker
# ---------------------------------------------------------------------------


def staged_hook(monkeypatch, tmp_path, *, base_uri=ARTICLE_BASE_URI, members=None, name="ws"):
    workspace = (tmp_path / name).resolve()
    workspace.mkdir()
    if members is None:
        members = dict.fromkeys((ARTICLE_MEMBER, "styles/site.css", "assets/images/figure.svg"))
    for member in members:
        target = workspace.joinpath(*member.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"member:" + member.encode())
    hook.configure(workspace=str(workspace), base_uri=base_uri, members=members)
    return hook, workspace


def test_hook_resolves_packaged_member_urls(monkeypatch, tmp_path):
    hook, workspace = staged_hook(monkeypatch, tmp_path)
    # Absolute logical-origin URLs, with or without an explicit default port
    # or a query, name the same staged members.
    for url in (
        "https://pyxsd.invalid/styles/site.css",
        "https://pyxsd.invalid:443/styles/site.css",
        "https://pyxsd.invalid/styles/site.css?v=2",
        "https://pyxsd.invalid/STYLES/SITE.css",
        "https://pyxsd.invalid/styles/%EF%BD%93ite.css",
    ):
        assert hook.resolve(url) == workspace / "styles/site.css"
    # An explicit default port in the logical base matches the omitted one.
    hook.configure(
        workspace=str(workspace),
        base_uri="https://pyxsd.invalid:443/" + ARTICLE_MEMBER,
        members=dict.fromkeys((ARTICLE_MEMBER, "styles/site.css")),
    )
    assert hook.resolve("https://pyxsd.invalid/styles/site.css") == workspace / "styles/site.css"
    hook.configure(
        workspace=str(workspace),
        base_uri="file:///" + ARTICLE_MEMBER,
        members=dict.fromkeys((ARTICLE_MEMBER, "styles/site.css")),
    )
    assert hook.resolve("file:///" + ARTICLE_MEMBER) == workspace / ARTICLE_MEMBER
    assert hook.resolve("file:///styles/site.css?v=2") == workspace / "styles/site.css"


def test_hook_passes_through_urls_outside_the_package(monkeypatch, tmp_path):
    hook, _workspace = staged_hook(monkeypatch, tmp_path)
    # Inline data and other origins are left to the CLI's default fetcher,
    # which cannot reach the network under confinement.
    assert hook.resolve("data:text/css,p%7B%7D") is None
    assert hook.resolve("https://styles.example/site.css") is None
    assert hook.resolve("https://pyxsd.invalid:8443/styles/site.css") is None
    # A file-based package has no HTTP origin to claim.
    hook.configure(
        workspace=str(tmp_path / "ws"),
        base_uri="file:///" + ARTICLE_MEMBER,
        members=dict.fromkeys((ARTICLE_MEMBER, "styles/site.css")),
    )
    assert hook.resolve("https://pyxsd.invalid/styles/site.css") is None
    # A file-based package has no logical authority, so any file authority is
    # cross-origin and refused rather than mapped to a staged member.
    with pytest.raises(hook.PackageUrlDenied, match="cross-origin"):
        hook.resolve("file://pyxsd.invalid/styles/site.css")


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://pyxsd.invalid/styles/missing.css",
        "https://pyxsd.invalid/styles/%2e%2e/escape.css",
        "https://pyxsd.invalid:bad/styles/site.css",
        "file://pyxsd.invalid:bad/styles/site.css",
    ],
)
def test_hook_refuses_packaged_urls_outside_the_staged_members(monkeypatch, tmp_path, url):
    hook, _workspace = staged_hook(monkeypatch, tmp_path)
    with pytest.raises(hook.PackageUrlDenied, match="refused"):
        hook.resolve(url)


@pytest.mark.parametrize(
    "url",
    [
        "file://other.example/styles/site.css",
        "file://localhost/styles/site.css",
        "file://pyxsd.invalid/styles/site.css",
        "file://pyxsd.invalid:443/styles/site.css",
        "file:///styles/site.css",
    ],
)
def test_hook_refuses_file_urls_under_an_https_base(monkeypatch, tmp_path, url):
    hook, _workspace = staged_hook(monkeypatch, tmp_path)
    with pytest.raises(hook.PackageUrlDenied, match="cross-origin"):
        hook.resolve(url)


def test_hook_refuses_unconfigured_and_non_member_staged_files(monkeypatch, tmp_path):
    monkeypatch.setattr(hook, "_state", None)
    with pytest.raises(hook.PackageUrlDenied, match="not configured"):
        hook.resolve("https://pyxsd.invalid/styles/site.css")
    _hook, workspace = staged_hook(
        monkeypatch, tmp_path, name="other", base_uri="file:///" + ARTICLE_MEMBER
    )
    (workspace / "output.pdf").write_bytes(b"%PDF")
    with pytest.raises(hook.PackageUrlDenied, match="refused"):
        hook.resolve((workspace / "output.pdf").as_uri())
    with pytest.raises(hook.PackageUrlDenied, match="refused"):
        hook.resolve("file:///articles/guide/../../output.pdf")


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/assets/images/figure.svg", "assets/images/figure.svg"),
        ("/./a//b/./c", "a/b/c"),
        ("/a/b/../c", "a/c"),
        ("/../escape.css", None),
        ("/%2Fslash.css", None),
        ("/%5cbackslash.css", None),
        ("/%00nul.css", None),
        ("/%ff.css", None),
    ],
)
def test_hook_member_path_normalization(path, expected):
    assert hook._member_path(path) == expected


def test_hook_patch_serves_members_and_strips_the_producer(monkeypatch, tmp_path):
    _hook, workspace = staged_hook(
        monkeypatch,
        tmp_path,
        base_uri="https://pyxsd.invalid/" + ARTICLE_MEMBER,
        members={
            ARTICLE_MEMBER: "application/xhtml+xml",
            "styles/site.css": None,
            "assets/figure": "image/svg+xml",
            "assets/blob.bin": None,
        },
    )
    default_calls: list[str] = []

    class FakeResponse:
        def __init__(self, url, body, headers):
            self.url = url
            self.body = body
            self.headers = headers

    class FakeURLFetcher:
        def fetch(self, url, headers=None):
            default_calls.append(url)
            return "default"

    class LocalFakeHTML:
        def __init__(self, *, base_url):
            self.base_url = base_url

        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            info = {"Producer": "WeasyPrint 70.0", "Title": "Title"}
            if finisher is not None:
                finisher(object(), SimpleNamespace(info=info))
            default_calls.append(("write", target, zoom, info))
            return "pdf"

    urls = SimpleNamespace(URLFetcher=FakeURLFetcher, URLFetcherResponse=FakeResponse)
    html_module = SimpleNamespace(HTML=LocalFakeHTML)
    hook._patch(urls, html_module)
    fetcher = FakeURLFetcher()
    stylesheet_url = "https://pyxsd.invalid/styles/site.css?v=2"
    response = fetcher.fetch(stylesheet_url)
    assert response.url == stylesheet_url
    assert response.body == b"member:styles/site.css"
    assert response.headers == {"Content-Type": "text/css"}
    figure = fetcher.fetch("https://pyxsd.invalid/ASSETS/%EF%BD%86igure")
    assert figure.body == b"member:assets/figure"
    assert figure.headers == {"Content-Type": "image/svg+xml"}
    unknown = fetcher.fetch("https://pyxsd.invalid/assets/blob.bin")
    assert unknown.headers == {"Content-Type": "application/octet-stream"}
    assert fetcher.fetch("data:text/plain,x") == "default"
    assert default_calls == ["data:text/plain,x"]
    # The wrapped write_pdf strips the producer and honors an existing finisher.
    seen: list[dict[str, str]] = []
    html = LocalFakeHTML(base_url=(workspace / ARTICLE_MEMBER).as_uri())
    assert html.base_url == ARTICLE_BASE_URI
    assert (
        html.write_pdf("out.pdf", finisher=lambda document, pdf: seen.append(dict(pdf.info)))
        == "pdf"
    )
    assert seen == [{"Title": "Title"}]
    assert default_calls[-1] == ("write", "out.pdf", 1, {"Title": "Title"})

    class BareHTML:
        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            if finisher is not None:
                finisher(object(), SimpleNamespace())
            return "bare"

    bare_urls = SimpleNamespace(URLFetcher=FakeURLFetcher, URLFetcherResponse=FakeResponse)
    hook._patch(bare_urls, SimpleNamespace(HTML=BareHTML))
    assert BareHTML().write_pdf() == "bare"


def test_hook_install_imports_and_patches_weasyprint(monkeypatch):
    seen = []
    monkeypatch.setattr(hook, "_patch", lambda urls, html: seen.append((urls, html)))
    monkeypatch.setattr(hook, "_state", None)
    fake_urls = SimpleNamespace()
    fake_weasyprint = SimpleNamespace()
    monkeypatch.setitem(sys.modules, "weasyprint", fake_weasyprint)
    monkeypatch.setitem(sys.modules, "weasyprint.urls", fake_urls)
    hook.install()
    assert seen == [(fake_urls, fake_weasyprint)]


def test_hook_patch_records_activation_after_write_pdf(monkeypatch, tmp_path):
    marker = tmp_path / "active"
    workspace = (tmp_path / "ws").resolve()
    workspace.mkdir()
    urls = SimpleNamespace(
        URLFetcher=SimpleNamespace(fetch=lambda *args, **kwargs: None),
        URLFetcherResponse=lambda *args: None,
    )

    class FirstHTML:
        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            return b"first-pdf"

    hook.configure(
        workspace=str(workspace),
        base_uri=ARTICLE_BASE_URI,
        members={ARTICLE_MEMBER: "application/xhtml+xml"},
        activation=(str(marker), "token-1"),
    )
    hook._patch(urls, SimpleNamespace(HTML=FirstHTML))
    assert not marker.exists()
    assert FirstHTML().write_pdf() == b"first-pdf"
    assert marker.read_text(encoding="utf-8") == f"token-1\n{sha256(b'first-pdf').hexdigest()}\n"

    # Rendering without a configured activation marker writes nothing.
    marker.unlink()

    class SecondHTML:
        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            return b"second-pdf"

    hook.configure(
        workspace=str(workspace), base_uri=ARTICLE_BASE_URI, members={ARTICLE_MEMBER: None}
    )
    hook._patch(urls, SimpleNamespace(HTML=SecondHTML))
    assert SecondHTML().write_pdf() == b"second-pdf"
    assert not marker.exists()

    # An unconfigured hook writes nothing either.
    class ThirdHTML:
        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            return b"third-pdf"

    monkeypatch.setattr(hook, "_state", None)
    hook._patch(urls, SimpleNamespace(HTML=ThirdHTML))
    assert ThirdHTML().write_pdf() == b"third-pdf"
    assert not marker.exists()


def test_hook_produced_pdf_observable_forms(tmp_path):
    target = tmp_path / "out.pdf"
    target.write_bytes(b"file-pdf")
    assert hook._produced_pdf(b"bytes", None) == b"bytes"
    assert hook._produced_pdf(None, str(target)) == b"file-pdf"
    assert hook._produced_pdf(None, target) == b"file-pdf"
    assert hook._produced_pdf(None, None) is None
    assert hook._produced_pdf(None, object()) is None
    assert hook._produced_pdf(None, tmp_path / "missing.pdf") is None


def test_hook_fails_the_child_when_the_renderer_logs_an_error(monkeypatch, tmp_path):
    class FakeResponse:
        def __init__(self, url, body, headers):
            self.url, self.body, self.headers = url, body, headers

    class FakeURLFetcher:
        def fetch(self, url, headers=None):
            return "default"

    class InitErrorHTML:
        def __init__(self, *, base_url):
            logging.getLogger("weasyprint").error("Failed to load stylesheet at x")
            self.base_url = base_url

        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            return b"%PDF-1.7 clean"

    urls = SimpleNamespace(URLFetcher=FakeURLFetcher, URLFetcherResponse=FakeResponse)
    html = SimpleNamespace(HTML=InitErrorHTML)
    hook._patch(urls, html)
    hook.configure(
        workspace=str(tmp_path), base_uri="https://pyxsd.invalid/drawing.xhtml", members={}
    )
    with pytest.raises(RuntimeError, match="WeasyPrint resource or render failure"):
        html.HTML(base_url="https://pyxsd.invalid/drawing.xhtml")

    class WriteErrorHTML:
        def __init__(self, *, base_url):
            self.base_url = base_url

        def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):
            logging.getLogger("weasyprint").error("Failed to render SVG image x")
            return b"%PDF-1.7 bad"

    hook._patch(urls, SimpleNamespace(HTML=WriteErrorHTML))
    with pytest.raises(RuntimeError, match="Failed to render SVG image"):
        WriteErrorHTML(base_url="x").write_pdf()


def test_hook_checked_call_propagates_renderer_errors():
    def raises():
        raise OSError("plain renderer exception")

    with pytest.raises(OSError, match="plain renderer exception"):
        hook._checked_call(raises)
    assert hook._checked_call(lambda: b"ok") == b"ok"


def test_hook_staged_sitecustomize_installs_in_a_fresh_interpreter(renderer_python, tmp_path):
    workspace = (tmp_path / "ws").resolve()
    workspace.mkdir()
    for member, data in (
        (ARTICLE_MEMBER, ARTICLE_XHTML),
        ("styles/site.css", b"p { color: navy }"),
        ("assets/images/figure.svg", ARTICLE_SVG),
    ):
        target = workspace.joinpath(*member.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    members = {
        ARTICLE_MEMBER: "application/xhtml+xml",
        "styles/site.css": "text/css",
        "assets/images/figure.svg": "image/svg+xml",
    }
    hook_dir = cli._write_cli_hook(
        workspace, base_uri=ARTICLE_BASE_URI, members=members, activation_token="test-token"
    )
    script = (
        "import weasyprint\n"
        "import weasyprint.urls\n"
        "import _cli_hook\n"
        "print(_cli_hook.resolve('https://pyxsd.invalid/styles/site.css').name)\n"
        "print(weasyprint.urls.URLFetcher.fetch.__module__)\n"
        "import pathlib, sys\n"
        "pdf = weasyprint.HTML(string='<html><body>x</body></html>').write_pdf()\n"
        "pathlib.Path(sys.argv[1]).write_bytes(pdf)\n"
    )
    fresh_pdf = tmp_path / "fresh.pdf"
    completed = subprocess.run(
        [renderer_python, "-c", script, str(fresh_pdf)],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(hook_dir)},
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["site.css", "_cli_hook"]
    assert (hook_dir / "active").read_text(encoding="utf-8") == (
        f"test-token\n{sha256(fresh_pdf.read_bytes()).hexdigest()}\n"
    )


def test_hook_replaces_the_staged_file_base_with_the_logical_base(tmp_path):
    # WeasyPrint's CLI passes the staged file URL as ``base_url``; the hook
    # substitutes the logical base before URL joining can turn a
    # scheme-relative reference into an indistinguishable file URL.
    workspace = (tmp_path / "base").resolve()
    workspace.mkdir()
    staged_file = workspace.joinpath(*ARTICLE_MEMBER.split("/"))
    staged_file.parent.mkdir(parents=True)
    staged_file.write_bytes(b"x")
    hook.configure(
        workspace=str(workspace),
        base_uri=ARTICLE_BASE_URI,
        members={ARTICLE_MEMBER: "application/xhtml+xml"},
    )
    seen = []

    class RecordingHTML:
        def __init__(self, *args, **kwargs):
            seen.append(kwargs.get("base_url"))

        def write_pdf(self, *args, **kwargs):
            return FAKE_PDF

    urls = SimpleNamespace(
        URLFetcher=SimpleNamespace(fetch=lambda *args, **kwargs: None),
        URLFetcherResponse=lambda *args: None,
    )
    hook._patch(urls, SimpleNamespace(HTML=RecordingHTML))
    staged = staged_file.as_uri()
    RecordingHTML(base_url=staged)
    RecordingHTML(base_url="https://other.example/index.xhtml")
    RecordingHTML()
    assert seen == [ARTICLE_BASE_URI, "https://other.example/index.xhtml", None]
