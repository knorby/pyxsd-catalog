"""Prepared-runner transport and the runner module of the shared XHTML PDF edge.

The adapter sends one inspected XHTML package to a prepared interpreter as a
version-1 request; the runner module rebuilds that one logical package and
renders it without touching any file or network. Malformed requests, wrong
replies, and failed renders are refused on both sides, and no transport ever
falls back to another.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
from pathlib import Path

import pytest

from pyxsd.pipeline import AdapterExecutionError
from pyxsd.pipeline.errors import CapabilityUnavailable
from pyxsd.providers.local import LocalProcessError, ProcessResult, ProcessSpawnError
from pyxsd_catalog.runners._protocol import ProtocolError
from pyxsd_catalog.xhtml.adapters import runner as transport
from pyxsd_catalog.xhtml.runners import weasyprint as runner
from xhtml.fakes import (
    ARTICLE_BASE_URI,
    ARTICLE_CSS,
    ARTICLE_MEMBER,
    ARTICLE_TITLE,
    FAKE_PDF,
    FakeHTML,
    article_package,
    article_responses,
    build_transport,
    install_fake_renderer,
    primary_bytes,
    run,
    runner_request_for,
)

EXTERNAL_BASE = "https://articles.test/articles/guide/index.xhtml"


# ---------------------------------------------------------------------------
# Runner module: request validation
# ---------------------------------------------------------------------------


def install_runner_renderer(monkeypatch, html=None):
    install_fake_renderer(monkeypatch)
    monkeypatch.setattr(runner, "_load_renderer", lambda: (html or FakeHTML, None))


def test_runner_module_reconstructs_the_nested_package(monkeypatch, tmp_path):
    package = article_package()
    request = _recorded_request(monkeypatch, tmp_path, package)
    install_runner_renderer(monkeypatch)
    assert runner.render(request) == FAKE_PDF
    (html,) = FakeHTML.instances
    assert html.string == primary_bytes(package)
    assert html.base_url == ARTICLE_BASE_URI
    assert html.fetched == article_responses()
    # The runner removes the renderer's generator marker in flight too.
    assert html.info == {"Title": ARTICLE_TITLE, "Subject": "Notes on reading the sky"}


def _recorded_request(monkeypatch, tmp_path: Path, package) -> dict:
    transform, _runs = build_transport("runner", monkeypatch, tmp_path)
    run(transform, package)
    return json.loads((tmp_path / "request.json").read_text(encoding="utf-8"))


def test_runner_module_accepts_a_canonical_file_base(monkeypatch):
    package = article_package(base_uri="file:///articles/guide/index.xhtml")
    request = runner_request_for(package)
    install_runner_renderer(monkeypatch)
    assert runner.render(request) == FAKE_PDF
    (html,) = FakeHTML.instances
    assert html.base_url == "file:///articles/guide/index.xhtml"
    assert [url for url, _response in html.fetched] == [
        "file:///styles/site.css",
        "file:///assets/images/figure.svg",
        "file:///assets/images/figure.svg",
    ]


def test_runner_module_reconstructs_an_explicit_base(monkeypatch, tmp_path):
    base = "https://articles.test/articles/guide/index.xhtml"
    request = _recorded_request(monkeypatch, tmp_path, article_package(base_uri=base))
    install_runner_renderer(monkeypatch)
    assert runner.render(request) == FAKE_PDF
    (html,) = FakeHTML.instances
    assert html.base_url == base
    assert html.fetched == article_responses("https://articles.test")


def _drop(key):
    return lambda payload: payload.pop(key)


def _set(key, value):
    return lambda payload: payload.__setitem__(key, value)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


RUNNER_MUTATIONS = {
    "no-document-uri": _drop("document_uri"),
    "blank-document-uri": _set("document_uri", ""),
    "numeric-document-uri": _set("document_uri", 7),
    "unknown-document-uri": _set("document_uri", "other.xhtml"),
    "unsafe-document-uri": _set("document_uri", "../index.xhtml"),
    "no-base-uri": _drop("base_uri"),
    "blank-base-uri": _set("base_uri", ""),
    "numeric-base-uri": _set("base_uri", 7),
    "relative-base-uri": _set("base_uri", ARTICLE_MEMBER),
    "base-uri-for-another-member": _set("base_uri", "https://pyxsd.invalid/other.xhtml"),
    "base-uri-with-query": _set("base_uri", f"{ARTICLE_BASE_URI}?x=1"),
    "base-uri-with-fragment": _set("base_uri", f"{ARTICLE_BASE_URI}#top"),
    "base-uri-with-credentials": _set(
        "base_uri", "https://user@pyxsd.invalid/articles/guide/index.xhtml"
    ),
    "base-uri-with-space": _set("base_uri", "https://pyxsd.invalid/articles/guide/index .xhtml"),
    "base-uri-with-bad-port": _set(
        "base_uri", "https://pyxsd.invalid:bad/articles/guide/index.xhtml"
    ),
    "base-uri-with-broken-ipv6": _set("base_uri", "https://[broken/articles/guide/index.xhtml"),
    "file-base-uri-with-host": _set("base_uri", "file://host/articles/guide/index.xhtml"),
    "http-base-uri-without-host": _set("base_uri", "https:///articles/guide/index.xhtml"),
    "base-uri-noncanonical-path": _set(
        "base_uri", "https://pyxsd.invalid/articles/guide/%69ndex.xhtml"
    ),
    "base-uri-invalid-encoding": _set("base_uri", "https://pyxsd.invalid/%ff.xhtml"),
    "base-uri-unsupported-scheme": _set(
        "base_uri", "ftp://pyxsd.invalid/articles/guide/index.xhtml"
    ),
    "base-uri-without-path": _set("base_uri", "https://pyxsd.invalid"),
    "base-uri-with-dot-segment": _set(
        "base_uri", "https://pyxsd.invalid/articles/guide/./index.xhtml"
    ),
    "no-sha256": _drop("sha256"),
    "blank-sha256": _set("sha256", ""),
    "wrong-sha256": _set("sha256", "0" * 64),
    "edited-primary-bytes": lambda payload: payload.__setitem__(
        "xhtml", _b64(base64.b64decode(payload["xhtml"]) + b" ")
    ),
    "primary-member-absent": lambda payload: payload["resources"].pop(0),
    "primary-member-differs": lambda payload: payload["resources"][0].update(
        {"data": _b64(b"<html xmlns='http://www.w3.org/1999/xhtml'/>")}
    ),
    "duplicate-figure": lambda payload: payload["resources"].append(payload["resources"][-1]),
    "escaping-figure": lambda payload: payload["resources"][-1].update({"uri": "../../etc/passwd"}),
    "resources-not-a-list": _set("resources", {}),
    "resource-not-an-object": lambda payload: payload["resources"].append(7),
    "resource-uri-numeric": lambda payload: payload["resources"][-1].update({"uri": 7}),
    "resource-media-type-numeric": lambda payload: payload["resources"][-1].update(
        {"media_type": 9}
    ),
    "resource-data-not-text": lambda payload: payload["resources"][-1].update({"data": 7}),
    "resource-data-not-base64": lambda payload: payload["resources"][-1].update(
        {"data": "!!!not-base64!!!"}
    ),
}


@pytest.mark.parametrize("name", sorted(RUNNER_MUTATIONS))
def test_runner_module_rejects_malformed_requests(monkeypatch, name):
    install_runner_renderer(monkeypatch)
    request = runner_request_for(article_package())
    RUNNER_MUTATIONS[name](request["input"])
    with pytest.raises(runner.ProtocolError) as caught:
        runner.render(request)
    assert str(caught.value) == "invalid-request"
    assert FakeHTML.instances == []


def test_runner_module_rejects_requests_of_another_shape(monkeypatch):
    install_runner_renderer(monkeypatch)
    for request in (None, [], "request"):
        with pytest.raises(runner.ProtocolError, match="invalid-request"):
            runner.render(request)
    # Another capability is a protocol mismatch; a missing one too.
    for request in ({"protocol": 1}, {"capability": "render.other.pdf", "input": {}}):
        with pytest.raises(runner.ProtocolError, match="protocol-mismatch"):
            runner.render(request)
    with pytest.raises(runner.ProtocolError, match="invalid-request"):
        runner.render({"capability": runner.CAPABILITY})
    with pytest.raises(runner.ProtocolError, match="invalid-request"):
        runner.render({"capability": runner.CAPABILITY, "input": []})
    # A missing resource list means no members at all: the primary is absent.
    request = runner_request_for(article_package())
    del request["input"]["resources"]
    with pytest.raises(runner.ProtocolError, match="invalid-request"):
        runner.render(request)
    assert FakeHTML.instances == []


def test_runner_module_reports_an_unavailable_renderer(monkeypatch):
    def unavailable():
        raise ImportError("No module named 'weasyprint'")

    monkeypatch.setattr(runner, "_load_renderer", unavailable)
    with pytest.raises(runner.ProtocolError, match="renderer-unavailable") as caught:
        runner.render(runner_request_for(article_package()))
    # The renderer's own diagnostic is not leaked through the protocol.
    assert str(caught.value) == "renderer-unavailable"
    assert caught.value.__cause__ is None or "weasyprint" in str(caught.value.__cause__)


def test_runner_module_denies_a_missing_asset_under_an_external_base(monkeypatch):
    package = article_package(svg=None, base_uri=EXTERNAL_BASE)
    install_runner_renderer(monkeypatch)
    with pytest.raises(runner.ProtocolError, match="conversion-failed"):
        runner.render(runner_request_for(package))
    (html,) = FakeHTML.instances
    assert [url for url, _response in html.fetched] == ["https://articles.test/styles/site.css"]


def test_runner_module_uses_the_renderer_response_type(monkeypatch):
    class FakeResponse:
        def __init__(self, url, body, headers):
            self.url = url
            self.body = body
            self.headers = headers

    responses = []

    class ResponseHTML:
        def __init__(self, *, string, base_url, url_fetcher):
            self.url_fetcher = url_fetcher

        def write_pdf(self, finisher=None):
            response = self.url_fetcher("https://pyxsd.invalid/styles/site.css")
            responses.append(response)
            return b"%PDF-1.7 response"

    def factory(url, body, headers):
        return FakeResponse(url, body, headers)

    monkeypatch.setattr(runner, "_load_renderer", lambda: (ResponseHTML, factory))
    assert runner.render(runner_request_for(article_package())) == b"%PDF-1.7 response"
    (response,) = responses
    assert isinstance(response, FakeResponse)
    assert response.url == "https://pyxsd.invalid/styles/site.css"
    assert response.body == ARTICLE_CSS
    assert response.headers == {"Content-Type": "text/css"}


def test_runner_module_reports_a_failed_fetch(monkeypatch):
    class FailingFetchHTML:
        def __init__(self, *, string, base_url, url_fetcher):
            self.url_fetcher = url_fetcher

        def write_pdf(self, finisher=None):
            for name in ("missing.css", "also-missing.css"):
                with contextlib.suppress(BaseException):
                    self.url_fetcher(f"https://pyxsd.invalid/{name}")
            return b"%PDF-1.7 blank"

    install_runner_renderer(monkeypatch, FailingFetchHTML)
    with pytest.raises(runner.ProtocolError, match="conversion-failed") as caught:
        runner.render(runner_request_for(article_package()))
    assert "denied" in str(caught.value.__cause__)


def test_runner_emit_writes_one_reply_or_reports_a_broken_stdout(monkeypatch):
    class GoodStdout:
        def __init__(self):
            self.buffer = io.BytesIO()

        def write(self, *args):
            raise AssertionError("the runner writes only through the binary buffer")

    good = GoodStdout()
    monkeypatch.setattr(runner.sys, "stdout", good)
    assert runner._emit({"protocol": 1, "ok": True}) is True
    assert json.loads(good.buffer.getvalue()) == {"protocol": 1, "ok": True}

    class BrokenStdout:
        buffer = None

    monkeypatch.setattr(runner.sys, "stdout", BrokenStdout())
    assert runner._emit({"protocol": 1, "ok": True}) is False


def test_runner_module_reports_render_failures_as_conversion_failures(monkeypatch):
    class ExplodingHTML(FakeHTML):
        def write_pdf(self, finisher=None):
            raise RuntimeError("layout exploded")

    install_runner_renderer(monkeypatch, ExplodingHTML)
    with pytest.raises(runner.ProtocolError, match="conversion-failed") as caught:
        runner.render(runner_request_for(article_package()))
    assert "layout exploded" in str(caught.value.__cause__)

    class NotPdfHTML(FakeHTML):
        def write_pdf(self, finisher=None):
            return b"not-a-pdf"

    install_runner_renderer(monkeypatch, NotPdfHTML)
    with pytest.raises(runner.ProtocolError, match="conversion-failed"):
        runner.render(runner_request_for(article_package()))


def test_runner_probe_and_main(monkeypatch):
    from importlib.metadata import PackageNotFoundError

    def uninstalled(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(runner, "version", uninstalled)
    monkeypatch.setattr(runner, "_load_renderer", lambda: (FakeHTML, None))
    assert runner.probe() == {"protocol": 1, "capability": "render.xhtml.pdf", "ready": True}
    monkeypatch.setattr(runner, "version", lambda name: "70.0")
    assert runner.probe()["version"] == "70.0"
    # A blank observed version is dropped from the reply.
    monkeypatch.setattr(runner, "version", lambda name: " ")
    assert "version" not in runner.probe()

    def unavailable():
        raise ImportError("No module named 'weasyprint'")

    monkeypatch.setattr(runner, "_load_renderer", unavailable)
    assert runner.probe() == {"protocol": 1, "capability": "render.xhtml.pdf", "ready": False}

    class Broken(io.BytesIO):
        def write(self, data):
            raise OSError("closed stdout")

    monkeypatch.setattr(runner, "_emit", lambda reply: True)
    assert runner.main(["--probe"]) == 0
    assert runner.main(["--unknown"]) == 0
    monkeypatch.setattr(runner, "_emit", lambda reply: False)
    assert runner.main(["--probe"]) == 2
    assert runner.main(["--unknown"]) == 2


def test_runner_main_runs_one_request(monkeypatch):
    install_runner_renderer(monkeypatch)
    package = article_package()
    request = runner_request_for(package)
    replies = []

    def emit(reply):
        replies.append(reply)
        return True

    monkeypatch.setattr(runner, "read_request", lambda stream: request)
    monkeypatch.setattr(runner, "_emit", emit)
    assert runner.main([]) == 0
    assert replies == [{"protocol": 1, "ok": True, "output": {"pdf": _b64(FAKE_PDF)}}]

    def malformed(stream):
        raise ProtocolError("request-too-large")

    monkeypatch.setattr(runner, "read_request", malformed)
    assert runner.main([]) == 0
    assert replies[-1] == {
        "protocol": 1,
        "ok": False,
        "error": {"code": "request-too-large", "message": "request-too-large"},
    }

    def broken(stream):
        raise OSError("stdin closed")

    monkeypatch.setattr(runner, "read_request", broken)
    assert runner.main([]) == 0
    assert replies[-1]["error"] == {"code": "conversion-failed", "message": "conversion-failed"}


def test_runner_module_decode_and_text_helpers():
    assert runner._decode(_b64(b"x")) == b"x"
    for value in (7, None, "!!!not-base64!!!"):
        with pytest.raises(runner.ProtocolError, match="invalid-request"):
            runner._decode(value)
    assert runner._text({"name": "value"}, "name") == "value"
    for payload in ({}, {"name": ""}, {"name": 7}):
        with pytest.raises(runner.ProtocolError, match="invalid-request"):
            runner._text(payload, "name")


# ---------------------------------------------------------------------------
# Runner transport: process replies and failures
# ---------------------------------------------------------------------------


def stub_invocation(monkeypatch, **result):
    calls = []

    def invoke(python, argv, payload, timeout):
        calls.append((python, argv, payload, timeout))
        if "error" in result:
            raise result["error"]
        return ProcessResult(result.get("returncode", 0), result.get("stdout", b""), b"")

    monkeypatch.setattr(transport, "_invoke_runner", invoke)
    return calls


def test_probe_runner_accepts_only_a_ready_protocol_one_reply(monkeypatch):
    ready = {
        "protocol": 1,
        "capability": "render.xhtml.pdf",
        "ready": True,
    }
    calls = stub_invocation(monkeypatch, stdout=json.dumps(ready).encode())
    assert transport._probe_runner("/python") is True
    assert calls[0][1] == ("-m", "pyxsd_catalog.xhtml.runners.weasyprint", "--probe")
    assert calls[0][2] == b""
    for reply in (
        {"protocol": 1, "capability": "render.xhtml.pdf", "ready": False},
        {"protocol": 1, "capability": "render.other.pdf", "ready": True},
        {"protocol": 2, "capability": "render.xhtml.pdf", "ready": True},
        {"protocol": "1", "capability": "render.xhtml.pdf", "ready": True},
        {"protocol": 1.0, "capability": "render.xhtml.pdf", "ready": True},
        {"protocol": 1, "capability": "render.xhtml.pdf", "ready": "yes"},
    ):
        stub_invocation(monkeypatch, stdout=json.dumps(reply).encode())
        assert transport._probe_runner("/python") is False
    stub_invocation(monkeypatch, stdout=b"not json")
    assert transport._probe_runner("/python") is False
    stub_invocation(monkeypatch, stdout=b"\xff", returncode=1)
    assert transport._probe_runner("/python") is False
    stub_invocation(monkeypatch, error=OSError("spawn"))
    assert transport._probe_runner("/python") is False


def test_parse_runner_reply_accepts_only_a_pdf_payload():
    ok = {"protocol": 1, "ok": True, "output": {"pdf": _b64(b"%PDF-1.7 ok")}}
    assert transport._parse_runner_reply(json.dumps(ok).encode()) == b"%PDF-1.7 ok"
    for stdout, message in (
        (b"not json", "malformed reply"),
        (json.dumps({"protocol": 2, "ok": True}).encode(), "protocol mismatch"),
        (json.dumps({"protocol": "1", "ok": True}).encode(), "protocol mismatch"),
        (json.dumps({"protocol": 1, "ok": True}).encode(), "no pdf output"),
        (json.dumps({"protocol": 1, "ok": True, "output": "x"}).encode(), "no pdf output"),
        (json.dumps({"protocol": 1, "ok": True, "output": {"pdf": ""}}).encode(), "no pdf output"),
        (
            json.dumps({"protocol": 1, "ok": True, "output": {"pdf": "!!!not-base64!!!"}}).encode(),
            "not valid base64",
        ),
        (
            json.dumps({"protocol": 1, "ok": True, "output": {"pdf": _b64(b"no pdf")}}).encode(),
            "does not start with %PDF magic",
        ),
        (json.dumps({"protocol": 1, "ok": False}).encode(), "conversion-failed"),
        (
            json.dumps({"protocol": 1, "ok": False, "error": "boom"}).encode(),
            "conversion-failed",
        ),
        (
            json.dumps({"protocol": 1, "ok": False, "error": {"code": ""}}).encode(),
            "conversion-failed",
        ),
        (
            json.dumps({"protocol": 1, "ok": False, "error": {"code": "x", "message": 7}}).encode(),
            r"\(x\): x",
        ),
    ):
        with pytest.raises(AdapterExecutionError, match=message) as caught:
            transport._parse_runner_reply(stdout)
        assert caught.value.reason == "conversion"
    with pytest.raises(CapabilityUnavailable, match="prepared runner unavailable: no renderer"):
        transport._parse_runner_reply(
            json.dumps(
                {
                    "protocol": 1,
                    "ok": False,
                    "error": {"code": "renderer-unavailable", "message": "no renderer"},
                }
            ).encode()
        )
    # A failed conversion keeps the runner's code and message.
    with pytest.raises(
        AdapterExecutionError, match=r"\(conversion-failed\): fake conversion failed"
    ):
        transport._parse_runner_reply(
            json.dumps(
                {
                    "protocol": 1,
                    "ok": False,
                    "error": {"code": "conversion-failed", "message": "fake conversion failed"},
                }
            ).encode()
        )


def test_convert_with_runner_maps_process_failures(monkeypatch, tmp_path):
    request = runner_request_for(article_package())
    calls = stub_invocation(
        monkeypatch,
        stdout=json.dumps({"protocol": 1, "ok": True, "output": {"pdf": _b64(FAKE_PDF)}}).encode(),
    )
    assert transport._convert_with_runner("/python", request, {}) == FAKE_PDF
    ((python, argv, payload, timeout),) = calls
    assert python == "/python"
    assert argv == ("-m", "pyxsd_catalog.xhtml.runners.weasyprint")
    assert json.loads(payload) == request
    assert timeout == 60.0
    calls = stub_invocation(
        monkeypatch,
        stdout=json.dumps({"protocol": 1, "ok": True, "output": {"pdf": _b64(FAKE_PDF)}}).encode(),
    )
    transport._convert_with_runner("/python", request, {"runner_timeout_seconds": 5})
    assert calls[0][3] == 5

    # A request that cannot be encoded never starts the runner.
    calls = stub_invocation(monkeypatch)
    with pytest.raises(AdapterExecutionError, match="could not be encoded") as caught:
        transport._convert_with_runner("/python", {"input": object()}, {})
    assert caught.value.reason == "conversion"
    assert calls == []
    stub_invocation(monkeypatch, error=ProcessSpawnError("no interpreter"))
    with pytest.raises(CapabilityUnavailable, match="could not be started") as caught:
        transport._convert_with_runner("/python", request, {})
    assert caught.value.remediation.summary.startswith("Configure a prepared Python interpreter")
    stub_invocation(monkeypatch, error=LocalProcessError("killed"))
    with pytest.raises(AdapterExecutionError, match="did not complete: killed"):
        transport._convert_with_runner("/python", request, {})
    stub_invocation(monkeypatch, error=ValueError("bad timeout"))
    with pytest.raises(AdapterExecutionError, match="invalid prepared runner timeout budget"):
        transport._convert_with_runner("/python", request, {})
    stub_invocation(monkeypatch, returncode=3)
    with pytest.raises(AdapterExecutionError, match="exited with status 3"):
        transport._convert_with_runner("/python", request, {})
    stub_invocation(monkeypatch, returncode=1, stdout=b"ignored")
    with pytest.raises(AdapterExecutionError) as caught:
        transport._convert_with_runner("/python", request, {})
    assert "prepared runner exited with status 1" in str(caught.value)


def test_runner_transport_refuses_an_invalid_timeout_budget(monkeypatch, tmp_path):
    transform, _runs = build_transport("runner", monkeypatch, tmp_path)
    # A non-positive or non-finite timeout budget is refused before the run.
    with pytest.raises(AdapterExecutionError, match="invalid prepared runner timeout budget"):
        run(transform, article_package(), budgets={"runner_timeout_seconds": 0})


def test_runner_transport_reports_a_nonzero_exit(monkeypatch, tmp_path):
    transform, _runs = build_transport("runner", monkeypatch, tmp_path)
    stub_invocation(monkeypatch, returncode=2, stdout=b"")
    with pytest.raises(AdapterExecutionError, match="exited with status 2"):
        run(transform, article_package())


def test_invoke_runner_runs_under_bounded_local_limits(monkeypatch):
    seen = {}

    def run_local(spec, *, input, limits):
        seen.update(
            spec=spec,
            input=input,
            limits=limits,
            workspace_exists=spec.workspace.is_dir(),
            environment=dict(spec.environment),
        )
        return ProcessResult(0, b"{}", b"")

    monkeypatch.setattr(transport, "run_local", run_local)
    transport._invoke_runner("/python", ("-m", "x"), b"payload", 7.5)
    spec = seen["spec"]
    assert spec.executable == "/python"
    assert spec.argv == ("-m", "x")
    assert spec.enforcement == "prepared-python"
    assert seen["input"] == b"payload"
    assert seen["limits"].timeout_seconds == 7.5
    assert seen["limits"].max_stdout_bytes == transport._MAX_RUNNER_STDOUT_BYTES
    assert seen["limits"].max_stderr_bytes == transport._MAX_RUNNER_STDERR_BYTES
    # One private temporary workspace exists during the invocation only.
    assert seen["workspace_exists"] and not spec.workspace.exists()
    assert seen["environment"]["PYTHONPATH"] == str(transport._runner_package_root())
    assert seen["environment"]["PATH"] == os.defpath
