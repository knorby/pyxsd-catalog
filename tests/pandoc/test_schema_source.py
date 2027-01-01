"""Installed Pandoc XML AST grammar, operations, and extension inventory.

The Pandoc family pins the byte-exact upstream XML grammar, derives its
validation grammar in memory, and declares default extension selection and
embedded operations in version-1 manifests. These tests exercise those records
through public catalog interfaces only. Acquisition is explicit and verified;
derivation, compilation, and operation calls run offline without a Pandoc
executable on PATH.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pandoc.fixtures import (
    PANDOC_GRAMMAR_SHA256,
    PANDOC_GRAMMAR_SIZE,
    PANDOC_UPSTREAM_ENV,
    PANDOC_UPSTREAM_SHA256,
    PANDOC_UPSTREAM_SIZE,
    cached_pandoc_grammar,
    local_upstream_grammar,
    seed_pandoc_grammar,
)
from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import (
    Catalog,
    ExtensionGrant,
    FormatRecord,
    ManifestReader,
    ProviderRecord,
    RequirementRecord,
    ResourceCache,
    ResourceRecord,
    TransformRecord,
    VerifiedResourceStore,
)
from pyxsd.locations import IssueLocation, PathStep
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.relaxng import RelaxNGSchema
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import pandoc
from pyxsd_catalog.pandoc import ast as pandoc_ast

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"

NAMESPACE = "pyxsd-catalog"
NS = f"catalog:{NAMESPACE}"
RETIRED_RECORDS = (f"{NS}/schema/pandoc-xml@1", f"{NS}/resource/pandoc-xml-validation-rnc@2")
UPSTREAM_ID = f"{NS}/resource/pandoc-xml-rnc@3.8"
XML_FORMAT_ID = f"{NS}/format/pandoc-xml-ast@1"
JSON_FORMAT_ID = f"{NS}/format/pandoc-json-ast@1"
PROVIDER_ID = f"{NS}/provider/pandoc@1"
COLLECTION_KEY = f"{NAMESPACE}:pandoc@1"
ENTRY_NAME = "pandoc"
ENTRY_VALUE = "pyxsd_catalog.pandoc.extensions:pandoc_extensions"
OPERATION_ID = f"{COLLECTION_KEY}#operation:direct:api_version"
ROOT_PATH = "/Pandoc[1]"

XML_AST = b'<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>'
SYNTH_OPTIONAL_GRAMMAR = (
    b"start = element Pandoc { attribute api-version { text }?, "
    b"(element meta { empty }?), (element blocks { empty }?) }"
)
SYNTH_WRONG_ROOT_GRAMMAR = b"start = element Wrong { attribute api-version { text }? }"


def _seeded_store(cache_root: Path) -> tuple[Catalog, VerifiedResourceStore]:
    """A default catalog and a verified store holding the pinned upstream grammar."""
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(cache_root))
    seed_pandoc_grammar(catalog, store)
    return catalog, store


def _compile(
    catalog: Catalog,
    store: VerifiedResourceStore,
    *,
    extensions="declared",
    extension_policy=None,
) -> RelaxNGSchema:
    """Derive and compile the validation grammar with the selected extensions."""
    if extensions == "declared":
        extensions = catalog.extensions_for(XML_FORMAT_ID, extension_policy=extension_policy)
    validator = pandoc.PandocXmlValidator.from_upstream(
        cached_pandoc_grammar(catalog, store),
        extensions=extensions,
        extension_policy=extension_policy,
    )
    return validator.grammar


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_dns)


def _trusted_catalog(factory: object = None) -> Catalog:
    base = Catalog.discover()
    if factory is None:
        grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    else:
        grant = ExtensionGrant(base, COLLECTION_KEY, factory=factory)
    return Catalog.discover(extension_grants=(grant,))


def _xml_tree(payload: bytes = XML_AST) -> XdmDocument:
    return XdmDocument.parse(payload, source_name="source.xml")


def _error_detail(error: pytest.ExceptionInfo[pandoc.PandocAstError]) -> str:
    return str(error.value).split(": ", 1)[1]


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_upstream_grammar_requires_the_local_hook(monkeypatch):
    monkeypatch.delenv(PANDOC_UPSTREAM_ENV, raising=False)

    def fail_network(*args: object, **kwargs: object) -> object:
        raise AssertionError("the pinned upstream URL must not be fetched")

    monkeypatch.setattr(urllib.request, "urlopen", fail_network)
    with pytest.raises(AssertionError, match=PANDOC_UPSTREAM_ENV):
        local_upstream_grammar()


def test_derived_validation_grammar_is_byte_exact():
    upstream = local_upstream_grammar()
    assert (hashlib.sha256(upstream).hexdigest(), len(upstream)) == (
        PANDOC_UPSTREAM_SHA256,
        PANDOC_UPSTREAM_SIZE,
    )
    derived = pandoc_ast.derive_validation_grammar(upstream)
    # The digest and size of the validation grammar this package used to pin as
    # an external component: the derivation must reproduce it exactly.
    assert (hashlib.sha256(derived).hexdigest(), len(derived)) == (
        PANDOC_GRAMMAR_SHA256,
        PANDOC_GRAMMAR_SIZE,
    )
    assert upstream.count(b"attribute * { text }*") == 1
    assert b"attribute * { text }*" not in derived
    assert derived.count(b"attribute * - ") == 6
    assert [
        line for line in derived.splitlines() if line.startswith(b"attr_") and line.endswith(b"=")
    ] == [
        b"attr_Header =",
        b"attr_TableBody =",
        b"attr_Cell =",
        b"attr_Image =",
        b"attr_Link =",
    ]


def test_derivation_rejects_unrecognized_upstream_grammar():
    upstream = local_upstream_grammar()
    for broken, message in (
        (b"", "no line: expected the attlist_Header header"),
        (
            upstream.replace(b"  attribute * { text }*", b"  attribute * { string }*"),
            "shared attribute wildcard",
        ),
        (b"\xff\xfe\xfd", "not UTF-8 text"),
    ):
        with pytest.raises(pandoc.PandocAstError, match=message) as caught:
            pandoc_ast.derive_validation_grammar(broken)
        assert isinstance(caught.value, ValueError)
    with pytest.raises(TypeError, match="bytes"):
        pandoc_ast.derive_validation_grammar(upstream.decode("utf-8"))  # type: ignore[arg-type]


def test_derivation_rejects_missing_attlist_terminator():
    upstream = local_upstream_grammar()
    text = upstream.decode("utf-8")
    header = text.index("attlist_Header &=")
    attr = text.index("  attr\n", header)
    end = text.index("\n", attr + len("  attr")) + 1
    broken = (text[:attr] + text[end:]).encode("utf-8")
    assert broken != upstream
    with pytest.raises(pandoc.PandocAstError, match=r"line \d+: attlist_Header does not end"):
        pandoc_ast.derive_validation_grammar(broken)
    truncated = (
        b'attlist_Header &=\n  [ a:defaultValue = "1" ] attribute level { xsd:positiveInteger }?'
    )
    with pytest.raises(pandoc.PandocAstError, match=r"line 1: attlist_Header does not end"):
        pandoc_ast.derive_validation_grammar(truncated)


def test_derivation_rejects_namespace_without_separating_blank_line():
    upstream = local_upstream_grammar()
    marker = b'namespace a = "http://relaxng.org/ns/compatibility/annotations/1.0"'
    assert marker in upstream
    moved = upstream.replace(marker, b"", 1)
    anchor = b"\n\n\n\nPandoc = element"
    assert anchor in moved
    broken = moved.replace(anchor, b"\n" + marker + b"\nPandoc = element", 1)
    assert broken != upstream
    with pytest.raises(pandoc.PandocAstError, match="empty line before the namespace"):
        pandoc_ast.derive_validation_grammar(broken)


def test_installed_catalog_discovers_pandoc_xml_manifest_and_grammar():
    catalog = Catalog.discover()
    for manifest_id in ("pandoc/xml", "pandoc/conversion", "pandoc/operations"):
        assert f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}" in catalog.sources

    for retired in RETIRED_RECORDS:
        with pytest.raises(KeyError):
            catalog.get(retired)

    upstream = catalog.get(UPSTREAM_ID)
    assert isinstance(upstream, ResourceRecord)
    assert upstream.revision == "3.8"
    assert upstream.url == "https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc"
    assert upstream.path is None
    assert upstream.sha256 == "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
    assert upstream.byte_size == 8586
    assert upstream.media_type == "application/relax-ng-compact-syntax"
    assert upstream.license == "GPL-2.0-or-later"
    assert upstream.archive_entry is None and upstream.entry_sha256 is None

    xml_format = catalog.get(XML_FORMAT_ID)
    assert isinstance(xml_format, FormatRecord)
    assert xml_format.representation == "xdm-document"
    assert xml_format.media_type == "application/vnd.pandoc.ast+xml"
    assert xml_format.root_local_names == ("Pandoc",)
    assert xml_format.root_namespaces == ()
    assert xml_format.suggested_schemas == ()

    json_format = catalog.get(JSON_FORMAT_ID)
    assert isinstance(json_format, FormatRecord)
    assert json_format.representation == "xdm-map"
    assert json_format.media_type == "application/vnd.pandoc.ast+json"
    assert json_format.suggested_schemas == ()
    assert XML_FORMAT_ID != JSON_FORMAT_ID

    for relative, identity, tables in (
        (
            "pandoc/manifests/xml.toml",
            "pandoc/xml",
            {"formats", "resources"},
        ),
        (
            "pandoc/manifests/conversion.toml",
            "pandoc/conversion",
            {"formats", "formulas", "providers", "requirements", "transforms"},
        ),
        (
            "pandoc/manifests/operations.toml",
            "pandoc/operations",
            {"extensions"},
        ),
    ):
        raw = tomllib.loads((PACKAGE / relative).read_text(encoding="utf-8"))
        assert raw["catalog_version"] == 1
        assert raw["manifest_id"] == identity
        assert raw["namespace"] == NAMESPACE
        assert set(raw) == {
            "catalog_version",
            "manifest_id",
            "namespace",
            "manifest_revision",
            *tables,
        }
        assert not set(raw) & {"aliases", "implementations", "required_extensions"}
        manifest = ManifestReader.read(
            (PACKAGE / relative).read_bytes(),
            source_id=f"package:pyxsd_catalog:{relative}",
        )
        assert manifest.manifest_id == identity
        assert manifest.namespace == NAMESPACE
        assert manifest.manifest_revision == raw["manifest_revision"]
        assert manifest.required_extensions == ()
        assert manifest.aliases == {}
        if tables == {"extensions"}:
            assert manifest.extension_bindings is not None
            assert manifest.records == {}
        else:
            assert manifest.records
            assert {record.id.kind.plural for record in manifest.records.values()} == tables


def test_installed_catalog_declares_atomic_pandoc_edges_and_setup():
    catalog = Catalog.discover()
    provider = catalog.get(PROVIDER_ID)
    assert isinstance(provider, ProviderRecord)
    assert provider.kind == "python"
    assert provider.distribution == "pyxsd-catalog"
    assert provider.entry_point == "pandoc"
    assert provider.capabilities == ("transform.pandoc",)
    assert provider.revision == "1"

    pandoc_requirement = catalog.get(f"{NS}/requirement/pandoc@1")
    assert isinstance(pandoc_requirement, RequirementRecord)
    assert pandoc_requirement.layer == "non-python"
    assert pandoc_requirement.kind == "executable"
    assert pandoc_requirement.requires == {"executable": "pandoc", "version": ">=3"}
    assert "Install Pandoc 3" in pandoc_requirement.setup["summary"]
    assert dict(pandoc_requirement.setup["channels"]) == {
        "brew": "brew install pandoc",
        "apt": "apt-get install pandoc",
        "manual": "https://pandoc.org/installing.html",
    }
    assert "uvx" not in pandoc_requirement.setup

    xml_requirement = catalog.get(f"{NS}/requirement/pandoc-xml@1")
    assert isinstance(xml_requirement, RequirementRecord)
    assert xml_requirement.requires == {"executable": "pandoc", "version": ">=3.8"}
    summary = xml_requirement.setup["summary"]
    assert "Pandoc 3.8" in summary and "xml" in summary and "reader and writer" in summary
    assert dict(xml_requirement.setup["channels"]) == {
        "brew": "brew install pandoc",
        "apt": "apt-get install pandoc",
        "manual": "https://pandoc.org/installing.html",
    }

    # No PDF-engine requirement is shipped: no production Pandoc transform
    # advertises a PDF writer route that the bounded CLI cannot run, so no
    # official record exists for the engine such a route would need.
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/requirement/pandoc-pdf-engine@1")
    with pytest.raises(KeyError):
        catalog.get(f"{NS}/transform/pandoc-xml-ast-pdf@1")
    assert not any(
        isinstance(record, TransformRecord)
        and str(record.output.to_id()) == f"{NS}/format/pdf@1"
        and str(record.provider.to_id()) == PROVIDER_ID
        for record in catalog.records.values()
    )

    # Reader edges converge on the one XML AST node; writer edges diverge from it.
    expected_edges = {
        "markdown-pandoc-xml-ast": (
            "format/markdown@1",
            "format/pandoc-xml-ast@1",
            {"from": "markdown", "to": "xml"},
        ),
        "xhtml-pandoc-xml-ast": (
            "format/xhtml@1",
            "format/pandoc-xml-ast@1",
            {"from": "html", "to": "xml"},
        ),
        "docbook-pandoc-xml-ast": (
            "format/docbook@1",
            "format/pandoc-xml-ast@1",
            {"from": "docbook", "to": "xml"},
        ),
        "docx-pandoc-xml-ast": (
            "format/docx@1",
            "format/pandoc-xml-ast@1",
            {"from": "docx", "to": "xml"},
        ),
        "pandoc-xml-ast-docbook": (
            "format/pandoc-xml-ast@1",
            "format/docbook@1",
            {"from": "xml", "to": "docbook"},
        ),
        "pandoc-xml-ast-docx": (
            "format/pandoc-xml-ast@1",
            "format/docx@1",
            {"from": "xml", "to": "docx"},
        ),
        "pandoc-xml-ast-xhtml": (
            "format/pandoc-xml-ast@1",
            "format/xhtml@1",
            {"from": "xml", "to": "html", "standalone": True},
        ),
        "pandoc-xml-ast-latex": (
            "format/pandoc-xml-ast@1",
            "format/latex@1",
            {"from": "xml", "to": "latex"},
        ),
        "pandoc-xml-ast-pandoc-json-ast": (
            "format/pandoc-xml-ast@1",
            "format/pandoc-json-ast@1",
            {"from": "xml", "to": "json"},
        ),
        "pandoc-json-ast-pandoc-xml-ast": (
            "format/pandoc-json-ast@1",
            "format/pandoc-xml-ast@1",
            {"from": "json", "to": "xml"},
        ),
        "markdown-pandoc-json-ast": (
            "format/markdown@1",
            "format/pandoc-json-ast@1",
            {"from": "markdown", "to": "json"},
        ),
        "pandoc-json-ast-xhtml": (
            "format/pandoc-json-ast@1",
            "format/xhtml@1",
            {"from": "json", "to": "html", "standalone": True},
        ),
    }
    for name, (source, target, settings) in expected_edges.items():
        transform = catalog.get(f"{NS}/transform/{name}@1")
        assert isinstance(transform, TransformRecord)
        assert str(transform.input.to_id()) == f"{NS}/{source}"
        assert str(transform.output.to_id()) == f"{NS}/{target}"
        assert str(transform.provider.to_id()) == PROVIDER_ID
        assert transform.capability == "transform.pandoc"
        assert dict(transform.settings) == settings
        assert "schema" not in transform.settings
        assert len(transform.modes) == 1
        mode = transform.modes[0]
        assert mode.transport == "cli"
        if name in {"markdown-pandoc-json-ast", "pandoc-json-ast-xhtml"}:
            assert [str(ref.to_id()) for ref in mode.requirements] == [f"{NS}/requirement/pandoc@1"]
            assert dict(transform.resources) == {}
        else:
            assert [str(ref.to_id()) for ref in mode.requirements] == [
                f"{NS}/requirement/pandoc-xml@1"
            ]
            assert list(transform.resources) == ["schema"]
            assert [str(ref.to_id()) for ref in transform.resources.values()] == [UPSTREAM_ID]

    for name, source, target in (
        ("docx", "format/docx@1", "binary"),
        ("docbook", "format/docbook@1", "xdm-document"),
        ("latex", "format/latex@1", "xdm-sequence"),
        ("markdown", "format/markdown@1", "xdm-sequence"),
    ):
        record = catalog.get(f"{NS}/{source}")
        assert isinstance(record, FormatRecord)
        assert record.representation == target, name

    formula = catalog.get(f"{NS}/formula/xhtml-docx@1")
    assert str(formula.input.to_id()) == f"{NS}/format/xhtml@1"
    assert str(formula.output.to_id()) == f"{NS}/format/docx@1"
    assert formula.profile is None
    assert dict(formula.resources) == {}
    assert formula.requirements == ()
    assert formula.guarantees == ()


def test_pandoc_schema_wrappers_and_old_flat_manifests_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.pandoc.schemas") is None
    assert importlib.util.find_spec("pyxsd_catalog.adapters") is None
    assert not hasattr(pandoc, "compile_schema")
    assert not hasattr(pandoc, "fetch_schema")
    root = PACKAGE / "pandoc"
    assert not (root / "schemas.py").exists()
    manifests_root = PACKAGE / "manifests"
    for old in ("pandoc.toml", "pandoc-xml.toml", "pandoc-extensions.toml"):
        assert not (manifests_root / old).exists(), old
    assert importlib.util.find_spec("pyxsd_catalog.pandoc.adapters") is not None


def test_offline_derivation_operations_and_default_extensions(tmp_path, monkeypatch):
    catalog, store = _seeded_store(tmp_path / "cache")

    schema = _compile(Catalog.discover(), store)
    assert isinstance(schema, RelaxNGSchema)
    schema.require_valid()
    grammar_doc = schema.parse(BytesIO(XML_AST))
    assert grammar_doc.is_valid and grammar_doc.report.error_count == 0
    assert not hasattr(grammar_doc.root, "api_version")
    assert describe_operations(grammar_doc).operations == ()

    operations_off = ExtensionPolicy(operations="off", extension_validation="off")
    off = _compile(catalog, store, extension_policy=operations_off)
    off_doc = off.parse(BytesIO(XML_AST))
    assert off_doc.validation.status == "disabled"
    assert describe_operations(off_doc).operations == ()
    with pytest.raises(ValueError):
        call_operation(off_doc, OPERATION_ID, {}, selection=ROOT_PATH)

    granted = _trusted_catalog()
    declared = _compile(granted, store)
    declared_doc = declared.parse(BytesIO(XML_AST))
    assert declared_doc.root.api_version() == "1.23"
    assert [spec.operation_id for spec in describe_operations(declared_doc).operations] == [
        OPERATION_ID
    ]
    ok = call_operation(declared_doc, OPERATION_ID, {}, selection=ROOT_PATH).items[0]
    assert (ok.value, ok.error) == ("1.23", None)
    matched = call_operation(
        declared_doc, OPERATION_ID, {"expected": "1.23"}, selection=ROOT_PATH
    ).items[0]
    assert (matched.value, matched.error) == ("1.23", None)
    failed = call_operation(
        declared_doc, OPERATION_ID, {"expected": "9.9"}, selection=ROOT_PATH
    ).items[0]
    assert failed.value is None and failed.error is not None

    declared_off = _compile(granted, store, extension_policy="off")
    off_doc = declared_off.parse(BytesIO(XML_AST))
    assert off_doc.validation.status == "disabled"
    assert not hasattr(off_doc.root, "api_version")

    # Derivation, compilation, and operation calls never materialize a sandbox.
    def deny_materialize(*args, **kwargs):
        raise AssertionError("archive materialization attempted")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_materialize)
    again = _compile(granted, store)
    assert again.parse(BytesIO(XML_AST)).root.api_version() == "1.23"


def test_api_version_operations_preserve_lexical_rules_and_private_overrides(tmp_path):
    catalog, store = _seeded_store(tmp_path / "cache")
    granted = _trusted_catalog()
    schema = _compile(granted, store)
    schema.require_valid()
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.is_valid and doc.report.error_count == 0
    root = doc.root
    assert root.attribute_lexical("api-version") == "1,23"
    assert root.api_version() == "1.23"
    assert root.api_version("1.23") == "1.23"
    assert root.attribute_lexical("api-version") == "1,23"
    with pytest.raises(pandoc.PandocAstError, match=r"1\.23.*2\.0"):
        root.api_version("2.0")

    validator = pandoc.PandocXmlValidator.from_upstream(
        cached_pandoc_grammar(catalog, store), schema_id=UPSTREAM_ID
    )
    assert validator.validate(_xml_tree()) == ("1,23", "1.23")
    assert validator.validate(_xml_tree(), "1.23") == ("1,23", "1.23")
    with pytest.raises(pandoc.PandocAstError) as method_mismatch:
        root.api_version("2.0")
    with pytest.raises(pandoc.PandocAstError) as validator_mismatch:
        validator.validate(_xml_tree(), "2.0")
    assert _error_detail(method_mismatch) == _error_detail(validator_mismatch)

    for malformed in ("invalid", "1,,23", "01,23", "1.23", "1,", ""):
        payload = XML_AST.replace(b"1,23", malformed.encode())
        bad_doc = schema.parse(BytesIO(payload))
        assert bad_doc.is_valid
        with pytest.raises(pandoc.PandocAstError, match="invalid api-version"):
            bad_doc.root.api_version()
        with pytest.raises(pandoc.PandocAstError, match="invalid api-version"):
            validator.validate(_xml_tree(payload))

    missing_payload = b"<Pandoc><meta/><blocks/></Pandoc>"
    assert not schema.parse(BytesIO(missing_payload)).is_valid
    with pytest.raises(pandoc.PandocAstError, match="expected attribute api-version"):
        validator.validate(_xml_tree(missing_payload))

    optional_schema = compile_relaxng(
        BytesIO(SYNTH_OPTIONAL_GRAMMAR), syntax="compact", extensions=pandoc.pandoc_extensions()
    )
    optional_missing = optional_schema.parse(BytesIO(missing_payload))
    assert optional_missing.is_valid
    with pytest.raises(pandoc.PandocAstError, match="is missing its required api-version"):
        optional_missing.root.api_version()

    for wrong in (
        b'<Wrong api-version="1,23"><meta/><blocks/></Wrong>',
        b'<Pandoc xmlns="urn:wrong" api-version="1,23"><meta/><blocks/></Pandoc>',
    ):
        with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
            validator.validate(_xml_tree(wrong))
        assert not schema.parse(BytesIO(wrong)).is_valid

    wrong_builder = Extensions()
    wrong_builder.for_element("Wrong", mixin=pandoc.PandocMixin)
    wrong_schema = compile_relaxng(
        BytesIO(SYNTH_WRONG_ROOT_GRAMMAR), syntax="compact", extensions=wrong_builder
    )
    wrong_bound = wrong_schema.parse(BytesIO(b'<Wrong api-version="1,23"/>'))
    with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
        wrong_bound.root.api_version()

    class _PrivateRoot(pandoc.PandocMixin):
        __slots__ = ()

        @operation
        def api_version(self, expected: str | None = None) -> str:
            """Return private prefixed version.

            :param expected: Optional expected version.
            :returns: Private prefixed version.
            :example: api_version()
            """
            return "private-" + super().api_version(expected)

    private = pandoc.pandoc_extensions()
    private.for_element("Pandoc", mixin=_PrivateRoot)
    private_schema = _compile(granted, store, extensions=private)
    assert private_schema.parse(BytesIO(XML_AST)).root.api_version() == "private-1.23"
    assert schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"

    class _PlainOverride(pandoc.PandocMixin):
        __slots__ = ()

        def api_version(self, expected: str | None = None) -> str:
            return "plain"

    hiding = pandoc.pandoc_extensions()
    hiding.for_element("Pandoc", mixin=_PlainOverride)
    hiding_schema = _compile(granted, store, extensions=hiding)
    hidden_doc = hiding_schema.parse(BytesIO(XML_AST))
    assert hidden_doc.root.api_version() == "plain"
    assert describe_operations(hidden_doc).operations == ()
    assert pandoc.PandocMixin.__dict__["__slots__"] == ()
    assert "__init__" not in pandoc.PandocMixin.__dict__


def test_api_version_location_fallback_and_root_branches():
    class _Dummy(pandoc.PandocMixin):
        def __init__(self, location, raw):
            self._location = location
            self._raw = raw

        @property
        def source_location(self):
            return self._location

        def attribute_lexical(self, name):
            assert name == "api-version"
            return self._raw

    assert _Dummy(None, "1,2").api_version() == "1.2"
    empty_path = IssueLocation(source="doc.xml", path=(), attribute=None, span=None)
    assert _Dummy(empty_path, "1,2").api_version() == "1.2"

    span_loc = SimpleNamespace(
        source="doc.xml",
        path=(PathStep(name="Pandoc", index=1),),
        span=SimpleNamespace(start=7),
    )
    with pytest.raises(
        pandoc.PandocAstError, match=r"doc\.xml/Pandoc\[1\]/@api-version \(byte 7\)"
    ):
        _Dummy(span_loc, "bad").api_version()
    with pytest.raises(pandoc.PandocAstError, match="missing its required api-version"):
        _Dummy(None, None).api_version()

    xdm_doc = XdmDocument.parse(XML_AST, source_name="doc.xml")
    root_node_loc = xdm_doc.root_element.source_location()
    assert root_node_loc is not None
    stub_tree = SimpleNamespace(
        source_index=SimpleNamespace(source="doc.xml", span=lambda path: None)
    )
    assert pandoc_ast._xml_location(stub_tree, root_node_loc) == "doc.xml/Pandoc[1]"
    attr_loc = root_node_loc.__class__(
        source=root_node_loc.source,
        path=root_node_loc.path,
        attribute="api-version",
        span=root_node_loc.span,
    )
    assert pandoc_ast._xml_location(xdm_doc, attr_loc).endswith("/@api-version (byte 0)")
    assert pandoc_ast._lexical_xml_location(None, attribute="api-version") == "/@api-version"
    sourced = root_node_loc.__class__(
        source="named.xml",
        path=root_node_loc.path,
        attribute=None,
        span=root_node_loc.span,
    )
    assert pandoc_ast._lexical_xml_location(sourced) == "named.xml/Pandoc[1]"


def test_extension_builder_inventory_script_and_entry_point_trust(tmp_path):
    first = pandoc.pandoc_extensions()
    second = pandoc.pandoc_extensions()
    assert type(first) is Extensions and first is not second
    snapshot = first.snapshot("rng")
    assert all(origin == (COLLECTION_KEY.rsplit("@", 1)[0], "1") for origin in snapshot._origins)
    described = first.describe()
    assert [spec.name for spec in described.operations] == ["api_version"]
    assert described.rules == ()
    assert described.operations[0].selector.kind == "for_element"
    assert described.operations[0].selector.arguments == ("Pandoc", None)
    assert manifest_inventory(PACKAGE) == tomllib.loads(described.to_manifest())

    raw_manifest = tomllib.loads(
        (PACKAGE / "pandoc" / "manifests" / "operations.toml").read_text(encoding="utf-8")
    )
    bindings = raw_manifest["extensions"]["pyxsd.bindings.v1"]
    (collection,) = bindings["collections"]
    assert collection["name"] == "pandoc"
    assert collection["revision"] == "1"
    assert collection["target"] == "format/pandoc-xml-ast@1"
    assert collection["binding"] == "xml"
    assert collection["supplier"] == "pyxsd-catalog"
    assert collection["entry_point"] == ENTRY_NAME
    assert collection["implementation_revision"] == "1"
    assert bindings["defaults"] == [{"target": "format/pandoc-xml-ast@1", "keys": [COLLECTION_KEY]}]

    catalog = Catalog.discover()
    assert catalog.extension_index.defaults_for(catalog.get(XML_FORMAT_ID).id) == (COLLECTION_KEY,)

    manifest = PACKAGE / "pandoc" / "manifests" / "operations.toml"
    text = manifest.read_text(encoding="utf-8")
    lines = text.splitlines()
    begin = "# BEGIN GENERATED EXTENSION INVENTORY"
    end = "# END GENERATED EXTENSION INVENTORY"
    assert lines.count(begin) == 1 and lines.count(end) == 1
    check = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--check", str(manifest)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert check.returncode == 0, check.stderr + check.stdout

    perturbed = tmp_path / "operations.toml"
    header = lines[lines.index(begin) + 1]
    assert header == '[extensions."pyxsd.bindings.v1".collections.inventory]'
    perturbed.write_text(
        text.replace(header + "\n", header + '\nname = "tampered"\n', 1), encoding="utf-8"
    )
    before = perturbed.read_bytes()
    drift = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--check", str(perturbed)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert drift.returncode == 1
    assert str(perturbed) in drift.stderr
    assert perturbed.read_bytes() == before
    repair = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), str(perturbed)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert repair.returncode == 0, repair.stderr
    assert perturbed.read_text(encoding="utf-8") == text

    points = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.bindings")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    by_name = {point.name: point for point in points}
    assert by_name[ENTRY_NAME].value == ENTRY_VALUE
    assert by_name[ENTRY_NAME].load() is pandoc.pandoc_extensions

    providers = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.providers")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    provider_points = {point.name: point for point in providers}
    assert provider_points["pandoc"].value == "pyxsd_catalog.pandoc.adapters:provider"
    assert provider_points["pandoc"].load() is pandoc_provider()

    ungranted = Catalog.discover()
    methods = ungranted.methods_for(XML_FORMAT_ID)
    assert [spec.name for spec in methods.operations] == ["api_version"]
    assert ungranted.methods_for(XML_FORMAT_ID, extension_policy="off").operations == ()
    claims = ungranted.extension_selection(XML_FORMAT_ID)
    assert claims.claims and all(
        claim.advertised and not claim.authorized for claim in claims.claims
    )
    granted = _trusted_catalog(pandoc.pandoc_extensions)
    builder = granted.extensions_for(XML_FORMAT_ID)
    assert builder.describe().to_manifest() == pandoc.pandoc_extensions().describe().to_manifest()
    assert granted.extension_index.defaults_for(XML_FORMAT_ID) == (COLLECTION_KEY,)

    catalog, store = _seeded_store(tmp_path / "cache")
    schema = _compile(granted, store)
    assert schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"


def manifest_inventory(package: Path) -> dict[str, object]:
    raw = tomllib.loads((package / "pandoc" / "manifests" / "operations.toml").read_text("utf-8"))
    return raw["extensions"]["pyxsd.bindings.v1"]["collections"][0]["inventory"]


def pandoc_provider():
    from pyxsd_catalog.pandoc.adapters import provider

    return provider


def test_metadata_discovery_never_imports_pandoc_modules(tmp_path):
    code = r"""
import json
import sys
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, ExtensionGrant

forbidden = ("pyxsd_catalog.pandoc",)

class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == p or fullname.startswith(p + ".") for p in forbidden):
            raise AssertionError(f"forbidden import during metadata: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())
HttpClientTransport.fetch = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
import socket
socket.getaddrinfo = lambda *a, **k: (_ for _ in ()).throw(AssertionError("dns"))
socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError("connect"))

ref = "catalog:pyxsd-catalog/format/pandoc-xml-ast@1"
catalog = Catalog.discover()
methods = catalog.methods_for(ref)
off = catalog.methods_for(ref, extension_policy="off")
assert len(methods.operations) == 1 and not methods.rules
assert off.operations == () and off.rules == ()
grant = ExtensionGrant(
    catalog,
    "pyxsd-catalog:pandoc@1",
    entry_point_value="pyxsd_catalog.pandoc.extensions:pandoc_extensions",
)
granted = Catalog.discover(extension_grants=(grant,))
selection = granted.extension_selection(ref)
assert selection.collections and "pyxsd_catalog.pandoc" not in sys.modules
print(json.dumps({"ok": True}))
"""
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "TMPDIR": str(tmp_path),
    }
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {"ok": True}


def test_helper_and_method_run_with_pandoc_executable_absent(tmp_path, monkeypatch):
    _catalog, store = _seeded_store(tmp_path / "cache")
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert shutil.which("pandoc") is None

    def deny_process(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess spawned while calling api_version")

    monkeypatch.setattr(subprocess, "Popen", deny_process)
    schema = _compile(_trusted_catalog(), store)
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.root.api_version() == "1.23"
    assert doc.root.attribute_lexical("api-version") == "1,23"
