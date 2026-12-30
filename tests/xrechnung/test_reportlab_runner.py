"""Prepared-runner transport: the runner module, request shaping, error mapping.

Fake prepared interpreters cover the versioned stdin/stdout protocol,
transport selection, ``run_local`` integration, and error mapping with no
fallback, without ReportLab or a real second environment. The module ends
with the real prepared interpreter rendering a real ReportLab PDF.
"""

from __future__ import annotations

import base64
import importlib
import importlib.util
import io
import json
import os
import subprocess
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd.catalog import Catalog
from pyxsd.pipeline import (
    AdapterExecutionError,
    CapabilityUnavailable,
    FormatRef,
)
from pyxsd.pipeline.providers import ProviderExecutionContext
from pyxsd.providers import ProviderRegistry
from pyxsd.providers.local import ProcessSpawnError
from pyxsd_catalog.runners import _protocol as protocol
from pyxsd_catalog.ubl.projections import invoice_facts, selected_invoice_facts
from pyxsd_catalog.xrechnung import presentation
from pyxsd_catalog.xrechnung import runners as runners_package
from pyxsd_catalog.xrechnung.adapters import reportlab as rl
from pyxsd_catalog.xrechnung.runners import reportlab as runner
from xrechnung.conftest import REPORTLAB_UVX, assert_document_owned_pdf
from xrechnung.fakes import (
    ADAPTER_ID,
    CAPABILITY,
    CATALOG_PDF,
    PDF_FORMAT,
    PROBE_FAILURE_MODES,
    PROVIDER_ID,
    RUNNER_ERROR_SCENARIOS,
    RUNNER_MODULE,
    SupplierNameOverride,
    binding,
    bound_document,
    drop_reportlab,
    extended_schema,
    invoice_root,
    pdf_of,
    provider_context,
    record_stub,
    rich_root,
    run_transform,
    runner_context,
    runner_transform,
    ubl_document,
    write_fake_runner_root,
)


def reportlab_request(facts=None):
    return {
        "protocol": 1,
        "capability": CAPABILITY,
        "input": {"facts": {"id": "INV-42"} if facts is None else facts},
    }


# ---------------------------------------------------------------------------
# 1. The family runner module
# ---------------------------------------------------------------------------


def test_runner_module_shares_the_family_presentation():
    assert runner.CAPABILITY == CAPABILITY == rl._CAPABILITY
    assert rl._RUNNER_MODULE == runner.__name__ == RUNNER_MODULE
    assert runner.render_facts_pdf_bytes is presentation.render_facts_pdf_bytes
    assert runner._load_reportlab is presentation._load_reportlab
    assert runner.__all__ == ["CAPABILITY", "main", "probe", "render"]
    assert runners_package.__file__ is not None


def test_runner_render_uses_the_shared_facts_path(monkeypatch):
    seen = {}

    def fake_render(facts):
        seen["facts"] = facts
        return b"%PDF-fake-reportlab"

    monkeypatch.setattr(runner, "render_facts_pdf_bytes", fake_render)
    assert runner.render(reportlab_request()) == b"%PDF-fake-reportlab"
    assert seen["facts"] == {"id": "INV-42"}


@pytest.mark.parametrize(
    ("bad_request", "code"),
    [
        (["not", "a", "mapping"], "invalid-request"),
        ({"protocol": 1, "capability": "other.pdf", "input": {}}, "protocol-mismatch"),
        ({"protocol": 1, "capability": CAPABILITY}, "invalid-request"),
        (reportlab_request(facts=[]), "invalid-request"),
        (
            {"protocol": 1, "capability": CAPABILITY, "input": {"facts": None}},
            "invalid-request",
        ),
        ({"protocol": 1, "capability": CAPABILITY, "input": {}}, "invalid-request"),
    ],
)
def test_runner_render_rejects_bad_requests(monkeypatch, bad_request, code):
    monkeypatch.setattr(runner, "render_facts_pdf_bytes", lambda facts: b"%PDF")
    with pytest.raises(protocol.ProtocolError) as caught:
        runner.render(bad_request)
    assert str(caught.value) == code


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ImportError("no reportlab"), "renderer-unavailable"),
        (OSError("native library missing"), "renderer-unavailable"),
        (RuntimeError("layout exploded"), "conversion-failed"),
    ],
)
def test_runner_render_maps_renderer_errors(monkeypatch, error, code):
    def fail(facts):
        raise error

    monkeypatch.setattr(runner, "render_facts_pdf_bytes", fail)
    with pytest.raises(protocol.ProtocolError) as caught:
        runner.render(reportlab_request())
    assert str(caught.value) == code
    assert caught.value.__cause__ is error


def test_runner_render_passes_through_protocol_errors(monkeypatch):
    failure = protocol.ProtocolError("conversion-failed")

    def fail(facts):
        raise failure

    monkeypatch.setattr(runner, "render_facts_pdf_bytes", fail)
    with pytest.raises(protocol.ProtocolError) as caught:
        runner.render(reportlab_request())
    assert caught.value is failure


def test_runner_probe_reports_readiness_without_converting(monkeypatch):
    converted = []
    monkeypatch.setattr(runner, "_load_reportlab", lambda: SimpleNamespace())
    monkeypatch.setattr(runner, "render_facts_pdf_bytes", lambda facts: converted.append(facts))
    monkeypatch.setattr(runner, "version", lambda name: "4.5.1")
    assert runner.probe() == {
        "protocol": 1,
        "capability": CAPABILITY,
        "ready": True,
        "version": "4.5.1",
    }

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(runner, "version", missing)
    assert runner.probe() == {"protocol": 1, "capability": CAPABILITY, "ready": True}

    def unavailable():
        raise ImportError("no reportlab")

    monkeypatch.setattr(runner, "_load_reportlab", unavailable)
    assert runner.probe() == {"protocol": 1, "capability": CAPABILITY, "ready": False}

    # A blank observed version is dropped from the reply.
    monkeypatch.setattr(runner, "version", lambda name: " ")
    monkeypatch.setattr(runner, "_load_reportlab", lambda: SimpleNamespace())
    assert runner.probe() == {"protocol": 1, "capability": CAPABILITY, "ready": True}
    assert converted == []


def test_runner_modules_import_without_renderers():
    script = (
        "import sys\n"
        f"import {RUNNER_MODULE}, pyxsd_catalog.xhtml.runners.weasyprint\n"
        "print('weasyprint' in sys.modules, 'reportlab' in sys.modules)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False False"


# ---------------------------------------------------------------------------
# 2. Runner main() plumbing (stdin/stdout, error replies, exit codes)
# ---------------------------------------------------------------------------


class _BrokenStream:
    def write(self, data):
        raise OSError("stdout closed")


def _run_main(monkeypatch, argv, *, stdin_data=b"", broken_stdout=False):
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(stdin_data)))
    monkeypatch.setattr(
        sys, "stdout", SimpleNamespace(buffer=_BrokenStream() if broken_stdout else output)
    )
    code = runner.main(argv) if argv is not None else runner.main()
    return code, output.getvalue()


def test_runner_main_probe(monkeypatch):
    monkeypatch.setattr(
        runner, "probe", lambda: {"protocol": 1, "capability": CAPABILITY, "ready": True}
    )
    code, out = _run_main(monkeypatch, ["--probe"])
    assert code == 0
    assert json.loads(out) == {"capability": CAPABILITY, "protocol": 1, "ready": True}
    assert out.endswith(b"\n")


def test_runner_main_probe_unwritable_returns_two(monkeypatch):
    monkeypatch.setattr(runner, "probe", lambda: {"protocol": 1, "ready": True})
    code, _out = _run_main(monkeypatch, ["--probe"], broken_stdout=True)
    assert code == 2


def test_runner_main_conversion_success(monkeypatch):
    monkeypatch.setattr(runner, "render", lambda request: b"%PDF-main")
    request = {"protocol": 1, "capability": CAPABILITY, "input": {}}
    code, out = _run_main(monkeypatch, [], stdin_data=json.dumps(request).encode("utf-8"))
    assert code == 0
    reply = json.loads(out)
    assert reply["protocol"] == 1 and reply["ok"] is True
    assert base64.b64decode(reply["output"]["pdf"]) == b"%PDF-main"


def test_runner_main_protocol_error_reply(monkeypatch):
    monkeypatch.setattr(runner, "render", lambda request: b"%PDF")  # never reached
    code, out = _run_main(monkeypatch, [], stdin_data=b"garbage")
    assert code == 0
    reply = json.loads(out)
    assert reply["ok"] is False
    assert reply["error"]["code"] == "invalid-request"


def test_runner_main_render_protocol_error_reply(monkeypatch):
    def fail(request):
        raise protocol.ProtocolError("protocol-mismatch")

    monkeypatch.setattr(runner, "render", fail)
    request = {"protocol": 1, "capability": CAPABILITY, "input": {}}
    code, out = _run_main(monkeypatch, [], stdin_data=json.dumps(request).encode("utf-8"))
    assert code == 0
    assert json.loads(out)["error"]["code"] == "protocol-mismatch"


def test_runner_main_render_failure_is_conversion_failed(monkeypatch):
    def fail(request):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "render", fail)
    request = {"protocol": 1, "capability": CAPABILITY, "input": {}}
    code, out = _run_main(monkeypatch, [], stdin_data=json.dumps(request).encode("utf-8"))
    assert code == 0
    assert json.loads(out)["error"]["code"] == "conversion-failed"


@pytest.mark.parametrize("scenario", ["success", "protocol-error", "render-error", "unknown-args"])
def test_runner_main_unwritable_reply_returns_two(monkeypatch, scenario):
    request = {"protocol": 1, "capability": CAPABILITY, "input": {}}
    if scenario == "success":
        monkeypatch.setattr(runner, "render", lambda req: b"%PDF")
        argv, stdin_data = [], json.dumps(request).encode("utf-8")
    elif scenario == "protocol-error":
        argv, stdin_data = [], b"garbage"
    elif scenario == "render-error":

        def fail(req):
            raise protocol.ProtocolError("invalid-request")

        monkeypatch.setattr(runner, "render", fail)
        argv, stdin_data = [], json.dumps(request).encode("utf-8")
    else:
        argv, stdin_data = ["--bogus"], b""
    code, _out = _run_main(monkeypatch, argv, stdin_data=stdin_data, broken_stdout=True)
    assert code == 2


def test_runner_main_unknown_args_reply_without_reading_stdin(monkeypatch):
    called = []
    monkeypatch.setattr(runner, "render", lambda request: called.append(request))
    code, out = _run_main(monkeypatch, ["--bogus"])
    assert code == 0
    assert called == []
    assert json.loads(out)["error"]["code"] == "invalid-request"


def test_runner_main_default_argv_uses_sys_argv(monkeypatch):
    monkeypatch.setattr(
        runner, "probe", lambda: {"protocol": 1, "capability": CAPABILITY, "ready": False}
    )
    monkeypatch.setattr(sys, "argv", ["pyxsd_catalog.xrechnung.runners", "--probe"])
    code, out = _run_main(monkeypatch, None)
    assert code == 0
    assert json.loads(out)["ready"] is False


# ---------------------------------------------------------------------------
# 3. Prepared-runner transport
# ---------------------------------------------------------------------------


def test_runner_package_root_points_at_the_import_root():
    catalog = importlib.import_module("pyxsd_catalog")
    expected = Path(catalog.__file__).resolve().parents[1]
    assert rl._runner_package_root().resolve() == expected


def test_runner_environment_platform_keys(monkeypatch):
    monkeypatch.setattr(rl.sys, "platform", "linux")
    linux_env = rl._runner_environment()
    assert set(linux_env) == {"PYTHONPATH", "PYTHONUTF8", "PATH"}
    monkeypatch.setattr(rl.sys, "platform", "darwin")
    darwin_env = rl._runner_environment()
    assert darwin_env["DYLD_FALLBACK_LIBRARY_PATH"] == os.pathsep.join(
        ("/opt/homebrew/lib", "/usr/local/lib")
    )


def test_runner_transform_sends_exact_facts(monkeypatch, tmp_path):
    transform, record = runner_transform(monkeypatch, tmp_path)
    document = ubl_document()
    result = run_transform(
        transform, document, bindings={"ubl": binding(bound_document(invoice_root()))}
    )
    assert result.format == PDF_FORMAT
    assert base64.b64decode(result.xdm[0].lexical) == b"%PDF-1.7 fake runner"

    recorded = json.loads(record.read_text(encoding="utf-8"))
    assert recorded["argv"][0].endswith("pyxsd_catalog/xrechnung/runners/reportlab.py")
    request = recorded["request"]
    assert request["protocol"] == 1
    assert request["capability"] == CAPABILITY
    facts = request["input"]["facts"]
    assert facts == invoice_facts(bound_document(invoice_root()))
    assert facts["id"] == "INV-42"
    assert facts["totals"]["payable"] == "336.9"

    environment = recorded["environment"]
    runtime_keys = {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
    assert set(environment) - runtime_keys <= {
        "PYTHONPATH",
        "PYTHONUTF8",
        "PATH",
        "DYLD_FALLBACK_LIBRARY_PATH",
    }
    assert {"PYTHONPATH", "PYTHONUTF8", "PATH"} <= set(environment)
    assert environment["PYTHONPATH"] == str(tmp_path / "fake-src")
    assert environment["PYTHONUTF8"] == "1"
    assert environment["PATH"]
    if sys.platform == "darwin":
        assert environment["DYLD_FALLBACK_LIBRARY_PATH"] == os.pathsep.join(
            ("/opt/homebrew/lib", "/usr/local/lib")
        )
    else:
        assert "DYLD_FALLBACK_LIBRARY_PATH" not in environment


def test_runner_payload_carries_selected_facts_only(monkeypatch, tmp_path):
    transform, record = runner_transform(monkeypatch, tmp_path)
    overridden = bound_document(
        rich_root(), schema=extended_schema(SupplierNameOverride), root_type=SupplierNameOverride
    )
    result = run_transform(transform, ubl_document(), bindings={"ubl": binding(overridden)})
    assert base64.b64decode(result.xdm[0].lexical) == b"%PDF-1.7 fake runner"
    request = json.loads(record.read_text(encoding="utf-8"))["request"]
    assert set(request) == {"protocol", "capability", "input"}
    assert set(request["input"]) == {"facts"}
    facts = request["input"]["facts"]
    assert facts == selected_invoice_facts(overridden)
    assert facts["supplier"]["name"] == "Overridden Seller"

    def plain(value):
        assert type(value) in (str, int, float, bool, list, dict) or value is None
        if isinstance(value, dict):
            assert all(type(item) is str for item in value)
            for item in value.values():
                plain(item)
        elif isinstance(value, list):
            for item in value:
                plain(item)

    plain(facts)


def test_runner_transform_requires_binding_before_process(monkeypatch, tmp_path):
    transform, record = runner_transform(monkeypatch, tmp_path)
    with pytest.raises(AdapterExecutionError) as caught:
        run_transform(transform, ubl_document())
    assert caught.value.reason == "view"
    assert not record.exists()


@pytest.mark.parametrize(("mode", "fragment"), RUNNER_ERROR_SCENARIOS)
def test_runner_errors_map_without_fallback(monkeypatch, tmp_path, mode, fragment):
    transform, _record = runner_transform(monkeypatch, tmp_path, mode=mode)
    document = ubl_document()
    with pytest.raises(AdapterExecutionError) as caught:
        run_transform(
            transform, document, bindings={"ubl": binding(bound_document(invoice_root()))}
        )
    assert fragment in str(caught.value)
    assert caught.value.adapter_id == ADAPTER_ID


def test_runner_renderer_unavailable_reply_maps_to_capability(monkeypatch, tmp_path):
    transform, _record = runner_transform(monkeypatch, tmp_path, mode="error-renderer")
    with pytest.raises(CapabilityUnavailable) as caught:
        run_transform(
            transform,
            ubl_document(),
            bindings={"ubl": binding(bound_document(invoice_root()))},
        )
    assert "prepared runner unavailable: fake renderer missing" in str(caught.value)
    assert caught.value.capabilities == (CAPABILITY,)
    assert "Configure a prepared Python interpreter" in caught.value.remediation.summary


def test_runner_timeout_and_limit_map_without_fallback(monkeypatch, tmp_path):
    bindings = {"ubl": binding(bound_document(invoice_root()))}
    transform, _record = runner_transform(
        monkeypatch, tmp_path, mode="sleep", budgets={"runner_timeout_seconds": 0.3}
    )
    with pytest.raises(AdapterExecutionError, match="timeout") as caught:
        run_transform(transform, ubl_document(), bindings=bindings)
    assert caught.value.adapter_id == ADAPTER_ID

    transform, _record = runner_transform(monkeypatch, tmp_path, mode="flood")
    monkeypatch.setattr(rl, "_MAX_RUNNER_STDOUT_BYTES", 1024)
    with pytest.raises(AdapterExecutionError, match="stdout") as caught:
        run_transform(transform, ubl_document(), bindings=bindings)
    assert "stdout" in str(caught.value)


def test_runner_missing_interpreter_file_maps_to_unavailable(monkeypatch, tmp_path):
    root, _record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    context = ProviderExecutionContext(
        transport="runner", paths={"runner-python": "/nonexistent/pyxsd-runner-python"}
    )
    # Preparation succeeds (absolute path); invocation surfaces the spawn error.
    transform = rl.provider().transform(record_stub(), resources={}, context=context)
    with pytest.raises(CapabilityUnavailable) as caught:
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(invoice_root()))}
        )
    assert "could not be started" in str(caught.value)
    assert REPORTLAB_UVX in caught.value.remediation.summary


def test_runner_request_encoding_failure_maps_to_adapter_error(monkeypatch, tmp_path):
    transform, record = runner_transform(monkeypatch, tmp_path)

    def deny(stream, reply):
        raise protocol.ProtocolError("reply-too-large")

    monkeypatch.setattr(rl, "write_reply", deny)
    with pytest.raises(AdapterExecutionError, match="could not be encoded") as caught:
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(invoice_root()))}
        )
    assert isinstance(caught.value.__cause__, protocol.ProtocolError)
    assert not record.exists()


def test_runner_invalid_timeout_budget_maps_to_adapter_error(monkeypatch, tmp_path):
    transform, _record = runner_transform(
        monkeypatch, tmp_path, budgets={"runner_timeout_seconds": "soon"}
    )
    with pytest.raises(AdapterExecutionError, match="invalid prepared runner timeout"):
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(invoice_root()))}
        )


def test_runner_facts_failure_maps_to_adapter_error(monkeypatch, tmp_path):
    transform, record = runner_transform(monkeypatch, tmp_path)
    broken = bound_document(invoice_root())

    def explode(typed=False, _root=None):
        raise RuntimeError("facts exploded")

    broken.to_dict = explode  # type: ignore[method-assign]
    with pytest.raises(AdapterExecutionError, match="ReportLab runner could not render PDF"):
        run_transform(transform, ubl_document(), bindings={"ubl": binding(broken)})
    assert not record.exists()


@pytest.mark.parametrize(
    "target",
    [
        FormatRef("text/plain", representation="binary"),
        FormatRef("application/pdf", representation="xdm-document"),
    ],
    ids=["other-media-type", "other-representation"],
)
def test_transform_runner_rejects_non_pdf_target_before_any_process(monkeypatch, tmp_path, target):
    root, record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    context = ProviderExecutionContext(
        transport="runner",
        paths={"runner-python": sys.executable},
        output_format=target,
    )
    with pytest.raises(AdapterExecutionError, match="PDF output format") as caught:
        rl.provider().transform(record_stub(), resources={}, context=context)
    assert caught.value.reason == "shape"
    assert not record.exists()


def test_runner_transform_honours_target_and_action(monkeypatch, tmp_path):
    root, record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    transform = rl.provider().transform(
        record_stub(),
        resources={},
        context=ProviderExecutionContext(
            transport="runner", paths={"runner-python": sys.executable}, output_format=CATALOG_PDF
        ),
    )
    result = run_transform(
        transform,
        ubl_document(),
        bindings={"ubl": binding(bound_document(invoice_root()))},
        action_id="runner-render",
    )
    assert result.format is CATALOG_PDF
    assert result.provenance.action_id == "runner-render"
    assert transform.config_digest is None
    assert dict(transform.budgets) == {}
    assert record.exists()


def test_spawn_error_maps_to_unavailable(monkeypatch, tmp_path):
    transform, _record = runner_transform(monkeypatch, tmp_path)

    def spawn(python, argv, payload, timeout):
        raise ProcessSpawnError("spawn failed")

    monkeypatch.setattr(rl, "_invoke_runner", spawn)
    with pytest.raises(CapabilityUnavailable, match="could not be started: spawn failed"):
        run_transform(
            transform, ubl_document(), bindings={"ubl": binding(bound_document(invoice_root()))}
        )


# ---------------------------------------------------------------------------
# 4. Probe scoping with a configured prepared runner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("location", ["paths", "environment"])
def test_probe_available_via_configured_runner(monkeypatch, tmp_path, location):
    drop_reportlab(monkeypatch)
    monkeypatch.setattr(rl, "version", lambda name: "0-fake")
    root, _record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    provider = rl.provider()
    if location == "paths":
        context = provider_context(paths={"runner-python": sys.executable})
    else:
        context = provider_context(environment={"PYXSD_RUNNER_PYTHON": sys.executable})
    result = provider.probe(context)
    assert result.available
    assert result.capabilities == frozenset({CAPABILITY})
    assert result.observed_version
    assert result.remediation is None
    assert provider.supports_transport("runner", None, context) is True


def test_probe_available_via_runner_returns_registry_adapter(
    catalog: Catalog, monkeypatch, tmp_path
):
    drop_reportlab(monkeypatch)
    root, _record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    providers = ProviderRegistry(catalog=catalog)
    providers.configure(PROVIDER_ID, paths={"runner-python": sys.executable})
    probe = providers.probe(PROVIDER_ID)
    assert probe.available is True
    assert CAPABILITY in probe.capabilities
    # The registry hands the adapter to execution only when its probe reports
    # the capability available; a runner-only provider must pass that gate.
    _probe, _context, adapter = providers._execution_snapshot(PROVIDER_ID, CAPABILITY)
    assert adapter is not None
    assert type(adapter) is rl.ReportLabProvider


def test_probe_unavailable_when_runner_not_ready(monkeypatch, tmp_path):
    drop_reportlab(monkeypatch)
    root, _record = write_fake_runner_root(tmp_path, mode="probe-not-ready")
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    context = provider_context(paths={"runner-python": sys.executable})
    result = rl.provider().probe(context)
    assert result.available is False
    assert result.capabilities == frozenset()
    assert result.remediation is not None
    assert "pyxsd-catalog[reportlab]" in result.remediation.summary
    assert "ModuleNotFoundError" in result.details["error"]
    assert "reportlab" in result.details["error"]


@pytest.mark.parametrize("mode", PROBE_FAILURE_MODES)
def test_supports_transport_runner_probe_failures(monkeypatch, tmp_path, mode):
    root, _record = write_fake_runner_root(tmp_path, mode=mode)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    assert rl.provider().supports_transport("runner", None, runner_context()) is False


def test_supports_transport_runner_probe_timeout(monkeypatch, tmp_path):
    root, _record = write_fake_runner_root(tmp_path, mode="probe-sleep")
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    monkeypatch.setattr(rl, "_PROBE_TIMEOUT_SECONDS", 0.3)
    assert rl.provider().supports_transport("runner", None, runner_context()) is False


def test_supports_transport_runner_missing_interpreter(monkeypatch, tmp_path):
    root, _record = write_fake_runner_root(tmp_path)
    monkeypatch.setattr(rl, "_runner_package_root", lambda: root)
    context = runner_context(paths={"runner-python": "/nonexistent/pyxsd-runner-python"})
    assert rl.provider().supports_transport("runner", None, context) is False


# ---------------------------------------------------------------------------
# 5. Real prepared interpreter (no skip: the extra must be installed)
# ---------------------------------------------------------------------------


def test_real_prepared_runner_renders_with_reportlab():
    assert importlib.util.find_spec("reportlab") is not None, (
        "the prepared-runner proof needs ReportLab in the test environment; "
        "install pyxsd-catalog[reportlab] into it"
    )
    assert Path(sys.executable).is_absolute()
    transform = rl.ReportLabRunnerTransform(python=sys.executable)
    result = run_transform(
        transform,
        ubl_document(),
        bindings={"ubl": binding(bound_document(rich_root()))},
        action_id="real-runner",
    )
    pdf = pdf_of(result)
    assert len(pdf) > 1000
    # The prepared interpreter returns a PDF that owns only its information.
    text = assert_document_owned_pdf(pdf, "Invoice INV-42")
    assert "336.90 EUR" in text
    assert "Supplier GmbH" in text
    assert "Customer AG" in text
    assert result.format == PDF_FORMAT
    assert result.provenance.action_id == "real-runner"

    overridden = bound_document(
        rich_root(), schema=extended_schema(SupplierNameOverride), root_type=SupplierNameOverride
    )
    result = run_transform(
        transform, ubl_document(), bindings={"ubl": binding(overridden)}, action_id="real-runner"
    )
    text = assert_document_owned_pdf(pdf_of(result), "Invoice INV-42")
    assert "Overridden Seller" in text
    assert "Supplier GmbH" not in text
