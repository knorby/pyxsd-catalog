"""Installed XRechnung family records, their provenance, and the clean break.

Runs against the installed ``pyxsd-catalog`` wheel through public catalog
interfaces only. Inspection performs no I/O beyond manifest reads: it fetches
no resource, imports no renderer, and probes no provider.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

import pyxsd_catalog
from pyxsd.catalog import (
    Catalog,
    CatalogCompatibilityError,
    CatalogDefinitionError,
    CatalogKind,
    FormulaRecord,
    ManifestReader,
    PackageLocator,
    ProfileRecord,
    ProviderRecord,
    RequirementRecord,
    ResourceRecord,
    SchemaRecord,
    TransformMode,
    TransformRecord,
    resolve_formula,
)
from xrechnung.conftest import (
    CSS_PATH,
    CSS_RESOURCE,
    CSS_SHA256,
    EN16931_ORIGIN,
    EN16931_RESOURCE,
    EN16931_SCHEMA,
    FORMULA,
    NAMESPACE,
    NS,
    PDF_FORMAT,
    PROFILE,
    REPORTLAB_PROVIDER,
    REPORTLAB_TRANSFORM,
    REPORTLAB_UVX,
    SAMPLE_ORIGIN,
    SAMPLE_RESOURCE,
    UBL_FORMAT_ID,
    UBL_RESOURCE,
    UBL_SCHEMA,
    XHTML_FORMAT,
    XHTML_PACKAGE_TRANSFORM,
    XHTML_RESOURCES_PROVIDER,
    XHTML_TRANSFORM,
    XRECHNUNG_ORIGIN,
    XRECHNUNG_RESOURCE,
    XRECHNUNG_SCHEMA,
    XSL_PATH,
    XSL_RESOURCE,
    XSL_SHA256,
    XSLT_PROVIDER,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = Path(pyxsd_catalog.__file__).resolve().parent
MANIFESTS = PACKAGE / "xrechnung" / "manifests"


def canonical(ref) -> str:
    return str(ref.to_id())


def test_tests_run_against_the_installed_catalog_distribution():
    assert PACKAGE.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_the_family_and_shared_graph_nodes(catalog: Catalog):
    assert "installed:pyxsd-catalog:pyxsd-catalog:xrechnung/validation" in catalog.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:xrechnung/publication" in catalog.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:xslt/provider" in catalog.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:xhtml/format" in catalog.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:xhtml/publication" in catalog.sources
    assert "installed:pyxsd-catalog:pyxsd-catalog:formats" in catalog.sources

    validation = ("xrechnung/validation", "xrechnung/manifests/validation.toml")
    publication = ("xrechnung/publication", "xrechnung/manifests/publication.toml")
    located = {}
    for ref in (
        EN16931_RESOURCE,
        XRECHNUNG_RESOURCE,
        SAMPLE_RESOURCE,
        EN16931_SCHEMA,
        XRECHNUNG_SCHEMA,
        PROFILE,
    ):
        located[ref] = validation
    for ref in (
        XSL_RESOURCE,
        CSS_RESOURCE,
        REPORTLAB_PROVIDER,
        REPORTLAB_TRANSFORM,
        XHTML_TRANSFORM,
        XHTML_PACKAGE_TRANSFORM,
        FORMULA,
        f"{NS}/requirement/reportlab-python@1",
        f"{NS}/requirement/reportlab-runner@1",
    ):
        located[ref] = publication
    for ref, location in (
        (UBL_SCHEMA, ("ubl/schema", "ubl/manifests/schema.toml")),
        (UBL_FORMAT_ID, ("ubl/schema", "ubl/manifests/schema.toml")),
        (XSLT_PROVIDER, ("xslt/provider", "xslt/manifests/provider.toml")),
        (str(XHTML_FORMAT.catalog_id), ("xhtml/format", "xhtml/manifests/format.toml")),
        (str(PDF_FORMAT.catalog_id), ("formats", "manifests/formats.toml")),
    ):
        located[ref] = location
    for ref, (manifest_id, path) in located.items():
        record = catalog.get(ref)
        assert record.namespace == NAMESPACE, ref
        assert record.provenance is not None, ref
        assert record.provenance.manifest_id == manifest_id, ref
        assert record.provenance.manifest_path == path, ref
        if manifest_id.startswith("xrechnung/"):
            assert record.provenance.manifest_revision == "2026-12-27", ref
        assert record.provenance.source_id == f"installed:pyxsd-catalog:pyxsd-catalog:{manifest_id}"
        assert record.provenance.distribution == "pyxsd-catalog"
        assert record.provenance.entry_point == "pyxsd-catalog"
        assert record.provenance.base_directory is None
        assert record.provenance.package == PackageLocator("pyxsd_catalog", "")
    for removed in (
        f"{NS}/requirement/ubl-invoice-xsd@1",
        f"{NS}/requirement/en16931-validation@1",
        f"{NS}/requirement/xrechnung-validation@1",
    ):
        with pytest.raises(KeyError):
            catalog.get(removed)
    for schema_id, resource_id in (
        (EN16931_SCHEMA, EN16931_RESOURCE),
        (XRECHNUNG_SCHEMA, XRECHNUNG_RESOURCE),
        (UBL_SCHEMA, UBL_RESOURCE),
    ):
        assert [str(item.id) for item in catalog.schema_source(schema_id).closure] == [resource_id]


@pytest.mark.parametrize(
    ("relative", "identity", "tables"),
    [
        (
            "xrechnung/manifests/validation.toml",
            "xrechnung/validation",
            {"profiles", "resources", "schemas"},
        ),
        (
            "xrechnung/manifests/publication.toml",
            "xrechnung/publication",
            {"formulas", "providers", "requirements", "resources", "transforms"},
        ),
        ("xslt/manifests/provider.toml", "xslt/provider", {"providers"}),
        ("xhtml/manifests/format.toml", "xhtml/format", {"formats"}),
        ("manifests/formats.toml", "formats", {"formats"}),
    ],
)
def test_family_manifests_are_version_1_with_logical_identities(relative, identity, tables):
    raw = tomllib.loads((PACKAGE / relative).read_text(encoding="utf-8"))
    assert raw["catalog_version"] == 1
    assert raw["manifest_id"] == identity
    assert raw["namespace"] == NAMESPACE
    expected_revision = (
        "2026-12-27"
        if identity in {"formats", "xrechnung/publication", "xrechnung/validation"}
        else "2026-12-26"
    )
    assert raw["manifest_revision"] == expected_revision
    assert set(raw) == {"catalog_version", "manifest_id", "namespace", "manifest_revision", *tables}
    assert not set(raw) & {"extensions", "aliases", "required_extensions", "implementations"}
    manifest = ManifestReader.read(
        (PACKAGE / relative).read_bytes(), source_id=f"package:pyxsd_catalog:{relative}"
    )
    assert manifest.manifest_id == identity
    assert manifest.namespace == NAMESPACE
    assert manifest.required_extensions == ()
    assert manifest.extension_data == {}
    assert manifest.aliases == {}
    assert manifest.extension_bindings is None
    assert manifest.records
    assert {record.id.kind.plural for record in manifest.records.values()} == tables


def test_upstream_validation_resources_keep_their_complete_pins(catalog: Catalog):
    expected = {
        EN16931_RESOURCE: (
            "validation-1.3.16",
            "EN 16931 UBL Schematron validation rules.",
            EN16931_ORIGIN,
            "bafada015efbc5248bf5e05ad2191e1d9833ef96e9dd5f4bce420a747342da85",
            2650024,
            "schematron/EN16931-UBL-validation.sch",
            "210bcd857ff342841e341b6e27ab9b0bb806e2a2ae4235451d57bc8ab541f75a",
            "EN 16931 UBL Schematron rules",
        ),
        XRECHNUNG_RESOURCE: (
            "2.6.0",
            "XRechnung UBL validation artefacts.",
            XRECHNUNG_ORIGIN,
            "ca5e07afd04e72cd283d581590ffff3a15f4aac9d2f40c993345d78e67ea22b4",
            66380,
            "schematron/ubl/XRechnung-UBL-validation.sch",
            "e143facbe9e6a39cc89d68de0576e81806f21a64830b102250c706a524f35ee6",
            "XRechnung UBL Schematron rules",
        ),
        SAMPLE_RESOURCE: (
            "v2026-08-31",
            "KoSIT XRechnung test suite sample invoice.",
            SAMPLE_ORIGIN,
            "f31ba403a93223c2862af695cf0150f0a229bfc5ab0aa41736cf972f9944b69b",
            5610899,
            "xrechnung-testsuite-2026-08-31/src/test/business-cases/standard/01.01a-INVOICE_ubl.xml",
            "74fb09c609d5fba15a8c543060998d3b92858f56a81fb5b0ed244d6794e498d1",
            "XRechnung test invoice",
        ),
    }
    for ref, pins in expected.items():
        record = catalog.get(ref)
        assert isinstance(record, ResourceRecord)
        (revision, description, url, sha256, size, entry, entry_sha256, role) = pins
        assert record.revision == revision
        assert record.description == description
        assert record.url == url
        assert record.path is None
        assert record.sha256 == sha256
        assert record.byte_size == size
        assert record.archive_entry == entry
        assert record.entry_sha256 == entry_sha256
        assert record.media_type == "application/zip"
        assert record.license == "Apache-2.0"
        assert record.role == role
    ubl = catalog.get(UBL_RESOURCE)
    assert isinstance(ubl, ResourceRecord)
    assert ubl.byte_size == 69739001


def test_embedded_presentation_assets_are_pinned_package_resources(catalog: Catalog):
    stylesheet = catalog.get(XSL_RESOURCE)
    assert isinstance(stylesheet, ResourceRecord)
    assert stylesheet.revision == "1"
    assert stylesheet.description == (
        "Catalog-authored UBL invoice to XHTML presentation stylesheet (component revision 1)."
    )
    assert stylesheet.url is None
    assert stylesheet.path == XSL_PATH
    assert stylesheet.sha256 == XSL_SHA256
    assert stylesheet.byte_size == 11563
    assert stylesheet.media_type == "application/xslt+xml"
    assert stylesheet.license == "Apache-2.0"
    assert stylesheet.role == "XHTML presentation stylesheet"
    assert stylesheet.archive_entry is None
    assert stylesheet.entry_sha256 is None

    css = catalog.get(CSS_RESOURCE)
    assert isinstance(css, ResourceRecord)
    assert css.revision == "1"
    assert css.description == (
        "Catalog-authored XRechnung invoice print stylesheet (component revision 1)."
    )
    assert css.url is None
    assert css.path == CSS_PATH
    assert css.sha256 == CSS_SHA256
    assert css.byte_size == 3074
    assert css.media_type == "text/css"
    assert css.license == "Apache-2.0"
    assert css.role == "Invoice print stylesheet"
    assert css.archive_entry is None

    assert (PACKAGE / XSL_PATH).is_file() and (PACKAGE / CSS_PATH).is_file()
    assert sorted(path.name for path in (PACKAGE / "xrechnung" / "assets").iterdir()) == [
        "invoice-xhtml.xsl",
        "invoice.css",
    ]


def test_schematron_schemas_declare_closure_and_acquisition(catalog: Catalog):
    for ref, resource, origins in (
        (
            EN16931_SCHEMA,
            EN16931_RESOURCE,
            ("https://github.com", "https://release-assets.githubusercontent.com"),
        ),
        (XRECHNUNG_SCHEMA, XRECHNUNG_RESOURCE, ("https://projekte.kosit.org",)),
    ):
        schema = catalog.get(ref)
        assert isinstance(schema, SchemaRecord)
        assert schema.revision == "1"
        assert schema.language == "schematron"
        assert canonical(schema.resource) == resource
        assert schema.closure is not None
        assert [canonical(item) for item in schema.closure] == [resource]
        assert schema.binding is None
        assert schema.resolver is None
        assert schema.extensions is None
        assert schema.namespaces == ()
        assert schema.engine_settings == {}
        assert schema.acquisition is not None
        assert schema.acquisition.origins == origins
        assert schema.acquisition.max_response_bytes == 83886080
    ubl = catalog.get(UBL_SCHEMA)
    assert isinstance(ubl, SchemaRecord)
    assert ubl.resolver is None
    assert canonical(ubl.resource) == UBL_RESOURCE


def test_profile_validates_binds_and_gates_the_invoice(catalog: Catalog):
    profile = catalog.get(PROFILE)
    assert isinstance(profile, ProfileRecord)
    assert profile.revision == "1"
    assert profile.description == "Validate an XRechnung UBL invoice and bind its typed model."
    assert canonical(profile.source_format) == UBL_FORMAT_ID
    assert [(action.id, action.kind) for action in profile.actions] == [
        ("ubl-xsd", "validate"),
        ("en16931", "validate"),
        ("xrechnung-rules", "validate"),
        ("ubl", "bind"),
        ("invoice-valid", "gate"),
    ]
    xsd, en16931, rules, bind, gate = profile.actions
    assert dict(xsd.values) == {"schema": "schema/ubl-invoice-2.3@1"}
    assert dict(en16931.values) == {
        "schema": "schema/en16931-ubl-1.3.16@1",
        "options": {"advisory_flags": True},
    }
    assert dict(rules.values) == {
        "schema": "schema/xrechnung-ubl-3.0.2@1",
        "options": {
            "advisory_flags": True,
            "limits": {"execution": {"max_annotations": 4194304}},
        },
    }
    assert dict(bind.values) == {"from": "ubl-xsd", "name": "ubl"}
    assert dict(gate.values) == {"require": ("ubl-xsd", "en16931", "xrechnung-rules")}
    assert profile.bindings == ("ubl",)
    assert profile.outputs == ()
    assert dict(profile.metadata) == {}


def test_provider_records(catalog: Catalog):
    reportlab = catalog.get(REPORTLAB_PROVIDER)
    assert isinstance(reportlab, ProviderRecord)
    assert reportlab.revision == "1"
    assert reportlab.description == "ReportLab PDF renderer for a validated, bound UBL invoice."
    assert reportlab.kind == "python"
    assert reportlab.distribution == "pyxsd-catalog"
    assert reportlab.entry_point == "xrechnung-reportlab"
    assert reportlab.capabilities == ("render.xrechnung.pdf",)
    assert reportlab.requirements == ()
    assert dict(reportlab.settings) == {}
    assert reportlab.remediation is None

    xslt = catalog.get(XSLT_PROVIDER)
    assert isinstance(xslt, ProviderRecord)
    assert xslt.revision == "builtin-1"
    assert xslt.kind == "python"
    assert xslt.distribution == "pyxsd"
    assert xslt.entry_point == "pyxsd.pipeline.xslt:XsltProvider"
    assert xslt.capabilities == ("transform.xslt",)


def test_atomic_edges_own_bindings_resources_guarantees_and_modes(catalog: Catalog):
    reportlab = catalog.get(REPORTLAB_TRANSFORM)
    assert isinstance(reportlab, TransformRecord)
    assert reportlab.revision == "1"
    assert canonical(reportlab.input) == UBL_FORMAT_ID
    assert canonical(reportlab.output) == str(PDF_FORMAT.catalog_id)
    assert canonical(reportlab.provider) == REPORTLAB_PROVIDER
    assert reportlab.capability == "render.xrechnung.pdf"
    assert reportlab.required_bindings == ("ubl",)
    assert dict(reportlab.settings) == {}
    assert dict(reportlab.resources) == {}
    assert reportlab.guarantees == ("valid-invoice", "preserves-lexical-values")
    assert [
        (mode.transport, [str(item.to_id()) for item in mode.requirements])
        for mode in reportlab.modes
    ] == [
        ("in-process", [f"{NS}/requirement/reportlab-python@1"]),
        ("runner", [f"{NS}/requirement/reportlab-runner@1"]),
    ]
    assert all(isinstance(mode, TransformMode) for mode in reportlab.modes)
    assert (reportlab.fidelity, reportlab.loss, reportlab.cost) == (None, None, None)

    xhtml = catalog.get(XHTML_TRANSFORM)
    assert isinstance(xhtml, TransformRecord)
    assert xhtml.revision == "1"
    assert canonical(xhtml.input) == UBL_FORMAT_ID
    assert canonical(xhtml.output) == str(XHTML_FORMAT.catalog_id)
    assert canonical(xhtml.provider) == XSLT_PROVIDER
    assert xhtml.capability == "transform.xslt"
    assert xhtml.required_bindings == ()
    assert dict(xhtml.settings) == {}
    assert {name: canonical(ref) for name, ref in xhtml.resources.items()} == {
        "stylesheet": XSL_RESOURCE
    }
    assert xhtml.guarantees == ("valid-invoice", "preserves-lexical-values")
    assert xhtml.modes == (TransformMode("in-process"),)

    # The family's own package composition edge uses the shared in-process
    # provider and names the embedded print stylesheet; the invoice route
    # through XHTML is discovered from these atomic edges, never authored.
    package = catalog.get(XHTML_PACKAGE_TRANSFORM)
    assert isinstance(package, TransformRecord)
    assert package.revision == "1"
    assert canonical(package.input) == str(XHTML_FORMAT.catalog_id)
    assert canonical(package.output) == "catalog:pyxsd-catalog/format/xhtml-package@1"
    assert canonical(package.provider) == XHTML_RESOURCES_PROVIDER
    assert package.capability == "compose.xhtml.resources"
    assert package.required_bindings == ()
    assert dict(package.settings) == {
        "document_uri": "invoice.xhtml",
        "stylesheet_uri": "styles/invoice.css",
    }
    assert {name: canonical(ref) for name, ref in package.resources.items()} == {
        "stylesheet": CSS_RESOURCE
    }
    assert package.guarantees == ()
    assert package.modes == (TransformMode("in-process"),)


def test_runtime_requirements_are_display_only_data(catalog: Catalog):
    expected = {
        "reportlab-python": (
            "python",
            "extra",
            {"distribution": "pyxsd-catalog", "extra": "reportlab"},
            "reportlab",
        ),
        "reportlab-runner": (
            "python",
            "runner",
            {
                "distribution": "pyxsd-catalog",
                "extra": "reportlab",
                "module": "pyxsd_catalog.xrechnung.runners.reportlab",
                "protocol": "1",
            },
            "reportlab",
        ),
    }
    for name, (layer, kind, requires, extra) in expected.items():
        record = catalog.get(f"{NS}/requirement/{name}@1")
        assert isinstance(record, RequirementRecord)
        assert record.revision == "1"
        assert (record.layer, record.kind) == (layer, kind)
        assert dict(record.requires) == requires
        assert record.setup["summary"] and isinstance(record.setup["summary"], str)
        assert record.setup.get("extra") == extra
        assert set(record.setup) <= {"summary", "extra", "uvx"}
    runner = catalog.get(f"{NS}/requirement/reportlab-runner@1")
    assert isinstance(runner, RequirementRecord)
    assert runner.setup["uvx"] == REPORTLAB_UVX
    assert "channels" not in runner.setup
    # Content resources are direct schema closures, not requirement records.
    for removed in (
        f"{NS}/requirement/ubl-invoice-xsd@1",
        f"{NS}/requirement/en16931-validation@1",
        f"{NS}/requirement/xrechnung-validation@1",
    ):
        with pytest.raises(KeyError):
            catalog.get(removed)
    for schema_id, resource_id in (
        (EN16931_SCHEMA, EN16931_RESOURCE),
        (XRECHNUNG_SCHEMA, XRECHNUNG_RESOURCE),
        (UBL_SCHEMA, UBL_RESOURCE),
    ):
        assert [str(item.id) for item in catalog.schema_source(schema_id).closure] == [resource_id]


def test_formula_is_a_goal_with_constraints_and_names_no_chain(catalog: Catalog):
    formula = catalog.get(FORMULA)
    assert isinstance(formula, FormulaRecord)
    assert formula.revision == "1"
    assert formula.description == "Render a validated XRechnung invoice to PDF."
    assert canonical(formula.input) == UBL_FORMAT_ID
    assert canonical(formula.output) == str(PDF_FORMAT.catalog_id)
    assert canonical(formula.profile) == PROFILE
    assert dict(formula.resources) == {}
    assert formula.required_bindings == ("ubl",)
    assert formula.guarantees == ("valid-invoice", "preserves-lexical-values")
    assert formula.requirements == ()
    assert set(formula.__dataclass_fields__) == {
        "_catalog_kind",
        "namespace",
        "name",
        "revision",
        "description",
        "provenance",
        "extension_data",
        "input",
        "output",
        "profile",
        "resources",
        "required_bindings",
        "guarantees",
        "preserves",
        "requirements",
    }

    resolved = resolve_formula(catalog, FORMULA)
    assert resolved.formula is formula
    assert resolved.profile is catalog.get(PROFILE)
    assert dict(resolved.resources) == {}
    assert dict(resolved.requirements) == {}
    assert {
        str(item.id)
        for item in catalog.schema_source(UBL_SCHEMA).closure
        + catalog.schema_source(EN16931_SCHEMA).closure
        + catalog.schema_source(XRECHNUNG_SCHEMA).closure
    } == {UBL_RESOURCE, EN16931_RESOURCE, XRECHNUNG_RESOURCE}
    assert not hasattr(resolved, "implementations")


def test_no_implementation_records_or_old_namespace_remain(catalog: Catalog):
    assert "implementation" not in {kind.value for kind in CatalogKind}
    assert not any("/implementation/" in str(record_id) for record_id in catalog.records)
    core_records = [
        record for record in catalog.records.values() if str(record.namespace) != NAMESPACE
    ]
    assert [str(record.id) for record in core_records] == ["catalog:pyxsd/provider/xslt@1"]
    assert "pyxsd.official" not in {str(record.namespace) for record in catalog.records.values()}


def test_old_xrechnung_files_and_flat_adapter_layout_are_absent():
    assert importlib.util.find_spec("pyxsd_catalog.xrechnung.schemas") is None
    assert importlib.util.find_spec("pyxsd_catalog.xrechnung.reportlab") is None
    assert importlib.util.find_spec("pyxsd_catalog.adapters") is None
    assert importlib.util.find_spec("pyxsd_catalog.runners.reportlab") is None
    assert importlib.util.find_spec("pyxsd_catalog.xrechnung.adapters.reportlab") is not None
    assert importlib.util.find_spec("pyxsd_catalog.xrechnung.runners.reportlab") is not None
    for name in ("schemas.py", "reportlab.py"):
        assert not (PACKAGE / "xrechnung" / name).exists()
    for name in ("xrechnung.toml", "profiles.toml"):
        assert not (PACKAGE / "manifests" / name).exists()
    for path in sorted((PACKAGE / "xrechnung").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "pyxsd.official" not in text, path.name
        assert "_schemas" not in text, path.name
        assert "compile_schema" not in text, path.name
        assert "xrechnung_reportlab" not in text, path.name
    assert not (ROOT / "components" / "xrechnung").exists()
    assert (ROOT / "examples" / "xrechnung" / "SOURCES.md").is_file()


def test_xrechnung_records_live_only_in_the_family_manifests():
    package = ROOT / "src" / "pyxsd_catalog"
    assert not (package / "manifests" / "__init__.py").exists()
    assert sorted(path.name for path in (package / "manifests").glob("*.toml")) == ["formats.toml"]
    headers = [
        (path, line)
        for path in sorted((*package.glob("*/manifests/*.toml"), *package.glob("manifests/*.toml")))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("[")
    ]
    assert headers
    for path, header in headers:
        if path.parent.parent.name == "xrechnung":
            continue
        for token in ("xrechnung", "reportlab", "en16931", "ubl-invoice-xhtml", "kosit"):
            assert token not in header, (path.name, header)
    # Only the family's own package edge names its embedded print stylesheet,
    # by canonical resource ID; no other family manifest references it.
    publication = (MANIFESTS / "publication.toml").read_text(encoding="utf-8")
    assert publication.count("resource/xrechnung-invoice-css@1") == 1
    assert not any(
        "resource/xrechnung-invoice-css@1" in path.read_text(encoding="utf-8")
        for path in sorted((*package.glob("*/manifests/*.toml"), *package.glob("manifests/*.toml")))
        if path.parent.parent.name != "xrechnung"
    )


def test_record_inspection_imports_no_adapter_or_renderer():
    forbidden = (
        "pyxsd_catalog.xrechnung",
        "pyxsd_catalog.adapters",
        "pyxsd_catalog.xhtml",
        "reportlab",
        "weasyprint",
        "html5lib",
    )
    code = textwrap.dedent(
        f"""
        import json, socket, sys
        from pyxsd.catalog import Catalog, resolve_formula
        from pyxsd import HttpClientTransport

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == p or fullname.startswith(p + ".") for p in {forbidden!r}):
                    raise AssertionError("forbidden import during inspection: " + fullname)
                return None

        sys.meta_path.insert(0, Blocker())

        def deny(*args, **kwargs):
            raise AssertionError("network access attempted during inspection")

        HttpClientTransport.fetch = deny
        socket.getaddrinfo = deny
        catalog = Catalog.discover()
        resolved = resolve_formula(catalog, {FORMULA!r})
        ids = sorted(
            str(r.id)
            for r in catalog.records.values()
            if r.provenance is not None and r.provenance.manifest_id.startswith("xrechnung/")
        )
        print(json.dumps({{
            "sources": [s for s in catalog.sources if "xrechnung" in s],
            "profile": str(resolved.profile.id),
            "requirements": sorted(str(key) for key in resolved.requirements),
            "resources": list(resolved.resources),
            "validation_resources": sorted(
                str(item.id)
                for schema_id in ({EN16931_SCHEMA!r}, {XRECHNUNG_SCHEMA!r}, {UBL_SCHEMA!r})
                for item in catalog.schema_source(schema_id).closure
            ),
            "ids": ids,
        }}))
        """
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=PACKAGE.parent,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["sources"] == [
        "installed:pyxsd-catalog:pyxsd-catalog:xrechnung/publication",
        "installed:pyxsd-catalog:pyxsd-catalog:xrechnung/validation",
    ]
    assert payload["profile"] == PROFILE
    assert payload["requirements"] == []
    assert payload["resources"] == []
    assert payload["validation_resources"] == sorted(
        [UBL_RESOURCE, EN16931_RESOURCE, XRECHNUNG_RESOURCE]
    )
    assert set(payload["ids"]) == {
        FORMULA,
        PROFILE,
        REPORTLAB_PROVIDER,
        REPORTLAB_TRANSFORM,
        XHTML_TRANSFORM,
        XHTML_PACKAGE_TRANSFORM,
        XSL_RESOURCE,
        CSS_RESOURCE,
        EN16931_RESOURCE,
        XRECHNUNG_RESOURCE,
        SAMPLE_RESOURCE,
        EN16931_SCHEMA,
        XRECHNUNG_SCHEMA,
        f"{NS}/requirement/reportlab-python@1",
        f"{NS}/requirement/reportlab-runner@1",
    }


@pytest.mark.parametrize("name", ["validation", "publication"])
def test_family_manifest_reader_rejects_authored_chains_and_old_envelopes(name):
    text = (MANIFESTS / f"{name}.toml").read_text(encoding="utf-8")
    source = text.encode()

    def revised(old, new):
        updated = text.replace(old, new)
        assert updated != text
        return updated.encode()

    with pytest.raises(CatalogDefinitionError, match="unknown root key 'implementations'"):
        ManifestReader.read(
            source + b'\n[implementations.xrechnung-reportlab]\nrevision = "1"\n',
            source_id=f"xrechnung/{name}",
        )
    with pytest.raises(CatalogCompatibilityError, match="supported version is 1"):
        ManifestReader.read(
            revised("catalog_version = 1", "catalog_version = 2"), source_id="catalog_version=2"
        )
    with pytest.raises(CatalogDefinitionError, match="'manifest_id' is required"):
        ManifestReader.read(
            revised('manifest_id = "xrechnung/', '# manifest_id = "xrechnung/'),
            source_id="manifest_id-missing",
        )
    with pytest.raises(CatalogDefinitionError, match="nonblank package-relative POSIX identity"):
        ManifestReader.read(
            revised('manifest_id = "xrechnung/', 'manifest_id = "../xrechnung/'),
            source_id="manifest_id-parent",
        )
