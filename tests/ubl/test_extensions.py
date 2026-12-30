"""UBL Invoice 2.3 extension registration, catalog defaults and policy contracts."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import Catalog, ExtensionGrant, ManifestReader
from pyxsd.operations import LexicalValue
from pyxsd_catalog import ubl
from pyxsd_catalog.ubl.extensions import COLLECTION_NAME, COLLECTION_REVISION
from pyxsd_catalog.ubl.invoice import InvoiceMixin

NAMESPACE = "pyxsd-catalog"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
UBL_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
INVOICE_TYPE = f"{{{UBL_NS}}}InvoiceType"
SCHEMA_REF = f"catalog:{NAMESPACE}/schema/ubl-invoice-2.3@1"
COLLECTION_KEY = f"{NAMESPACE}:ubl@1"
ENTRY_VALUE = "pyxsd_catalog.ubl.extensions:ubl_extensions"
ROOT = Path(__file__).resolve().parents[2]
UBL_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "ubl" / "manifests" / "operations.toml"
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"
BEGIN = "# BEGIN GENERATED EXTENSION INVENTORY"
END = "# END GENERATED EXTENSION INVENTORY"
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
    <cac:Price><cbc:PriceAmount currencyID="EUR">50</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
  <cac:InvoiceLine>
    <cbc:ID>L2</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="EUR">200</cbc:LineExtensionAmount>
    <cac:Item><cbc:Description>Second</cbc:Description><cbc:Name>N2</cbc:Name></cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="EUR">200</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>
</ubl:Invoice>
"""


def _trusted_catalog() -> Catalog:
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    return Catalog.discover(extension_grants=(grant,))


def _source(catalog: Catalog, cache_root: Path):
    return catalog.schema_source(SCHEMA_REF, cache_root=cache_root)


def _script(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *(str(a) for a in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def key(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


@pytest.fixture(scope="session")
def ubl_cache() -> Path:
    """A shared verified cache holding the pinned archive, fetched once."""
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-ubl-test-cache"
    _source(_trusted_catalog(), cache).fetch()
    return cache


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr("socket.getaddrinfo", deny_dns)


def _sample_doc(schema: object):
    return schema.parse(StringIO(SAMPLE_XML))


def test_ubl_extensions_builder_and_public_exports():
    assert "ubl_extensions" in ubl.__all__
    first = ubl.ubl_extensions()
    second = ubl.ubl_extensions()
    assert type(first) is Extensions
    assert first is not second
    snapshot = first.snapshot("xsd")
    assert len(snapshot.registrations) == 1
    assert all(origin == (COLLECTION_NAME, COLLECTION_REVISION) for origin in snapshot._origins)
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

    extra = Extensions()
    extra.for_type("other", mixin=InvoiceMixin)
    first.include(extra)
    assert len(ubl.ubl_extensions().describe().selectors) == len(second.describe().selectors)


def test_ubl_operations_manifest_inventory_defaults_and_entry_point():
    raw = tomllib.loads(UBL_MANIFEST.read_text(encoding="utf-8"))
    assert raw["catalog_version"] == 1
    assert raw["manifest_id"] == "ubl/operations"
    assert raw["namespace"] == NAMESPACE
    assert raw["manifest_revision"] == "2026-12-25"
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

    manifest = ManifestReader.read(
        UBL_MANIFEST.read_bytes(), source_id="ubl/manifests/operations.toml"
    )
    assert manifest.manifest_id == "ubl/operations"
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2026-12-25"
    assert "pyxsd.bindings.v1" in manifest.extension_data
    assert manifest.extension_bindings is not None
    (draft,) = manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("ubl", "1", "xsd")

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
    factory = by_name["ubl"].load()
    assert factory is ubl.ubl_extensions
    assert factory().describe().to_manifest() == ubl.ubl_extensions().describe().to_manifest()


def test_ubl_inventory_generator_check_and_update(tmp_path: Path):
    check = _script("--check", UBL_MANIFEST)
    assert check.returncode == 0, check.stderr + check.stdout

    original = UBL_MANIFEST.read_text(encoding="utf-8")
    assert BEGIN in original and END in original
    copy_path = tmp_path / "ubl-copy.toml"
    clean_prefix = original[: original.index(BEGIN)] + "# custom outside text\n"
    clean = (
        clean_prefix
        + original[original.index(BEGIN) : original.index(END) + len(END)]
        + "\n# keep = 1\n"
    )
    copy_path.write_text(clean, encoding="utf-8")
    outside_only = _script("--check", copy_path)
    assert outside_only.returncode == 0, outside_only.stderr

    tampered = clean.replace(BEGIN + "\n", BEGIN + '\nbroken = "yes"\n', 1)
    copy_path.write_text(tampered, encoding="utf-8")
    before = copy_path.read_bytes()
    drift = _script("--check", copy_path)
    assert drift.returncode == 1
    assert copy_path.read_bytes() == before

    repaired = _script(copy_path)
    assert repaired.returncode == 0, repaired.stderr
    text = copy_path.read_text(encoding="utf-8")
    assert "# custom outside text" in text and 'broken = "yes"' not in text
    assert text.endswith("\n# keep = 1\n")

    # The manifest's declared entry point must supply the declared collection:
    # another collection's entry point is a foreign identity, not a repair.
    foreign = tmp_path / "foreign.toml"
    foreign.write_text(
        clean.replace('entry_point = "ubl"', 'entry_point = "svg"', 1), encoding="utf-8"
    )
    before = foreign.read_bytes()
    for args in ((foreign,), ("--check", foreign)):
        rejected = _script(*args)
        assert rejected.returncode == 2
        assert "pyxsd-catalog:svg@1, not pyxsd-catalog:ubl@1" in rejected.stderr
        assert foreign.read_bytes() == before


def test_family_defaults_declared_and_off_policy_matrix(ubl_cache: Path):
    catalog = _trusted_catalog()
    source = _source(catalog, ubl_cache)

    grammar_only = source.compile()
    grammar_document = _sample_doc(grammar_only)
    assert grammar_document.report.error_count == 0
    assert grammar_document.is_valid
    assert not hasattr(grammar_document.root, "invoice_parties")
    assert grammar_document.validation.status == "disabled"

    declared = source.compile(extensions="declared")
    assert declared is not grammar_only
    assert source.compile(extensions="declared") is declared
    document = _sample_doc(declared)
    assert document.report.error_count == 0
    assert document.validation.policy.operations == "auto"
    assert document.validation.policy.extension_validation == "report"
    root = document.root
    for name in METHOD_NAMES:
        assert callable(getattr(root, name, None)), name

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

    declared_off = source.compile(extensions="declared", extension_policy="off")
    assert declared_off is not declared and declared_off is not grammar_only
    off_document = _sample_doc(declared_off)
    assert not hasattr(off_document.root, "invoice_parties")
    assert off_document.validation.status == "disabled"

    explicit_off = source.compile(extension_policy="off")
    assert explicit_off is not declared
    assert not hasattr(_sample_doc(explicit_off).root, "invoice_parties")

    validation_off = ExtensionPolicy(operations="auto", extension_validation="off")
    validation_off_schema = source.compile(extensions="declared", extension_policy=validation_off)
    validation_off_document = _sample_doc(validation_off_schema)
    assert validation_off_document.root.monetary_total()[key(CBC, "PayableAmount")]["$"] == (
        "336.9"
    )
    assert validation_off_document.validation.policy.extension_validation == "off"

    with pytest.raises(TypeError, match="extension_policy"):
        source.compile(extension_policy="bogus")
    with pytest.raises(TypeError, match="extension_policy"):
        source.compile(extension_policy=123)
    with pytest.raises(TypeError, match="extensions"):
        source.compile(extensions=object())


def test_ungranted_catalog_defaults_do_not_bind_ubl_methods(ubl_cache: Path):
    ungranted = Catalog.discover()
    claims = ungranted.extension_selection(SCHEMA_REF)
    assert any(claim.advertised and not claim.authorized for claim in claims.claims)
    methods = ungranted.methods_for(SCHEMA_REF)
    assert {spec.name for spec in methods.operations} == set(METHOD_NAMES)
    off_methods = ungranted.methods_for(SCHEMA_REF, extension_policy="off")
    assert off_methods.operations == ()

    builder = ungranted.extensions_for(SCHEMA_REF)
    assert not builder.snapshot("xsd").registrations

    source = _source(ungranted, ubl_cache)
    assert not hasattr(_sample_doc(source.compile(extensions="declared")).root, "invoice_parties")


class _TotalOverride(InvoiceMixin):
    __slots__ = ()

    @operation
    def monetary_total(self) -> LexicalValue:
        result = dict(super().monetary_total())
        result[key(CBC, "PayableAmount")] = "999.9"
        return result


def test_private_override_is_confined_to_its_selection(ubl_cache: Path):
    catalog = _trusted_catalog()
    source = _source(catalog, ubl_cache)
    private = Extensions()
    private.for_type(INVOICE_TYPE, mixin=_TotalOverride)
    private_schema = source.compile(extensions=private, fresh=True)
    doc = _sample_doc(private_schema)
    assert doc.root.monetary_total()[key(CBC, "PayableAmount")] == "999.9"
    assert doc.root.invoice_parties()["customer"][key(CAC, "Party")]

    bare_document = _sample_doc(source.compile(extension_policy="off", fresh=True))
    assert bare_document.report.error_count == 0
    assert not hasattr(bare_document.root, "monetary_total")
    cached_default = source.compile(extensions="declared")
    assert (
        _sample_doc(cached_default).root.monetary_total()[key(CBC, "PayableAmount")]["$"] == "336.9"
    )

    explicit = ubl.ubl_extensions()
    explicit.include(private)
    explicit_schema = source.compile(extensions=explicit, fresh=True)
    assert _sample_doc(explicit_schema).root.monetary_total()[key(CBC, "PayableAmount")] == "999.9"

    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    combined = granted.extensions_for(SCHEMA_REF, extensions=private)
    mediated = source.compile(extensions=combined, fresh=True)
    assert _sample_doc(mediated).root.monetary_total()[key(CBC, "PayableAmount")] == "999.9"


def test_metadata_discovery_imports_no_ubl_or_renderer_modules(tmp_path: Path):
    code = f"""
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
            raise AssertionError(f"forbidden import during UBL metadata: {{fullname}}")
        return None

sys.meta_path.insert(0, Blocker())

def deny(*args, **kwargs):
    raise AssertionError("network access attempted during UBL metadata")

HttpClientTransport.fetch = deny
socket.getaddrinfo = deny
socket.socket.connect = deny

catalog = Catalog.discover()
ref = "{SCHEMA_REF}"
methods = catalog.methods_for(ref)
off = catalog.methods_for(ref, extension_policy="off")
base = Catalog.discover()
grant = ExtensionGrant(base, "{COLLECTION_KEY}", entry_point_value="{ENTRY_VALUE}")
granted = Catalog.discover(extension_grants=(grant,))
selection = granted.extension_selection(ref)
assert selection.policy.collections == ("{COLLECTION_KEY}",)
loaded = sorted(name for name in sys.modules if name == "pyxsd_catalog.ubl" or name.startswith("pyxsd_catalog.ubl.") or name in ("reportlab", "weasyprint", "html5lib"))
print(json.dumps({{
    "ops": sorted(spec.name for spec in methods.operations),
    "off_ops": len(off.operations),
    "defaults": list(granted.extension_index.defaults_for(granted.get(ref).id)),
    "loaded_ubl": loaded,
}}))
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
