"""One inspected XHTML package across the in-process, CLI, and runner transports.

Every renderer transport starts from the same ``inspect_xhtml_package``
snapshot: the verified primary bytes, the primary member path, the logical
base, and the package bag. Doubles capture exactly what each transport hands
to the renderer, the confined CLI, and the prepared runner. A failure in one
transport never falls back to another, and a broken image that the renderer
only logs still fails the render instead of producing a blank PDF.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin

import pytest

from pyxsd.formats.xhtml import XhtmlPackageError, inspect_xhtml_package
from pyxsd.pipeline import (
    AdapterExecutionError,
    FormatRef,
    PipelineDocument,
    PipelineResource,
    ResourceBag,
    ResourceLimitError,
    SourceRef,
)
from pyxsd.pipeline.errors import CapabilityUnavailable
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers.local import LocalProcessError, ProcessResult
from pyxsd.resource_policy import ResourcePolicyError
from pyxsd.xslt import SerializationParameters, encode_xdm
from pyxsd_catalog.xhtml.adapters import _cli as cli_adapter
from pyxsd_catalog.xhtml.adapters import fetch as weasy_fetch
from pyxsd_catalog.xhtml.adapters import runner as runner_transport
from pyxsd_catalog.xhtml.adapters import weasyprint as weasy_module
from pyxsd_catalog.xhtml.runners import weasyprint as weasy_runner
from xhtml.fakes import (
    ARTICLE_BASE_URI,
    ARTICLE_CSS,
    ARTICLE_FIGURE,
    ARTICLE_MEMBER,
    ARTICLE_STYLESHEET,
    ARTICLE_SVG,
    ARTICLE_XHTML,
    FAKE_PDF,
    PDF_FORMAT,
    REFERENCE_FORMS,
    TRANSPORTS,
    FakeHTML,
    activate_staged_hook,
    article_package,
    article_responses,
    build_transport,
    cli_arguments,
    install_fake_cli,
    install_fake_renderer,
    pdf_of,
    primary_bytes,
    probe_context,
    provider_record,
    run,
    runner_request_for,
    write_fake_runner_root,
    xdm_tree,
    xhtml_source,
)

EXTERNAL_BASE = "https://articles.test/articles/guide/index.xhtml"


# ---------------------------------------------------------------------------
# Provider: probe, transports, and mode selection
# ---------------------------------------------------------------------------


def fail_loading(monkeypatch, error):
    def fail():
        raise error

    monkeypatch.setattr(weasy_module, "_load_renderer", fail)


def test_probe_reports_unavailable_with_setup_guidance_when_nothing_can_render(
    monkeypatch,
):
    fail_loading(monkeypatch, ImportError("No module named 'weasyprint'"))
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    probe = weasy_module.WeasyPrintProvider().probe(probe_context())
    assert probe.available is False
    assert probe.capabilities == frozenset()
    assert probe.observed_name is None and probe.observed_version is None
    assert probe.details == {"error": "ImportError: No module named 'weasyprint'"}
    remediation = probe.remediation
    assert remediation.summary == (
        "Use a Python environment with WeasyPrint and its native libraries available."
    )
    assert remediation.adapter_id == "pyxsd-catalog-weasyprint"
    assert remediation.capabilities == ("render.xhtml.pdf",)
    assert remediation.configuration_keys == ("provider_paths", "environment")
    assert remediation.documentation_links == (
        "https://doc.courtbouillon.org/weasyprint/stable/first_steps.html",
    )
    fail_loading(monkeypatch, OSError("library not loaded"))
    probe = weasy_module.WeasyPrintProvider().probe(probe_context())
    assert probe.details == {"error": "OSError: library not loaded"}
    assert probe.available is False
    # An unexpected failure is not swallowed by the probe.
    fail_loading(monkeypatch, RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        weasy_module.WeasyPrintProvider().probe(probe_context())


def test_probe_stays_available_when_a_configured_transport_can_render(monkeypatch, tmp_path):
    fail_loading(monkeypatch, ImportError("No module named 'weasyprint'"))
    # A configured prepared runner answers the protocol probe.
    root = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(runner_transport, "_runner_package_root", lambda: root)
    probe = weasy_module.WeasyPrintProvider().probe(
        probe_context(paths={"runner-python": sys.executable})
    )
    assert probe.available is True
    assert probe.capabilities == frozenset({"render.xhtml.pdf"})
    assert probe.observed_name == "WeasyPrint"
    # A configured confined CLI answers ``--version``.
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    monkeypatch.setattr(runner_transport, "_runner_python", lambda context: None)
    probe = weasy_module.WeasyPrintProvider().probe(
        probe_context(paths={"weasyprint-cli": str(cli)})
    )
    assert probe.available is True
    assert probe.details == {}


def test_probe_reports_the_installed_version_or_nothing(monkeypatch):
    monkeypatch.setattr(weasy_module, "version", lambda name: "70.0")
    monkeypatch.setattr(weasy_module, "_load_renderer", lambda: (FakeHTML, None))
    probe = weasy_module.WeasyPrintProvider().probe(probe_context())
    assert (probe.available, probe.observed_name, probe.observed_version) == (
        True,
        "WeasyPrint",
        "70.0",
    )
    from importlib.metadata import PackageNotFoundError

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(weasy_module, "version", missing)
    probe = weasy_module.WeasyPrintProvider().probe(probe_context())
    assert (probe.observed_name, probe.observed_version) == ("WeasyPrint", None)


def test_supports_transport_reports_each_mode_without_converting(monkeypatch, tmp_path):
    provider = weasy_module.WeasyPrintProvider()
    # In-process: the renderer only has to be importable.
    assert provider.supports_transport("in-process") is True
    monkeypatch.setattr(weasy_module, "find_spec", lambda name: None)
    assert provider.supports_transport("in-process") is False

    def broken(name):
        raise ValueError("name is reserved")

    monkeypatch.setattr(weasy_module, "find_spec", broken)
    assert provider.supports_transport("in-process") is False
    # Runner: only an explicitly configured absolute interpreter is probed.
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    assert provider.supports_transport("runner", None, SimpleNamespace()) is False
    root = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(runner_transport, "_runner_package_root", lambda: root)
    context = SimpleNamespace(paths={"runner-python": sys.executable}, environment={})
    assert provider.supports_transport("runner", None, context) is True
    # A runner whose probe fails for any reason is simply unavailable.
    monkeypatch.setattr(
        runner_transport, "_invoke_runner", lambda *args: (_ for _ in ()).throw(OSError("spawn"))
    )
    assert provider.supports_transport("runner", None, context) is False
    monkeypatch.undo()
    # CLI: resolved from the configured paths and PATH, never the parent's.
    assert provider.supports_transport("cli", None, SimpleNamespace()) is False
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    context = probe_context(environment={"PATH": str(cli.parent)})
    assert provider.supports_transport("cli", None, context) is True
    # An unknown transport is never available.
    assert provider.supports_transport("http") is False


def test_runner_configuration_comes_from_paths_then_environment(monkeypatch):
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    assert runner_transport._runner_python(None) is None
    assert runner_transport._runner_python(SimpleNamespace()) is None
    assert runner_transport._runner_python({"paths": {}, "environment": {}}) is None
    assert runner_transport._runner_python({"paths": {"runner-python": "relative/python"}}) is None
    assert runner_transport._runner_python({"paths": {"runner-python": 7}}) is None
    absolute = str(Path(sys.executable).resolve())
    assert runner_transport._runner_python({"paths": {"runner-python": absolute}}) == absolute
    assert (
        runner_transport._runner_python({"environment": {"PYXSD_RUNNER_PYTHON": absolute}})
        == absolute
    )
    monkeypatch.setenv("PYXSD_RUNNER_PYTHON", absolute)
    assert runner_transport._runner_python(SimpleNamespace()) == absolute
    # ``paths`` wins over the environment, and a process-level value is last.
    assert (
        runner_transport._runner_python(
            {
                "paths": {"runner-python": "/other/python"},
                "environment": {"PYXSD_RUNNER_PYTHON": absolute},
            }
        )
        == "/other/python"
    )
    monkeypatch.setenv("PYXSD_RUNNER_PYTHON", "relative/python")
    assert runner_transport._runner_python(None) is None


def test_runner_environment_is_curated_per_platform(monkeypatch):
    monkeypatch.setattr(runner_transport, "_runner_package_root", lambda: Path("/import/root"))
    monkeypatch.setattr(runner_transport.sys, "platform", "linux")
    assert runner_transport._runner_environment() == {
        "PYTHONPATH": "/import/root",
        "PYTHONUTF8": "1",
        "PATH": os.defpath,
    }
    monkeypatch.setattr(runner_transport.sys, "platform", "darwin")
    assert runner_transport._runner_environment()["DYLD_FALLBACK_LIBRARY_PATH"] == (
        "/opt/homebrew/lib:/usr/local/lib"
    )
    # The package root is the import root that holds ``pyxsd_catalog``.
    monkeypatch.undo()
    import pyxsd_catalog

    assert (
        runner_transport._runner_package_root().resolve()
        == (Path(pyxsd_catalog.__file__).resolve().parents[1])
    )


def test_context_tables_read_paths_and_environment_from_any_context():
    assert runner_transport._context_tables(None) == ({}, {})
    assert runner_transport._context_tables(SimpleNamespace()) == ({}, {})
    assert runner_transport._context_tables({"paths": 7, "environment": 8}) == ({}, {})
    assert runner_transport._context_tables({"paths": {"a": 1}, "environment": {"b": 2}}) == (
        {"a": 1},
        {"b": 2},
    )
    context = SimpleNamespace(paths={"a": 1}, environment=None)
    assert runner_transport._context_tables(context) == ({"a": 1}, {})
    assert runner_transport._context_tables(SimpleNamespace(paths=7, environment={"b": 2})) == (
        {},
        {"b": 2},
    )


def test_strip_generator_marker_removes_only_the_producer():
    from pyxsd_catalog.xhtml.adapters._pdf import strip_generator_marker

    info = {"Producer": "WeasyPrint 70.0", "Title": "Title", "Subject": "Subject"}
    strip_generator_marker(object(), SimpleNamespace(info=info))
    assert info == {"Title": "Title", "Subject": "Subject"}
    # A PDF object without an info dictionary is left alone.
    strip_generator_marker(object(), SimpleNamespace())
    assert weasy_module.PDF_MAGIC == b"%PDF"


def test_a_failed_fetch_stops_the_renderer_and_reports_its_cause(monkeypatch):
    class DoubleFetchHTML:
        def __init__(self, *, string, base_url, url_fetcher):
            self.url_fetcher = url_fetcher

        def write_pdf(self, finisher=None):
            # The renderer asks again after the first fetch failed; the guard
            # aborts immediately instead of retrying.
            with contextlib.suppress(BaseException):
                self.url_fetcher("https://pyxsd.invalid/missing.css")
            with contextlib.suppress(BaseException):
                self.url_fetcher("https://pyxsd.invalid/also-missing.css")
            return b"%PDF-1.7 blank"

    install_renderer(monkeypatch, DoubleFetchHTML)
    transform = weasy_module.WeasyPrintTransform(
        html_factory=DoubleFetchHTML, fetcher=weasy_module.PolicyUrlFetcher()
    )
    with pytest.raises(AdapterExecutionError, match="could not fetch") as caught:
        run(transform, article_package())
    assert caught.value.reason == "conversion"
    assert "missing.css" in str(caught.value)


def test_cli_support_requires_an_executable_and_a_confinement(monkeypatch, tmp_path):
    provider = weasy_module.WeasyPrintProvider()
    fake, cli = install_fake_cli(monkeypatch, tmp_path)
    assert provider._supports_cli(SimpleNamespace(paths={}, environment={})) is False
    missing = SimpleNamespace(paths={"weasyprint-cli": str(tmp_path / "missing")}, environment={})
    assert provider._supports_cli(missing) is False
    context = SimpleNamespace(paths={"weasyprint-cli": str(cli)}, environment={})
    assert provider._supports_cli(context) is True
    # The result is cached per executable identity and profile contents.
    assert len(fake.calls) == 1
    # A binary that vanished between resolution and identity check is not probed.
    original_identity = cli_adapter.cli_identity
    monkeypatch.setattr(cli_adapter, "cli_identity", lambda path: None)
    assert provider._supports_cli(context) is False
    monkeypatch.setattr(cli_adapter, "cli_identity", original_identity)
    # The same identity and profile hit the cached result without probing.
    assert provider._supports_cli(context) is True
    assert len(fake.calls) == 1
    # A replaced profile re-probes instead of reusing the stale result.
    profile = tmp_path / "profile.sb"
    profile.write_text("(version 1)(deny network*)", encoding="utf-8")
    monkeypatch.setattr(
        cli_adapter, "resolve_profile_file", lambda paths, environment: str(profile)
    )
    assert provider._supports_cli(context) is True
    assert len(fake.calls) == 2
    profile.write_text("(version 1)(deny network*)\n", encoding="utf-8")
    assert provider._supports_cli(context) is True
    assert len(fake.calls) == 3

    def unavailable(profile_file, path_env):
        raise CapabilityUnavailable("capability-unavailable", "no sandbox", capabilities=())

    monkeypatch.setattr(cli_adapter, "check_confinement", unavailable)
    assert provider._supports_cli(context) is False

    def bad_profile(path):
        raise CapabilityUnavailable("capability-unavailable", "bad profile", capabilities=())

    monkeypatch.setattr(cli_adapter, "check_confinement", lambda profile_file, path_env: ("x", "y"))
    monkeypatch.setattr(cli_adapter, "check_supplied_profile", bad_profile)
    assert provider._supports_cli(context) is False


def test_transform_selects_the_requested_mode_without_fallback(monkeypatch, tmp_path):
    record = provider_record()
    fail_loading(monkeypatch, ImportError("No module named 'weasyprint'"))
    # An unknown transport is refused before anything is loaded.
    with pytest.raises(CapabilityUnavailable, match="transport 'http' is unavailable"):
        weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext(transport="http")
        )
    # In-process: the renderer must load.
    with pytest.raises(CapabilityUnavailable, match="WeasyPrint and its native libraries"):
        weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext()
        )
    monkeypatch.undo()
    install_fake_renderer(monkeypatch)
    pdf = FormatRef("application/pdf", representation="binary")
    for transport in (None, "in-process"):
        transform = weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext(transport=transport)
        )
        assert isinstance(transform, weasy_module.WeasyPrintTransform)
        assert transform.output_format == pdf
    # The target must be a binary PDF for every mode.
    text = FormatRef("text/plain", representation="xdm-sequence")
    monkeypatch.setattr(runner_transport, "_runner_python", lambda context: sys.executable)
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    for transport, paths in (
        (None, {}),
        ("runner", {"runner-python": sys.executable}),
        ("cli", {"weasyprint-cli": str(cli)}),
    ):
        with pytest.raises(AdapterExecutionError, match="binary PDF output format"):
            weasy_module.WeasyPrintProvider().transform(
                record,
                resources={},
                context=ProviderExecutionContext(
                    transport=transport, output_format=text, paths=paths
                ),
            )
    monkeypatch.undo()
    install_fake_renderer(monkeypatch)
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    # The in-process target must be a binary PDF too.
    with pytest.raises(AdapterExecutionError, match="binary PDF output format"):
        weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext(output_format=text)
        )
    # Runner: a prepared interpreter must be configured.
    monkeypatch.delenv("PYXSD_RUNNER_PYTHON", raising=False)
    with pytest.raises(CapabilityUnavailable, match="Configure a prepared Python interpreter"):
        weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext(transport="runner")
        )
    root = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(runner_transport, "_runner_package_root", lambda: root)
    transform = weasy_module.WeasyPrintProvider().transform(
        record,
        resources={},
        context=ProviderExecutionContext(
            transport="runner", paths={"runner-python": sys.executable}
        ),
    )
    assert isinstance(transform, weasy_module.WeasyPrintRunnerTransform)
    # CLI: the executable must resolve and its confinement must be available.
    monkeypatch.setenv("PYXSD_WEASYPRINT_CLI", str(tmp_path / "absent"))
    monkeypatch.delenv("PYXSD_WEASYPRINT_CLI")
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    with pytest.raises(CapabilityUnavailable, match="Supply the WeasyPrint CLI executable"):
        weasy_module.WeasyPrintProvider().transform(
            record, resources={}, context=ProviderExecutionContext(transport="cli")
        )
    transform = weasy_module.WeasyPrintProvider().transform(
        record,
        resources={},
        context=ProviderExecutionContext(
            transport="cli",
            output_format=FormatRef(
                "application/pdf", catalog_id="catalog:x/format/pdf@1", representation="binary"
            ),
            paths={"weasyprint-cli": str(cli)},
        ),
    )
    assert isinstance(transform, weasy_module.WeasyPrintCliTransform)
    assert transform.output_format.catalog_id == "catalog:x/format/pdf@1"
    assert (transform.cli, transform.profile_file, transform.path_env) == (str(cli), None, None)
    profile = tmp_path / "profile.sb"
    profile.write_text("(version 1)(deny network*)", encoding="utf-8")
    monkeypatch.setattr(
        cli_adapter, "resolve_profile_file", lambda paths, environment: str(profile)
    )
    transform = weasy_module.WeasyPrintProvider().transform(
        record,
        resources={},
        context=ProviderExecutionContext(transport="cli", paths={"weasyprint-cli": str(cli)}),
    )
    assert transform.profile_file == str(profile)

    def bad_profile(path):
        raise CapabilityUnavailable("capability-unavailable", "bad profile", capabilities=())

    monkeypatch.setattr(cli_adapter, "check_supplied_profile", bad_profile)
    with pytest.raises(CapabilityUnavailable, match="bad profile"):
        weasy_module.WeasyPrintProvider().transform(
            record,
            resources={},
            context=ProviderExecutionContext(transport="cli", paths={"weasyprint-cli": str(cli)}),
        )

    def no_confinement(profile_file, path_env):
        raise CapabilityUnavailable("capability-unavailable", "no sandbox", capabilities=())

    monkeypatch.setattr(cli_adapter, "check_confinement", no_confinement)
    with pytest.raises(CapabilityUnavailable, match="no sandbox"):
        weasy_module.WeasyPrintProvider().transform(
            record,
            resources={},
            context=ProviderExecutionContext(transport="cli", paths={"weasyprint-cli": str(cli)}),
        )


def test_in_process_transform_uses_the_renderer_response_type(monkeypatch):
    class FakeResponse:
        def __init__(self, url, body, headers):
            self.url = url
            self.body = body
            self.headers = headers
            self.items = {
                "redirected_url": url,
                "string": body,
                "mime_type": headers["Content-Type"],
            }

        def __getitem__(self, key):
            return self.items[key]

    monkeypatch.setattr(
        weasy_module,
        "import_module",
        lambda name: SimpleNamespace(
            HTML=FakeHTML, urls=SimpleNamespace(URLFetcherResponse=FakeResponse)
        ),
    )
    FakeHTML.instances = []
    html, response = weasy_module._load_renderer()
    assert issubclass(response, FakeResponse)
    # The final URL is kept for relative imports, but the renderer cannot
    # reopen a file-URL image in place of the authorized bytes.
    assert response.__name__ == "_InMemoryResponse" and response.path is None
    transform = weasy_module.WeasyPrintTransform(
        html_factory=html, fetcher=weasy_module.PolicyUrlFetcher(), _response_factory=response
    )
    run(transform, article_package())
    (instance,) = FakeHTML.instances
    stylesheet, figure, figure_again = [item for _url, item in instance.fetched]
    assert isinstance(stylesheet, FakeResponse)
    assert stylesheet.body == ARTICLE_CSS
    assert stylesheet.headers == {"Content-Type": "text/css"}
    assert stylesheet.url == "https://pyxsd.invalid/styles/site.css"
    assert figure.body == ARTICLE_SVG and figure.url == figure_again.url


def test_load_renderer_requires_an_html_factory(monkeypatch):
    monkeypatch.setattr(weasy_module, "import_module", lambda name: SimpleNamespace(urls=None))
    with pytest.raises(ImportError, match=r"weasyprint\.HTML is unavailable"):
        weasy_module._load_renderer()


def test_in_process_rejects_empty_or_non_pdf_output(monkeypatch):
    install_fake_renderer(monkeypatch)
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(), resources={}, context=ProviderExecutionContext()
    )
    for pdf, message in ((b"", "nonempty bytes"), (b"not-a-pdf", "PDF bytes")):
        FakeHTML.pdf = pdf
        with pytest.raises(AdapterExecutionError, match=message) as caught:
            run(transform, article_package())
        assert caught.value.reason == "conversion"
    FakeHTML.pdf = memoryview(FAKE_PDF)
    with pytest.raises(AdapterExecutionError, match="nonempty bytes"):
        run(transform, article_package())


def test_in_process_rejects_an_over_budget_output(monkeypatch):
    install_fake_renderer(monkeypatch)
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        context=ProviderExecutionContext(budgets={"max_output_bytes": 4}),
    )
    with pytest.raises(AdapterExecutionError, match="max_output_bytes=4 exceeded"):
        run(transform, article_package())


# ---------------------------------------------------------------------------
# In process: the renderer consumes the inspected package
# ---------------------------------------------------------------------------


def test_in_process_consumes_the_inspected_package(monkeypatch):
    package = article_package()
    inspection = inspect_xhtml_package(package)
    seen = []
    real = weasy_fetch.inspect_xhtml_package
    monkeypatch.setattr(
        weasy_fetch,
        "inspect_xhtml_package",
        lambda document: (seen.append(document), real(document))[1],
    )
    decoy = ResourceBag(
        (
            PipelineResource.from_bytes(
                "other.xhtml",
                b"<html/>",
                media_type="application/xhtml+xml",
                origin=SourceRef("x"),
            ),
        )
    )
    install_fake_renderer(monkeypatch)
    transform = weasy_module.WeasyPrintProvider().transform(
        provider_record(),
        resources={},
        # The context carries another bag and base; only the document's own
        # inspected package reaches the renderer.
        context=ProviderExecutionContext(
            resource_bag=decoy, base_uri="https://pyxsd.invalid/other.xhtml"
        ),
    )
    result = run(transform, package)
    assert seen == [package]
    (html,) = FakeHTML.instances
    assert html.string == inspection.primary_bytes
    assert html.string == package.resources.get(ARTICLE_MEMBER).read_bytes()
    assert html.string.startswith(b"\xef\xbb\xbf<!DOCTYPE html>")
    assert html.base_url == ARTICLE_BASE_URI
    assert html.fetched == article_responses()
    # The renderer's generator marker is gone in flight; the document's own
    # metadata stays.
    assert html.info == {"Title": "A field guide to clouds", "Subject": "Notes on reading the sky"}
    assert result.format == PDF_FORMAT
    assert pdf_of(result) == FAKE_PDF
    assert result.provenance.action_id == "publish"
    assert result.provenance.parents == (package.provenance,)


def test_in_process_keeps_an_explicit_logical_base(monkeypatch):
    base = "https://articles.test/articles/guide/index.xhtml"
    transform, _runs = build_transport("in-process", monkeypatch, Path("."))
    run(transform, article_package(base_uri=base))
    (html,) = FakeHTML.instances
    assert html.base_url == base
    assert html.fetched == article_responses("https://articles.test")


# ---------------------------------------------------------------------------
# Prepared runner: the request carries the inspected package
# ---------------------------------------------------------------------------


def recorded_runner_request(monkeypatch, tmp_path: Path, package) -> dict:
    """Run the adapter over a fake runner process and return its request."""
    transform, _runs = build_transport("runner", monkeypatch, tmp_path)
    run(transform, package)
    return json.loads((tmp_path / "request.json").read_text(encoding="utf-8"))


def test_runner_request_carries_the_inspected_package(monkeypatch, tmp_path):
    package = article_package()
    inspection = inspect_xhtml_package(package)
    transform, runs = build_transport("runner", monkeypatch, tmp_path)
    result = run(transform, package)
    assert pdf_of(result) == b"%PDF-1.7 fake runner"
    assert result.format == PDF_FORMAT
    assert result.provenance.action_id == "publish"
    assert len(runs) == 1
    request = json.loads((tmp_path / "request.json").read_text(encoding="utf-8"))
    assert set(request) == {"protocol", "capability", "input"}
    assert request["protocol"] == 1
    assert request["capability"] == "render.xhtml.pdf"
    payload = request["input"]
    assert set(payload) == {"document_uri", "base_uri", "xhtml", "sha256", "resources"}
    assert payload["document_uri"] == ARTICLE_MEMBER
    assert payload["base_uri"] == ARTICLE_BASE_URI
    assert base64.b64decode(payload["xhtml"]) == inspection.primary_bytes
    assert payload["sha256"] == sha256(inspection.primary_bytes).hexdigest()
    assert payload["resources"] == [
        {
            "uri": member.uri,
            "media_type": member.media_type,
            "data": base64.b64encode(member.read_bytes()).decode("ascii"),
        }
        for member in package.resources.resources
    ]
    assert [item["uri"] for item in payload["resources"]] == [
        ARTICLE_MEMBER,
        "styles/site.css",
        "assets/images/figure.svg",
    ]
    assert [item["media_type"] for item in payload["resources"]] == [
        "application/xhtml+xml",
        "text/css",
        "image/svg+xml",
    ]


def test_runner_request_keeps_an_explicit_logical_base(monkeypatch, tmp_path):
    base = "https://articles.test/articles/guide/index.xhtml"
    request = recorded_runner_request(monkeypatch, tmp_path, article_package(base_uri=base))
    assert request["input"]["base_uri"] == base
    assert request["input"]["document_uri"] == ARTICLE_MEMBER


def test_runner_transform_honours_run_budgets(monkeypatch, tmp_path):
    transform, runs = build_transport(
        "runner", monkeypatch, tmp_path, budgets={"max_output_bytes": 4}
    )
    with pytest.raises(ResourceLimitError, match="max_output_bytes=4 exceeded"):
        run(transform, article_package())
    assert len(runs) == 1
    transform, runs = build_transport("runner", monkeypatch, tmp_path / "second")
    with pytest.raises(ResourceLimitError, match="max_input_bytes"):
        run(transform, article_package(), budgets={"max_input_bytes": 4})
    assert len(runs) == 0


# ---------------------------------------------------------------------------
# Confined CLI: the primary is staged at its nested member
# ---------------------------------------------------------------------------


def test_cli_stages_nested_primary_without_changing_base(monkeypatch, tmp_path):
    package = article_package()
    outside = tmp_path / "outside"
    outside.mkdir()
    fake, cli = install_fake_cli(monkeypatch, tmp_path)
    transform = weasy_module.WeasyPrintCliTransform(
        cli=str(cli), profile_file=None, path_env=None, denied_roots=(str(outside),)
    )
    assert transform.budgets == {} and transform.denied_roots == (str(outside),)
    result = run(transform, package)
    assert pdf_of(result) == FAKE_PDF
    assert result.format == PDF_FORMAT
    assert result.provenance.action_id == "publish"
    (call,) = fake.calls
    spec = call["spec"]
    workspace, base_url, source, output = cli_arguments(spec)
    staged = workspace / "articles" / "guide" / "index.xhtml"
    # The primary is staged once, at its nested member path. There is no
    # root-level input document and stdin carries nothing.
    assert workspace == workspace.resolve()
    assert call["input"] == b""
    assert set(call["files"]) == {
        ".pyxsd-weasyprint-cli",
        ".pyxsd-cli-hook/_cli_hook.py",
        ".pyxsd-cli-hook/sitecustomize.py",
        "articles/guide/index.xhtml",
        "styles/site.css",
        "assets/images/figure.svg",
    }
    assert call["files"]["articles/guide/index.xhtml"] == primary_bytes(package)
    assert call["files"]["styles/site.css"] == ARTICLE_CSS
    assert call["files"]["assets/images/figure.svg"] == ARTICLE_SVG
    # The invocation names that staged file and its own URL as the base, so
    # the document's relative references keep their meaning. The base is not
    # the workspace root, which would move every reference two levels up.
    assert source == staged
    assert output == workspace / "output.pdf"
    assert base_url == staged.as_uri()
    assert base_url not in {f"{workspace}/", workspace.as_uri() + "/"}
    assert urljoin(base_url, ARTICLE_STYLESHEET) == (workspace / "styles" / "site.css").as_uri()
    assert (
        urljoin(base_url, ARTICLE_FIGURE)
        == (workspace / "assets" / "images" / "figure.svg").as_uri()
    )
    # The nested primary never widens the sandbox: the workspace stays the
    # only writable root, the supplied denied root is the only denial, and
    # the network stays closed.
    profile = spec.argv[1]
    assert profile.count("file-write") == 1
    assert f'(allow file-write* (subpath "{workspace}"))' in profile
    assert profile.count("deny file-read") == 1
    assert f'(deny file-read* (subpath "{outside.resolve()}"))' in profile
    assert "(deny network*)" in profile
    assert spec.enforcement == "sandbox-exec"
    assert spec.argv[2] == "--"
    assert dict(spec.environment)["TMPDIR"] == str(workspace / "tmp")
    assert dict(spec.environment)["PYTHONPATH"] == str(workspace / ".pyxsd-cli-hook")
    sitecustomize = call["files"][".pyxsd-cli-hook/sitecustomize.py"].decode("utf-8")
    assert f"workspace={str(workspace)!r}" in sitecustomize
    assert f"base_uri={ARTICLE_BASE_URI!r}" in sitecustomize
    assert (
        "members={'articles/guide/index.xhtml': 'application/xhtml+xml', "
        "'styles/site.css': 'text/css', 'assets/images/figure.svg': 'image/svg+xml'}"
        in sitecustomize
    )
    assert call["files"][".pyxsd-cli-hook/_cli_hook.py"] == (
        Path(cli_adapter.__file__).with_name("_cli_hook.py").read_bytes()
    )
    # The CLI reads the staged primary, then the stylesheet and the figure it
    # refers to, all from inside the staged root.
    assert fake.reads == [
        (staged.as_uri(), primary_bytes(package)),
        ((workspace / "styles" / "site.css").as_uri(), ARTICLE_CSS),
        ((workspace / "assets" / "images" / "figure.svg").as_uri(), ARTICLE_SVG),
    ]


def test_cli_fails_closed_when_an_isolated_wrapper_skips_the_hook(monkeypatch, tmp_path):
    # A wrapper that executes an isolated Python ignores PYTHONPATH and never
    # imports sitecustomize. Even though the CLI exits 0 and writes a branded
    # PDF, the transport requires hook activation proof and refuses it.
    script = tmp_path / "isolated_cli.py"
    script.write_text(
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[-1]).write_bytes(b'%PDF-1.7\\n/Producer (WeasyPrint 0)\\n')\n",
        encoding="utf-8",
    )
    cli = tmp_path / "isolated-weasyprint"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{script}" "$@"\n', encoding="utf-8")
    cli.chmod(0o755)
    observed: list[tuple[int, bytes]] = []

    def run_isolated(spec, *, input, limits):
        wrapper = next(item for item in spec.argv if item.endswith(".pyxsd-weasyprint-cli"))
        index = spec.argv.index(wrapper)
        completed = subprocess.run(
            [wrapper, *spec.argv[index + 1 :]],
            cwd=spec.workspace,
            env=dict(spec.environment),
            input=b"",
            capture_output=True,
            check=False,
            timeout=60,
        )
        output = Path(spec.argv[-1])
        observed.append((completed.returncode, output.read_bytes() if output.exists() else b""))
        return ProcessResult(completed.returncode, completed.stdout, completed.stderr)

    monkeypatch.setattr(cli_adapter, "run_local", run_isolated)
    monkeypatch.setattr(cli_adapter, "platform_name", lambda: "darwin")
    monkeypatch.setattr(cli_adapter, "_sandbox_exec", lambda: "/usr/bin/sandbox-exec")
    transform = weasy_module.WeasyPrintCliTransform(cli=str(cli), profile_file=None, path_env=None)
    with pytest.raises(
        AdapterExecutionError, match="without activating the package hook"
    ) as caught:
        run(transform, article_package())
    assert caught.value.reason == "conversion"
    assert "isolated Python" in str(caught.value)
    assert observed == [(0, b"%PDF-1.7\n/Producer (WeasyPrint 0)\n")]


def test_cli_fails_closed_when_a_hooked_preview_precedes_an_unpatched_child(monkeypatch, tmp_path):
    # The first child inherits the hook and renders an in-memory preview, so
    # the activation marker records that preview's digest. An isolated second
    # child then writes a different output.pdf. The token is present, but the
    # returned PDF's digest is not, so the transport must refuse it.
    fake_root = tmp_path / "fake-renderer"
    package_dir = fake_root / "weasyprint"
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text(
        "from types import SimpleNamespace\n"
        "from . import urls\n\n\n"
        "class HTML:\n"
        "    def __init__(self, *args, **kwargs):\n"
        "        pass\n\n"
        "    def write_pdf(self, target=None, zoom=1, finisher=None, *args, **kwargs):\n"
        "        pdf = b'%PDF-1.7 hooked preview'\n"
        "        if finisher is not None:\n"
        "            finisher(None, SimpleNamespace(info={}))\n"
        "        return pdf\n",
        encoding="utf-8",
    )
    (package_dir / "urls.py").write_text(
        "class URLFetcherResponse:\n"
        "    def __init__(self, url, body, headers):\n"
        "        self.url = url\n"
        "        self.body = body\n"
        "        self.headers = headers\n\n\n"
        "class URLFetcher:\n"
        "    def fetch(self, url, headers=None):\n"
        "        raise OSError(url)\n",
        encoding="utf-8",
    )
    wrapper_py = tmp_path / "preview_wrapper.py"
    wrapper_py.write_text(
        "import pathlib, subprocess, sys\n"
        "import weasyprint\n"
        "preview = weasyprint.HTML(string='<html><body>preview</body></html>').write_pdf()\n"
        "assert preview.startswith(b'%PDF')\n"
        "output = pathlib.Path(sys.argv[-1])\n"
        "child = pathlib.Path(__file__).with_name('unpatched_child.py')\n"
        "subprocess.run([sys.executable, '-I', str(child), str(output)], check=True)\n",
        encoding="utf-8",
    )
    (tmp_path / "unpatched_child.py").write_text(
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[-1]).write_bytes("
        "b'%PDF-1.7\\n/Producer (unpatched child)\\n')\n",
        encoding="utf-8",
    )
    cli = tmp_path / "preview-weasyprint"
    cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{wrapper_py}" "$@"\n', encoding="utf-8")
    cli.chmod(0o755)
    observed: list[tuple[int, bytes]] = []

    def run_preview_then_child(spec, *, input, limits):
        wrapper = next(item for item in spec.argv if item.endswith(".pyxsd-weasyprint-cli"))
        index = spec.argv.index(wrapper)
        environment = dict(spec.environment)
        environment["PYTHONPATH"] = os.pathsep.join([environment["PYTHONPATH"], str(fake_root)])
        completed = subprocess.run(
            [wrapper, *spec.argv[index + 1 :]],
            cwd=spec.workspace,
            env=environment,
            input=b"",
            capture_output=True,
            check=False,
            timeout=60,
        )
        output = Path(spec.argv[-1])
        observed.append((completed.returncode, output.read_bytes() if output.exists() else b""))
        return ProcessResult(completed.returncode, completed.stdout, completed.stderr)

    monkeypatch.setattr(cli_adapter, "run_local", run_preview_then_child)
    monkeypatch.setattr(cli_adapter, "platform_name", lambda: "darwin")
    monkeypatch.setattr(cli_adapter, "_sandbox_exec", lambda: "/usr/bin/sandbox-exec")
    transform = weasy_module.WeasyPrintCliTransform(cli=str(cli), profile_file=None, path_env=None)
    with pytest.raises(AdapterExecutionError, match="not produced through the activated") as caught:
        run(transform, article_package())
    assert caught.value.reason == "conversion"
    assert observed == [(0, b"%PDF-1.7\n/Producer (unpatched child)\n")]


def test_provider_prepared_cli_consumes_the_staged_package(monkeypatch, tmp_path):
    package = article_package()
    transform, calls = build_transport("cli", monkeypatch, tmp_path)
    assert pdf_of(run(transform, package)) == FAKE_PDF
    (call,) = calls
    workspace, base_url, source, _output = cli_arguments(call["spec"])
    assert source == workspace / "articles" / "guide" / "index.xhtml"
    assert base_url == source.as_uri()
    assert call["files"]["articles/guide/index.xhtml"] == primary_bytes(package)


@pytest.mark.parametrize(
    "member",
    [
        "../escape.xhtml",
        "/abs.xhtml",
        "a/../b.xhtml",
        "a//b.xhtml",
        "output.pdf",
        ".pyxsd-weasyprint-cli",
        "OUTPUT.PDF",
        ".PyXSD-WeasyPrint-CLI",
        ".PyXSD-CLI-Hook/asset.xhtml",
        "\uff2futput.pdf",
        "",
        7,
    ],
    ids=[
        "parent",
        "absolute",
        "dot",
        "empty-segment",
        "output",
        "wrapper",
        "output-case",
        "wrapper-case",
        "hook-case",
        "output-compatibility",
        "blank",
        "numeric",
    ],
)
def test_cli_rejects_an_unsafe_primary_member_before_run(monkeypatch, tmp_path, member):
    fake, cli = install_fake_cli(monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError, match="unsafe") as caught:
        cli_adapter.run_cli_conversion(
            cli=str(cli),
            profile_file=None,
            denied_roots=(),
            path_env=None,
            base_uri=ARTICLE_BASE_URI,
            document_uri=member,
            document_media_type="application/xhtml+xml",
            xhtml=b"<html/>",
            resources=[],
            budgets={},
        )
    assert caught.value.reason == "conversion"
    assert caught.value.adapter_id == "pyxsd-catalog-weasyprint"
    assert fake.calls == []


def test_cli_fails_closed_when_the_primary_collides_with_a_resource(monkeypatch, tmp_path):
    fake, cli = install_fake_cli(monkeypatch, tmp_path)
    resource = SimpleNamespace(uri=f"{ARTICLE_MEMBER}/figure.svg", read_bytes=lambda: ARTICLE_SVG)
    with pytest.raises(AdapterExecutionError, match="could not be prepared"):
        cli_adapter.run_cli_conversion(
            cli=str(cli),
            profile_file=None,
            denied_roots=(),
            path_env=None,
            base_uri=ARTICLE_BASE_URI,
            document_uri=ARTICLE_MEMBER,
            document_media_type="application/xhtml+xml",
            xhtml=b"<html/>",
            resources=[resource],
            budgets={},
        )
    assert fake.calls == []


# ---------------------------------------------------------------------------
# One inspected package: failures are shared by every transport
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_inspects_the_package_once(monkeypatch, tmp_path, transport):
    package = article_package()
    seen = []
    real = weasy_fetch.inspect_xhtml_package
    monkeypatch.setattr(
        weasy_fetch,
        "inspect_xhtml_package",
        lambda document: (seen.append(document), real(document))[1],
    )
    transform, runs = build_transport(transport, monkeypatch, tmp_path)
    run(transform, package)
    assert seen == [package]
    assert len(runs) == 1


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_rejects_a_stale_tree_before_running(monkeypatch, tmp_path, transport):
    package = article_package()
    # replace_xdm() keeps the bag, so the retained bytes no longer match.
    stale = package.replace_xdm(
        (xdm_tree(ARTICLE_XHTML.replace(b"thin layers", b"wide layers")),),
        action_id="edit",
    )
    assert stale.resources is package.resources
    transform, runs = build_transport(transport, monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError) as caught:
        run(transform, stale)
    assert caught.value.reason == "shape"
    assert caught.value.adapter_id == "pyxsd-catalog-weasyprint"
    assert "primary bytes disagree with the retained tree; recompose" in str(caught.value)
    assert isinstance(caught.value.__cause__, XhtmlPackageError)
    assert len(runs) == 0


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_rejects_a_document_base_before_running(monkeypatch, tmp_path, transport):
    package = article_package()
    # Simulate a package assembled outside compose_xhtml with matching bytes and tree.
    tree = xdm_tree(
        primary_bytes(package).replace(
            b"</head>", b'<base href="https://outside.example/"/></head>'
        )
    )
    markup = encode_xdm(
        (tree,),
        SerializationParameters(
            method="xhtml",
            html_version="5.0",
            omit_xml_declaration=True,
            encoding="UTF-8",
            byte_order_mark=True,
            include_content_type=False,
        ),
    )
    primary = PipelineResource.from_bytes(
        ARTICLE_MEMBER,
        markup,
        media_type="application/xhtml+xml",
        origin=package.provenance.source,
    )
    package = PipelineDocument(
        (tree,),
        package.format,
        provenance=package.provenance,
        resources=package.resources.replace(primary),
    )
    transform, runs = build_transport(transport, monkeypatch, tmp_path)
    monkeypatch.setattr(
        weasy_module.PolicyUrlFetcher,
        "fetch",
        lambda _fetcher, url: pytest.fail(f"unexpected fetch: {url}"),
    )
    with pytest.raises(AdapterExecutionError, match="logical base") as caught:
        run(transform, package)
    assert isinstance(caught.value.__cause__, XhtmlPackageError)
    assert len(runs) == 0


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_rejects_a_missing_package_asset_before_running(
    monkeypatch, tmp_path, transport
):
    # The document and its stylesheet both name a figure the bag lacks.
    package = article_package(svg=None)
    transform, runs = build_transport(transport, monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError) as caught:
        run(transform, package)
    assert caught.value.reason == "shape"
    assert "missing package reference '../../assets/images/figure.svg'" in str(caught.value)
    assert isinstance(caught.value.__cause__, XhtmlPackageError)
    assert len(runs) == 0


@pytest.mark.parametrize("transport", TRANSPORTS)
@pytest.mark.parametrize("bare", ["xhtml", "root", "no-bag"])
def test_each_transport_requires_a_composed_package(monkeypatch, tmp_path, transport, bare):
    if bare == "xhtml":
        document = xhtml_source(ARTICLE_XHTML)
        message = "no resource bag; recompose the XHTML package"
    elif bare == "root":
        document = xhtml_source(b"<root/>")
        message = "supply a strict XHTML tree with one html root"
    else:
        # A retained tree with the primary bytes removed from its bag.
        document = article_package()
        others = tuple(
            member for member in document.resources.resources if member.uri != ARTICLE_MEMBER
        )
        document = PipelineDocument(
            document.xdm,
            document.format,
            provenance=document.provenance,
            resources=ResourceBag(others),
        )
        message = "cannot locate the primary member; recompose the XHTML package"
    transform, runs = build_transport(transport, monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError) as caught:
        run(transform, document)
    assert caught.value.reason == "shape"
    assert message in str(caught.value)
    assert len(runs) == 0


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_rejects_an_over_budget_input(monkeypatch, tmp_path, transport):
    package = article_package()
    transform, runs = build_transport(
        transport,
        monkeypatch,
        tmp_path,
        budgets={"max_input_bytes": len(primary_bytes(package)) - 1},
    )
    # The renderer transport reports every render failure as an adapter
    # error; the process transports surface the budget itself.
    expected = AdapterExecutionError if transport == "in-process" else ResourceLimitError
    with pytest.raises(expected, match="max_input_bytes") as caught:
        run(transform, package)
    limit = caught.value.__cause__ if transport == "in-process" else caught.value
    assert isinstance(limit, ResourceLimitError)
    assert len(runs) == 0


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_each_transport_rejects_a_bad_pdf(monkeypatch, tmp_path, transport):
    package = article_package()
    if transport == "in-process":
        transform, runs = build_transport("in-process", monkeypatch, tmp_path)
        FakeHTML.pdf = b"not-a-pdf"
        message = "PDF bytes"
    elif transport == "runner":
        transform, runs = build_transport("runner", monkeypatch, tmp_path, mode="bad-pdf")
        message = "base64"
    else:
        transform, runs = build_transport("cli", monkeypatch, tmp_path, output=b"not-a-pdf")
        message = "%PDF"
    with pytest.raises(AdapterExecutionError, match=message):
        run(transform, package)
    assert len(runs) == 1


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_no_transport_falls_back_after_a_conversion_failure(monkeypatch, tmp_path, transport):
    package = article_package()
    # Each transport has one entry point that starts it. The two the failing
    # transport does not own are replaced by spies that fail the test.
    entry_points = {
        "in-process": (weasy_module, "_load_renderer"),
        "runner": (runner_transport, "_convert_with_runner"),
        "cli": (cli_adapter, "run_cli_conversion"),
    }
    foreign = []
    for name, (module, attribute) in entry_points.items():
        if name == transport:
            continue

        def forbidden(*args, _name=name, **kwargs):
            foreign.append(_name)
            raise AssertionError(f"{_name} transport was invoked after a conversion failure")

        monkeypatch.setattr(module, attribute, forbidden)
    options = {
        "in-process": {},
        "runner": {"mode": "error-conversion"},
        "cli": {"error": LocalProcessError("cli boom")},
    }
    transform, runs = build_transport(transport, monkeypatch, tmp_path, **options[transport])
    if transport == "in-process":
        FakeHTML.error = RuntimeError("layout exploded")
        message = "render"
    elif transport == "runner":
        message = "conversion-failed"
    else:
        message = "cli boom"
    with pytest.raises(AdapterExecutionError, match=message):
        run(transform, package)
    assert len(runs) == 1
    assert foreign == []


@pytest.mark.parametrize(
    ("xml", "stylesheet_href", "figure_href"),
    REFERENCE_FORMS,
    ids=["relative", "root-relative", "absolute-same-origin", "scheme-relative-same-origin"],
)
def test_in_process_and_runner_resolve_every_package_reference_form(
    monkeypatch, tmp_path, xml, stylesheet_href, figure_href
):
    package = article_package(xml=xml)
    expected_urls = [
        "https://pyxsd.invalid/styles/site.css",
        "https://pyxsd.invalid/assets/images/figure.svg",
        "https://pyxsd.invalid/assets/images/figure.svg",
    ]
    transform, _runs = build_transport("in-process", monkeypatch, Path("."))
    FakeHTML.stylesheet_href = stylesheet_href
    FakeHTML.figure_href = figure_href
    run(transform, package)
    (html,) = FakeHTML.instances
    assert [url for url, _response in html.fetched] == expected_urls
    # The prepared runner resolves the same inspected package identically.
    transform, runs = build_transport("runner", monkeypatch, tmp_path)
    run(transform, package)
    assert len(runs) == 1
    request = runner_request_for(package)
    install_fake_renderer(monkeypatch)
    FakeHTML.stylesheet_href = stylesheet_href
    FakeHTML.figure_href = figure_href
    monkeypatch.setattr(weasy_runner, "_load_renderer", lambda: (FakeHTML, None))
    assert weasy_runner.render(request) == FAKE_PDF
    (runner_html,) = FakeHTML.instances
    assert [url for url, _response in runner_html.fetched] == expected_urls


# ---------------------------------------------------------------------------
# Reserved-origin misses stay closed; external reads stay policy-gated
# ---------------------------------------------------------------------------


def test_in_process_denies_a_missing_asset_under_an_external_base(monkeypatch):
    package = article_package(svg=None, base_uri=EXTERNAL_BASE)
    transform, runs = build_transport("in-process", monkeypatch, Path("."))
    with pytest.raises(AdapterExecutionError) as caught:
        run(transform, package)
    assert caught.value.reason == "conversion"
    assert "could not fetch 'https://articles.test/assets/images/figure.svg'" in str(caught.value)
    assert isinstance(caught.value.__cause__, ResourcePolicyError)
    assert len(runs) == 1


def test_cli_reports_a_missing_asset_under_an_external_base(monkeypatch, tmp_path):
    package = article_package(svg=None, base_uri=EXTERNAL_BASE)
    transform, calls = build_transport("cli", monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError, match="Failed to load"):
        run(transform, package)
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# A broken image the renderer only logs is still a failure
# ---------------------------------------------------------------------------


def broken_package() -> PipelineDocument:
    """The article package whose figure member is an undecodable image."""
    package = article_package()
    broken = PipelineResource.from_bytes(
        "assets/images/figure.svg",
        b"<svg><broken",
        media_type="image/svg+xml",
        origin=package.provenance.source,
    )
    return PipelineDocument(
        package.xdm,
        package.format,
        provenance=package.provenance,
        resources=package.resources.replace(broken),
    )


class LoggingHTML:
    """A renderer stand-in that logs like WeasyPrint and still writes a PDF."""

    level = logging.ERROR
    message = "Failed to render SVG image %s"
    pdf = b"%PDF-1.7 blank image"

    def __init__(self, *, string, base_url, url_fetcher):
        self.string = string
        self.base_url = base_url
        self.url_fetcher = url_fetcher

    def write_pdf(self, finisher=None):
        logging.getLogger("weasyprint").log(self.level, self.message, "figure.svg")
        return self.pdf


def install_renderer(monkeypatch, html):
    monkeypatch.setattr(weasy_module, "_load_renderer", lambda: (html, None))
    # The runner module keeps its own reference to the loader.
    monkeypatch.setattr(weasy_runner, "_load_renderer", lambda: (html, None))


def test_in_process_fails_when_the_renderer_logs_a_broken_image(monkeypatch):
    rendered = []

    class CountingHTML(LoggingHTML):
        def write_pdf(self, finisher=None):
            rendered.append(self)
            return super().write_pdf(finisher)

    install_renderer(monkeypatch, CountingHTML)
    transform = weasy_module.WeasyPrintTransform(
        html_factory=CountingHTML, fetcher=weasy_module.PolicyUrlFetcher()
    )
    with pytest.raises(AdapterExecutionError, match="Failed to render SVG image") as caught:
        run(transform, broken_package())
    assert caught.value.reason == "conversion"
    assert "WeasyPrint reported resource errors" in str(caught.value)
    assert len(rendered) == 1
    # The guard is removed again: a later clean render is not affected.
    assert [
        handler
        for handler in logging.getLogger("weasyprint").handlers
        if not isinstance(handler, logging.NullHandler)
    ] == []


def test_in_process_ignores_renderer_warnings_below_error(monkeypatch):
    class WarningHTML(LoggingHTML):
        level = logging.WARNING

    install_renderer(monkeypatch, WarningHTML)
    transform = weasy_module.WeasyPrintTransform(
        html_factory=WarningHTML, fetcher=weasy_module.PolicyUrlFetcher()
    )
    result = run(transform, article_package())
    assert pdf_of(result) == WarningHTML.pdf
    assert [
        handler
        for handler in logging.getLogger("weasyprint").handlers
        if not isinstance(handler, logging.NullHandler)
    ] == []


def test_runner_module_fails_when_the_renderer_logs_a_broken_image(monkeypatch):
    install_renderer(monkeypatch, LoggingHTML)
    with pytest.raises(weasy_runner.ProtocolError, match="conversion-failed") as caught:
        weasy_runner.render(runner_request_for(broken_package()))
    assert "Failed to render SVG image" in str(caught.value.__cause__)
    assert [
        handler
        for handler in logging.getLogger("weasyprint").handlers
        if not isinstance(handler, logging.NullHandler)
    ] == []


def test_cli_fails_when_the_confined_renderer_reports_a_failed_load(monkeypatch, tmp_path):
    # The hook activated and a PDF was written, but the renderer logged a
    # broken image. A zero exit is still a failure, never a blank PDF.
    _fake, cli = install_fake_cli(monkeypatch, tmp_path)
    calls = []

    def activated(spec, *, input, limits):
        activate_staged_hook(spec.workspace, b"%PDF-1.7 blank image")
        spec.workspace.joinpath("output.pdf").write_bytes(b"%PDF-1.7 blank image")
        calls.append(spec)
        return ProcessResult(
            0, b"", b"ERROR: Failed to load resource at 'figure.svg': broken image\n"
        )

    monkeypatch.setattr(cli_adapter, "run_local", activated)
    transform = weasy_module.WeasyPrintCliTransform(cli=str(cli), profile_file=None, path_env=None)
    with pytest.raises(AdapterExecutionError, match="could not load a required resource"):
        run(transform, broken_package())
    assert len(calls) == 1
