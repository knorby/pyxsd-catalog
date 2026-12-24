"""UBL Invoice 2.3 extension collection, schema defaults and lexical contracts."""

from __future__ import annotations

import hashlib
import inspect
import json
import subprocess
import sys
import tomllib
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import Catalog, CatalogCompatibilityError, ExtensionGrant, ManifestReader
from pyxsd.operations import LexicalValue
from pyxsd_catalog import ubl
from pyxsd_catalog.ubl.invoice import InvoiceMixin

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
UBL_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
INVOICE_TYPE = f"{{{UBL_NS}}}InvoiceType"
SCHEMA_REF = "catalog:pyxsd.official/schema/ubl-invoice-2.3@1"
COLLECTION_KEY = "pyxsd.official:ubl@1"
ENTRY_VALUE = "pyxsd_catalog.ubl.extensions:ubl_extensions"

ROOT = Path(__file__).resolve().parents[1]
UBL_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "manifests" / "ubl-extensions.toml"
UBL_SCHEMA_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "manifests" / "ubl.toml"
PRE_T20_UBL_TOML_SHA256 = "ead51b645ccc2011bac416cbd81a2353e156cd168c6d987ea9b0ea28414f4d1c"
METHODS_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "manifests" / "ubl-methods.toml"
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"
BEGIN = "# BEGIN GENERATED UBL EXTENSION INVENTORY"
END = "# END GENERATED UBL EXTENSION INVENTORY"

METHOD_NAMES = ("invoice_parties", "monetary_total", "tax_subtotals", "invoice_lines")

SAMPLE_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<ubl:Invoice xmlns:ubl="{UBL_NS}" xmlns:cac="{CAC}" xmlns:cbc="{CBC}">
  <cbc:ID>INV-EXT-1</cbc:ID>
  <cbc:IssueDate>2026-01-01</cbc:IssueDate>
  <cbc:InvoiceTypeCode>380</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyName><cbc:Name>Supplier Trading</cbc:Name></cac:PartyName>
      <cac:PostalAddress>
        <cbc:StreetName>Main 1</cbc:StreetName>
        <cbc:CityName>Berlin</cbc:CityName>
        <cac:AddressLine><cbc:Line>Floor 2</cbc:Line></cac:AddressLine>
        <cac:AddressLine><cbc:Line>Suite 3</cbc:Line></cac:AddressLine>
        <cac:Country><cbc:IdentificationCode>DE</cbc:IdentificationCode></cac:Country>
      </cac:PostalAddress>
      <cac:PartyLegalEntity><cbc:RegistrationName>Supplier Legal</cbc:RegistrationName></cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AccountingCustomerParty>
    <cac:Party>
      <cac:PartyLegalEntity><cbc:RegistrationName>Customer Legal</cbc:RegistrationName></cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingCustomerParty>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="EUR">300.0</cbc:LineExtensionAmount>
    <cbc:TaxInclusiveAmount currencyID="EUR">336.90</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="EUR">336.9</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>L1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">2</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">100</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>First</cbc:Description><cbc:Name>N1</cbc:Name></cac:Item>
  </cac:InvoiceLine>
  <cac:InvoiceLine>
    <cbc:ID>L2</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">200</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>Second</cbc:Description><cbc:Name>N2</cbc:Name></cac:Item>
  </cac:InvoiceLine>
</ubl:Invoice>
"""


@pytest.fixture(scope="session")
def ubl_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cache = tmp_path_factory.mktemp("ubl-extension-schema-cache")
    ubl.fetch_schema(cache_root=cache)
    return cache


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr("socket.getaddrinfo", deny_dns)


def key(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


def _script(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *(str(a) for a in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_ubl_extensions_builder_and_public_exports():
    assert "ubl_extensions" in ubl.__all__
    first = ubl.ubl_extensions()
    second = ubl.ubl_extensions()
    assert type(first) is Extensions
    assert first is not second
    snapshot = first.snapshot("xsd")
    assert len(snapshot.registrations) == 1
    registration = snapshot.registrations[0]
    assert registration.mixin is InvoiceMixin
    assert registration.selector.kind == "for_type"
    assert registration.selector.arguments == (INVOICE_TYPE,)
    assert InvoiceMixin.__dict__["__slots__"] == ()
    assert "__pyxsd_validate__" not in InvoiceMixin.__dict__

    described = first.describe()
    assert described.rules == ()
    assert {spec.name for spec in described.operations} == set(METHOD_NAMES)
    assert len(described.operations) == 4
    for spec in described.operations:
        assert spec.result.kind == "lexical"
        assert spec.parameters == ()
        assert spec.documentation
        assert spec.examples


def test_ubl_manifest_inventory_defaults_and_entry_point():
    raw = tomllib.loads(UBL_MANIFEST.read_text(encoding="utf-8"))
    assert raw.get("required_extensions", []) == []
    bindings = raw["extensions"]["pyxsd.bindings.v1"]
    assert len(bindings["collections"]) == 1
    col = bindings["collections"][0]
    assert col["name"] == "ubl"
    assert col["revision"] == "1"
    assert col["target"] == "schema/ubl-invoice-2.3@1"
    assert col["binding"] == "xsd"
    assert col["supplier"] == "pyxsd-catalog"
    assert col["implementation_revision"] == "1"
    assert col["entry_point"] == "ubl"
    assert tomllib.loads(ubl.ubl_extensions().describe().to_manifest()) == col["inventory"]
    assert bindings["defaults"] == [
        {"target": "schema/ubl-invoice-2.3@1", "keys": [COLLECTION_KEY]}
    ]

    # Optional namespace does not reject older readers that lack the namespace.
    manifest = ManifestReader.read(
        UBL_MANIFEST.read_bytes(), source_id="ubl-extensions.toml", supported_extensions=()
    )
    assert manifest.required_extensions == ()
    assert manifest.records == {}

    full = ManifestReader.read(UBL_MANIFEST.read_bytes(), source_id="ubl-extensions.toml")
    assert full.extension_bindings is not None

    # Schema/resource manifest ubl.toml is byte-identical to pre-T20 and carries no extensions.
    schema_bytes = UBL_SCHEMA_MANIFEST.read_bytes()
    assert hashlib.sha256(schema_bytes).hexdigest() == PRE_T20_UBL_TOML_SHA256
    schema_manifest = ManifestReader.read(schema_bytes, source_id="ubl.toml")
    assert schema_manifest.manifest_revision == "2026-12-13"
    assert "pyxsd.bindings.v1" not in schema_manifest.extension_data
    assert schema_manifest.extension_bindings is None
    assert schema_manifest.records != {}

    # Required workflow manifest rejects older readers cleanly.
    with pytest.raises(CatalogCompatibilityError):
        ManifestReader.read(
            METHODS_MANIFEST.read_bytes(), source_id="ubl-methods.toml", supported_extensions=()
        )

    catalog = Catalog.discover()
    indexed = catalog.extension_index.collections[COLLECTION_KEY]
    assert str(indexed.target) == SCHEMA_REF
    assert indexed.binding == "xsd"
    assert indexed.entry_point == "ubl"
    assert indexed.supplier == "pyxsd-catalog"
    target_id = catalog.get(SCHEMA_REF).id
    assert catalog.extension_index.defaults_for(target_id) == (COLLECTION_KEY,)

    import importlib.metadata

    points = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.bindings")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    by_name = {point.name: point for point in points}
    assert by_name["ubl"].value == ENTRY_VALUE
    assert by_name["svg"].value == "pyxsd_catalog.svg.extensions:svg_extensions"
    factory = by_name["ubl"].load()
    assert factory is ubl.ubl_extensions
    assert factory().describe().to_manifest() == ubl.ubl_extensions().describe().to_manifest()


def test_ubl_inventory_generator_check_and_update(tmp_path: Path):
    check = _script("--family", "ubl", "--check")
    assert check.returncode == 0, check.stderr + check.stdout

    original = UBL_MANIFEST.read_text(encoding="utf-8")
    assert BEGIN in original and END in original
    copy_path = tmp_path / "ubl-copy.toml"
    clean_prefix = original[: original.index(BEGIN)] + 'custom = "outside"\n'
    clean = (
        clean_prefix
        + original[original.index(BEGIN) : original.index(END) + len(END)]
        + "\n[extra]\nkeep = 1\n"
    )
    copy_path.write_text(clean, encoding="utf-8")
    outside_only = _script("--family", "ubl", "--check", "--manifest", copy_path)
    assert outside_only.returncode == 0, outside_only.stderr

    tampered = clean.replace(BEGIN + "\n", BEGIN + '\nbroken = "yes"\n', 1)
    copy_path.write_text(tampered, encoding="utf-8")
    before = copy_path.read_bytes()
    drift = _script("--family", "ubl", "--check", "--manifest", copy_path)
    assert drift.returncode != 0
    assert copy_path.read_bytes() == before

    repaired = _script("--family", "ubl", "--manifest", copy_path)
    assert repaired.returncode == 0, repaired.stderr
    text = copy_path.read_text(encoding="utf-8")
    assert 'custom = "outside"' in text and 'broken = "yes"' not in text
    assert text.endswith("\n[extra]\nkeep = 1\n")

    # Default --family stays svg and errors cleanly on wrong markers.
    wrong_family = _script("--family", "svg", "--manifest", copy_path)
    assert wrong_family.returncode != 0


def test_default_compile_binds_methods_and_policy_off_is_bare(ubl_cache: Path):
    schema = ubl.compile_schema(cache_root=ubl_cache)
    assert schema.report.error_count == 0
    document = schema.parse(StringIO(SAMPLE_XML))
    assert document.report.error_count == 0
    root = document.root
    for name in METHOD_NAMES:
        assert callable(getattr(root, name, None)), name

    assert ubl.compile_schema(cache_root=ubl_cache) is schema
    fresh = ubl.compile_schema(cache_root=ubl_cache, fresh=True)
    assert fresh is not schema

    total = root.monetary_total()
    assert total[key(CBC, "PayableAmount")]["$"] == "336.9"
    assert total[key(CBC, "TaxInclusiveAmount")]["$"] == "336.90"
    assert (total[key(CBC, "PayableAmount")]["$"], total[key(CBC, "TaxInclusiveAmount")]["$"]) == (
        "336.9",
        "336.90",
    )
    parties = root.invoice_parties()
    address_lines = parties["supplier"][key(CAC, "Party")][key(CAC, "PostalAddress")][
        key(CAC, "AddressLine")
    ]
    assert [entry[key(CBC, "Line")] for entry in address_lines] == ["Floor 2", "Suite 3"]
    lines = root.invoice_lines()
    assert [line[key(CBC, "ID")] for line in lines] == ["L1", "L2"]
    assert len(root.tax_subtotals()) == 0

    # Checked lexical result contract accepts every method result verbatim.
    described = {spec.name: spec for spec in ubl.ubl_extensions().describe().operations}
    assert (
        described["invoice_parties"].validate_result(root.invoice_parties())
        == root.invoice_parties()
    )
    assert (
        described["monetary_total"].validate_result(root.monetary_total()) == root.monetary_total()
    )
    assert described["tax_subtotals"].validate_result(root.tax_subtotals()) == list(
        root.tax_subtotals()
    )
    assert described["invoice_lines"].validate_result(root.invoice_lines()) == list(
        root.invoice_lines()
    )
    with pytest.raises(TypeError):
        described["invoice_lines"].validate_result(tuple(root.invoice_lines()))

    # Standalone functions keep their historical signatures and tuple shapes.
    for name in METHOD_NAMES:
        signature = inspect.signature(getattr(ubl, name))
        assert list(signature.parameters) == ["document"]
    assert isinstance(ubl.invoice_lines(document), tuple)
    assert isinstance(ubl.tax_subtotals(document), tuple)

    bare = ubl.compile_schema(cache_root=ubl_cache, extension_policy="off")
    bare_doc = bare.parse(StringIO(SAMPLE_XML))
    assert bare_doc.report.error_count == 0
    assert not hasattr(bare_doc.root, "invoice_parties")
    assert not hasattr(bare_doc.root, "monetary_total")

    typed_policy = ExtensionPolicy("auto", "report")
    typed = ubl.compile_schema(cache_root=ubl_cache, extension_policy=typed_policy, fresh=True)
    assert (
        typed.parse(StringIO(SAMPLE_XML)).root.monetary_total()[key(CBC, "PayableAmount")]["$"]
        == "336.9"
    )


def test_compile_schema_rejects_invalid_policy_and_extensions(ubl_cache: Path):
    for bad_policy in ("bad", 123, object()):
        with pytest.raises(TypeError):
            ubl.compile_schema(cache_root=ubl_cache, extension_policy=bad_policy)  # type: ignore[arg-type]
    for bad_extensions in ("registry", 42, object()):
        with pytest.raises(TypeError):
            ubl.compile_schema(cache_root=ubl_cache, extensions=bad_extensions)  # type: ignore[arg-type]

    off_schema = ubl.compile_schema(cache_root=ubl_cache, extension_policy="off", fresh=True)
    assert not hasattr(off_schema.parse(StringIO(SAMPLE_XML)).root, "invoice_parties")


class _TotalOverride(InvoiceMixin):
    __slots__ = ()

    @operation
    def monetary_total(self) -> LexicalValue:
        result = dict(super().monetary_total())
        result[key(CBC, "PayableAmount")] = "999.9"
        return result


def test_private_override_is_confined_to_its_selection(ubl_cache: Path):
    private = Extensions()
    private.for_type(INVOICE_TYPE, mixin=_TotalOverride)
    private_schema = ubl.compile_schema(cache_root=ubl_cache, extensions=private, fresh=True)
    doc = private_schema.parse(StringIO(SAMPLE_XML))
    assert doc.root.monetary_total()[key(CBC, "PayableAmount")] == "999.9"
    # Non-overridden neighbor methods stay intact.
    assert doc.root.invoice_parties()["customer"][key(CAC, "Party")]

    # Bare compile has no methods; default cached family builder is unaffected by private builder.
    default_doc = ubl.compile_schema(cache_root=ubl_cache, extension_policy="off", fresh=True)
    assert default_doc.parse(StringIO(SAMPLE_XML)).report.error_count == 0
    assert not hasattr(default_doc.parse(StringIO(SAMPLE_XML)).root, "monetary_total")
    cached_default = ubl.compile_schema(cache_root=ubl_cache)
    assert (
        cached_default.parse(StringIO(SAMPLE_XML)).root.monetary_total()[key(CBC, "PayableAmount")][
            "$"
        ]
        == "336.9"
    )

    # Explicit registry with default family extensions returns override as winner.
    explicit = ubl.ubl_extensions()
    explicit.include(private)
    explicit_schema = ubl.compile_schema(cache_root=ubl_cache, extensions=explicit, fresh=True)
    assert (
        explicit_schema.parse(StringIO(SAMPLE_XML)).root.monetary_total()[key(CBC, "PayableAmount")]
        == "999.9"
    )

    # Catalog-mediated private layer also reaches bound methods.
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    catalog = Catalog.discover(extension_grants=(grant,))
    combined = catalog.extensions_for(SCHEMA_REF, extensions=private)
    mediated = ubl.compile_schema(cache_root=ubl_cache, extensions=combined, fresh=True)
    assert (
        mediated.parse(StringIO(SAMPLE_XML)).root.monetary_total()[key(CBC, "PayableAmount")]
        == "999.9"
    )


def test_ungranted_catalog_defaults_do_not_bind_ubl_methods(ubl_cache: Path):
    ungranted = Catalog.discover()
    claims = ungranted.extension_selection(SCHEMA_REF)
    assert any(claim.advertised and not claim.authorized for claim in claims.claims)
    methods = ungranted.methods_for(SCHEMA_REF)
    assert {spec.name for spec in methods.operations} == set(METHOD_NAMES)
    off_methods = ungranted.methods_for(SCHEMA_REF, extension_policy="off")
    assert off_methods.operations == ()

    builder = ungranted.extensions_for(SCHEMA_REF)
    # Ungranted default selection binds an empty catalog builder.
    assert not builder.snapshot("xsd").registrations


def test_metadata_discovery_imports_no_ubl_or_renderer_modules(tmp_path: Path):
    code = r"""
import json
import socket
import sys
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, ExtensionGrant

forbidden = (
    "pyxsd_catalog.ubl",
    "reportlab",
    "weasyprint",
    "html5lib",
)

class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == p or fullname.startswith(p + ".") for p in forbidden):
            raise AssertionError(f"forbidden import during UBL metadata: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())

def deny(*args, **kwargs):
    raise AssertionError("network access attempted during UBL metadata")

HttpClientTransport.fetch = deny
socket.getaddrinfo = deny
socket.socket.connect = deny

catalog = Catalog.discover()
ref = "catalog:pyxsd.official/schema/ubl-invoice-2.3@1"
methods = catalog.methods_for(ref)
off = catalog.methods_for(ref, extension_policy="off")
base = Catalog.discover()
grant = ExtensionGrant(base, "pyxsd.official:ubl@1", entry_point_value="pyxsd_catalog.ubl.extensions:ubl_extensions")
granted = Catalog.discover(extension_grants=(grant,))
selection = granted.extension_selection(ref)
assert selection.policy.collections == ("pyxsd.official:ubl@1",)
loaded = sorted(name for name in sys.modules if name == "pyxsd_catalog.ubl" or name.startswith("pyxsd_catalog.ubl.") or name in ("reportlab", "weasyprint", "html5lib"))
print(json.dumps({
    "ops": sorted(spec.name for spec in methods.operations),
    "off_ops": len(off.operations),
    "defaults": list(granted.extension_index.defaults_for(granted.get(ref).id)),
    "loaded_ubl": loaded,
}))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path), "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert sorted(payload["ops"]) == sorted(METHOD_NAMES)
    assert payload["off_ops"] == 0
    assert payload["defaults"] == [COLLECTION_KEY]
    assert payload["loaded_ubl"] == [], payload["loaded_ubl"]
