"""Direct ordinary HTML recovery, report evidence, and missing-dependency guidance."""

from __future__ import annotations

import importlib
import importlib.metadata
import json
import socket
import subprocess
import sys
from types import SimpleNamespace
from urllib import request

import pytest

from pyxsd.pipeline import (
    AdapterContext,
    CapabilityUnavailable,
    DocumentProvenance,
    Occurrence,
    SourceRef,
)
from pyxsd.xdm import NodeKind, XdmDocument, as_xdm
from pyxsd_catalog.html import (
    HtmlImportIssue,
    HtmlImportReport,
    HtmlRecoveryUnavailable,
    recover_html,
)

XHTML_NS = "http://www.w3.org/1999/xhtml"


@pytest.fixture
def recovery_module():
    return importlib.import_module("pyxsd_catalog.html.recovery")


def _signature(node):
    return (
        node.kind.name,
        node.name,
        node.string_value,
        tuple((attribute.name, attribute.string_value) for attribute in node.attributes),
        tuple(_signature(child) for child in node.children),
    )


def _adapter_import(html: str, source: str = "page.html"):
    adapter_module = importlib.import_module("pyxsd_catalog.html.adapters.html5lib")
    (item,) = as_xdm(html)
    origin = DocumentProvenance(SourceRef(source))
    return adapter_module.HtmlImportAdapter().import_occurrence(
        Occurrence(item, "select", origin, 0, None, None), AdapterContext("import")
    )


def _malformed_html() -> str:
    return (
        '<!DOCTYPE html SYSTEM "https://example.test/doc.dtd">'
        '<html><head><meta charset="windows-1252">'
        "<style>p { color: red; background: url(https://example.test/bg.png) }</style>"
        "</head><body><div><p>caf\u00e9 one<p>two"
        '<img src="https://example.test/remote.png" alt="remote">'
        "<b>bold<i>italic</b>end"
        '<script>window.__executed = "never"; fetch("https://example.test/x")</script>'
        "</div></body></html>"
    )


def test_recover_html_matches_adapter_for_malformed_html(monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("HTML recovery must not access the network")

    monkeypatch.setattr(request, "urlopen", no_network)
    monkeypatch.setattr(socket, "socket", no_network)
    html = _malformed_html()

    document, report = recover_html(html, source_name="page.html")
    outcome = _adapter_import(html)

    assert isinstance(document, XdmDocument)
    assert document.source_name == "page.html"
    assert outcome.document.tree.source_name == "page.html"
    assert _signature(document.root_element) == _signature(outcome.document.tree.root_element)
    assert outcome.document.format.media_type == "text/html"

    assert type(report) is HtmlImportReport
    assert report == outcome.native
    assert report.encoding == "windows-1252"
    assert report.parser_version == importlib.metadata.version("html5lib")
    assert report.issues
    assert all(isinstance(issue, HtmlImportIssue) for issue in report.issues)
    assert all(issue.line is not None and issue.column is not None for issue in report.issues)
    assert any("adoption-agency" in issue.message for issue in report.issues)

    root = document.root_element
    assert root.name == f"{{{XHTML_NS}}}html"
    assert {
        node.namespace_uri for node in document.descendants if node.kind is NodeKind.ELEMENT
    } == {XHTML_NS}
    elements = {
        node.local_name: node for node in document.descendants if node.kind is NodeKind.ELEMENT
    }
    assert elements["style"].string_value.startswith("p { color: red")
    assert "https://example.test/bg.png" in elements["style"].string_value
    assert elements["script"].string_value == (
        'window.__executed = "never"; fetch("https://example.test/x")'
    )
    assert {attribute.name: attribute.string_value for attribute in elements["img"].attributes} == {
        "src": "https://example.test/remote.png",
        "alt": "remote",
    }


def test_recover_html_defaults_source_name_and_reports_encoding():
    document, report = recover_html(
        '<!DOCTYPE html><html><head><meta charset="windows-1252"></head>'
        "<body>caf\u00e9</body></html>"
    )

    assert document.source_name == "<string>"
    assert report.encoding == "windows-1252"
    assert "caf\u00e9" in document.string_value


def test_recover_html_sanitizes_xml_illegal_names_comments_and_characters():
    html = (
        "<p 1a=x>digits"
        "<a:b>colon tag</a:b>"
        '<span a:b=x a_b=y a_b_2=z title="a\x01b">control\x01\x0c'
        "<b>tail</b>end\x01tail</span>"
        "<!-- a -- b --><!--end--->"
    )

    document, report = recover_html(html, source_name="sanitized.html")

    elements = {
        node.local_name: node for node in document.descendants if node.kind is NodeKind.ELEMENT
    }
    paragraph = elements["p"]
    assert {attribute.name: attribute.string_value for attribute in paragraph.attributes} == {
        "_1a": "x"
    }
    assert "digits" in paragraph.string_value
    colon_tag = elements["a_b"]
    assert colon_tag.name == f"{{{XHTML_NS}}}a_b"
    assert colon_tag.string_value == "colon tag"
    span = elements["span"]
    assert {attribute.name: attribute.string_value for attribute in span.attributes} == {
        "a_b": "x",
        "a_b_2": "y",
        "a_b_2_2": "z",
        "title": "ab",
    }
    assert span.string_value == "controltailendtail"
    comments = [node.string_value for node in document.descendants if node.kind is NodeKind.COMMENT]
    assert comments
    assert all("--" not in comment and not comment.endswith("-") for comment in comments)
    assert any("unexpected-char-in-comment" in issue.message for issue in report.issues)


def test_report_snapshots_issue_inputs():
    issue = HtmlImportIssue("recovered", line=2, column=3)
    issues = [issue]
    report = HtmlImportReport("1.1", "utf-8", issues)
    issues.append(HtmlImportIssue("later"))
    assert report.issues == (issue,)
    assert issue.line == 2 and issue.column == 3
    assert HtmlImportIssue("no location") == HtmlImportIssue("no location", None, None)


def test_xml_name_sanitization_helpers(recovery_module):
    assert recovery_module._xml_tag("plain-name") == "plain-name"
    assert recovery_module._xml_tag("{urn:test}ok") == "{urn:test}ok"
    assert recovery_module._xml_tag("") == "_"
    assert recovery_module._xml_tag("1bad:name") == "_1bad_name"
    assert recovery_module._xml_tag("@x") == "_x"
    assert recovery_module._xml_tag("{urn:test}b@d") == "{urn:test}b_d"
    assert recovery_module._xml_text("ok\t\n\r") == "ok\t\n\r"
    assert recovery_module._xml_text("a\x01b\x0cc\ud800d\ufffee") == "abcde"
    assert recovery_module._comment_text("a--b-") == "a- -b- "
    assert recovery_module._unique_attribute({}, "a") == "a"
    assert recovery_module._unique_attribute({"a": "1", "a_2": "2"}, "a") == "a_3"


@pytest.mark.parametrize(
    "error",
    [
        ModuleNotFoundError("no module named html5lib", name="html5lib"),
        OSError("html5lib broken"),
    ],
)
def test_missing_html5lib_raises_direct_error_and_adapter_remediation(
    recovery_module, monkeypatch, error
):
    def blocked(name):
        assert name == "html5lib"
        raise error

    monkeypatch.setattr(recovery_module, "import_module", blocked)
    with pytest.raises(HtmlRecoveryUnavailable) as caught:
        recover_html("<p>blocked</p>")
    assert issubclass(HtmlRecoveryUnavailable, RuntimeError)
    assert "pyxsd-catalog[html5lib]" in str(caught.value)
    assert "install" in str(caught.value).lower()
    assert caught.value.__cause__ is error

    (item,) = as_xdm("<p>blocked</p>")
    origin = DocumentProvenance(SourceRef("page.html"))
    with pytest.raises(CapabilityUnavailable) as adapter_error:
        _import_adapter().import_occurrence(
            Occurrence(item, "select", origin, 0, None, None), AdapterContext("import")
        )
    assert adapter_error.value.code == "capability-unavailable"
    assert adapter_error.value.adapter_id == "import.html5.xdm"
    assert adapter_error.value.capabilities == ("parse.html5.xdm",)
    assert adapter_error.value.remediation is not None
    assert "pyxsd-catalog[html5lib]" in adapter_error.value.remediation.summary
    assert adapter_error.value.__cause__ is error


def _import_adapter():
    return importlib.import_module("pyxsd_catalog.html.adapters.html5lib").HtmlImportAdapter()


def test_recovery_rejects_html5lib_without_parser_interface(recovery_module, monkeypatch):
    monkeypatch.setattr(recovery_module, "import_module", lambda name: SimpleNamespace())
    with pytest.raises(HtmlRecoveryUnavailable) as caught:
        recover_html("<p>x</p>")
    assert isinstance(caught.value.__cause__, ImportError)
    assert "HTMLParser" in str(caught.value.__cause__)

    monkeypatch.setattr(
        recovery_module,
        "import_module",
        lambda name: SimpleNamespace(HTMLParser=lambda **kwargs: None),
    )
    with pytest.raises(HtmlRecoveryUnavailable) as caught:
        recover_html("<p>x</p>")
    assert isinstance(caught.value.__cause__, ImportError)
    assert "getTreeBuilder" in str(caught.value.__cause__)


def test_html_recovery_imports_without_loading_optional_dependencies(tmp_path):
    script = """
import json
import sys

from pyxsd_catalog.html import recover_html
from pyxsd_catalog.html import recovery

loaded = sorted(
    name
    for name in sys.modules
    if name.split(".")[0] in {"html5lib", "reportlab", "weasyprint"}
)
print(json.dumps({"loaded": loaded, "callable": callable(recover_html)}))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == {
        "loaded": [],
        "callable": True,
    }
