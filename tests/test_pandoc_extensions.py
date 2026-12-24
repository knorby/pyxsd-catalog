"""Pandoc XML AST extension library, schema helper, trust and lock contracts.

Real-grammar cases compile the pinned validation derivative from a verified
catalog store seeded with the digest-checked local component archive. They run
offline and without a Pandoc executable on ``PATH``. Synthetic compact grammars
separately exercise branch and error contracts that the upstream grammar itself
rejects at parse time.
"""

from __future__ import annotations

import inspect
import json
import shutil
import socket
import subprocess
import sys
import tomllib
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest

from pandoc_fixtures import (
    PANDOC_COMPONENT_ID,
    PANDOC_GRAMMAR_SHA256,
    cached_pandoc_grammar,
    seed_pandoc_component,
)
from pyxsd import ExtensionPolicy, Extensions, HttpClientTransport, operation
from pyxsd.catalog import (
    Catalog,
    CatalogLock,
    ExtensionGrant,
    ResourceCache,
    ResourceUnavailable,
    VerifiedResourceStore,
)
from pyxsd.locations import IssueLocation, PathStep
from pyxsd.operation_service import call_operation, describe_operations
from pyxsd.relaxng import RelaxNGSchema
from pyxsd.relaxng import compile as compile_relaxng
from pyxsd.xdm import XdmDocument
from pyxsd_catalog import pandoc
from pyxsd_catalog.pandoc import ast as pandoc_ast

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_DIR = ROOT / "src" / "pyxsd_catalog" / "manifests"
EXTENSIONS_MANIFEST = MANIFEST_DIR / "pandoc-extensions.toml"
LEGACY_MANIFEST = MANIFEST_DIR / "pandoc-xml.toml"
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"

SCHEMA_ID = "catalog:pyxsd.official/schema/pandoc-xml@1"
SCHEMA_REF = "schema/pandoc-xml@1"
RESOURCE_ID = "catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2"
COLLECTION_KEY = "pyxsd.official:pandoc@1"
ENTRY_NAME = "pandoc"
ENTRY_VALUE = "pyxsd_catalog.pandoc.extensions:pandoc_extensions"
OPERATION_ID = f"{COLLECTION_KEY}#operation:direct:api_version"
ROOT_PATH = "/Pandoc[1]"

FORMULA = "catalog:pyxsd.official/formula/xhtml-docx@2"
IMPLEMENTATION = "catalog:pyxsd.official/implementation/xhtml-docx-pandoc@2"
LEGACY_MANIFEST_SHA256 = "9239789ab32366c1f63e6963c967fb8d26cfcfca6e5a082b12a88ee50dca0256"
LEGACY_LOCK_SHA256 = "cfe59022731185ab6688d2084f127a1bc6b1ec1f44629b730083ca87a0c37ad1"

XML_AST = b'<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>'
SYNTH_OPTIONAL_GRAMMAR = (
    b"start = element Pandoc { attribute api-version { text }?, "
    b"(element meta { empty }?), (element blocks { empty }?) }"
)
SYNTH_WRONG_ROOT_GRAMMAR = b"start = element Wrong { attribute api-version { text }? }"


@pytest.fixture(scope="module")
def verified_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cache = tmp_path_factory.mktemp("pandoc-verified-cache")
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(cache))
    seed_pandoc_component(catalog, store)
    data = cached_pandoc_grammar(catalog, store)
    assert sha256(data).hexdigest() == PANDOC_GRAMMAR_SHA256
    return cache


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch):
    def deny_fetch(self: object, url: str, *, limits: object) -> object:
        raise AssertionError(f"unexpected network fetch: {url}")

    def deny_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected DNS resolution")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_dns)


def _validator(cache: Path) -> pandoc.PandocXmlValidator:
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(cache))
    return pandoc.PandocXmlValidator.from_bytes(
        cached_pandoc_grammar(catalog, store), schema_id=PANDOC_COMPONENT_ID
    )


def _xml_tree(payload: bytes) -> XdmDocument:
    return XdmDocument.parse(payload, source_name="source.xml")


def _error_detail(error: pytest.ExceptionInfo[pandoc.PandocAstError]) -> str:
    return str(error.value).split(": ", 1)[1]


def test_api_version_preserves_lexical_form(verified_cache: Path):
    raw = "1,23"
    schema = pandoc.compile_schema(cache_root=verified_cache)
    schema.require_valid()
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.is_valid and doc.report.error_count == 0
    root = doc.root
    assert root.attribute_lexical("api-version") == raw

    dotted = root.api_version()
    assert dotted == raw.replace(",", ".") == "1.23"
    assert root.attribute_lexical("api-version") == raw
    assert root.api_version("1.23") == "1.23"
    assert root.api_version(expected="1.23") == "1.23"
    assert root.attribute_lexical("api-version") == raw

    validator = _validator(verified_cache)
    assert validator.validate(_xml_tree(XML_AST)) == (raw, dotted)
    assert validator.validate(_xml_tree(XML_AST), "1.23") == (raw, dotted)

    # Unexpected versions fail with the exact shared error message rule.
    with pytest.raises(pandoc.PandocAstError) as method_mismatch:
        root.api_version("2.0")
    with pytest.raises(pandoc.PandocAstError) as validator_mismatch:
        validator.validate(_xml_tree(XML_AST), "2.0")
    assert _error_detail(method_mismatch) == _error_detail(validator_mismatch)
    assert root.attribute_lexical("api-version") == raw

    # Malformed lexical values pass the grammar's text attribute but fail the
    # shared api-version lexical rule on both routes without altering raw text.
    for malformed in ("invalid", "1,,23", "01,23", "1.23", "1,", ""):
        payload = XML_AST.replace(b'api-version="1,23"', f'api-version="{malformed}"'.encode())
        bad_doc = schema.parse(BytesIO(payload))
        assert bad_doc.is_valid, malformed
        with pytest.raises(pandoc.PandocAstError) as method_invalid:
            bad_doc.root.api_version()
        with pytest.raises(pandoc.PandocAstError) as validator_invalid:
            validator.validate(_xml_tree(payload))
        assert _error_detail(method_invalid) == _error_detail(validator_invalid)
        assert "invalid api-version" in str(method_invalid.value)
        assert bad_doc.root.attribute_lexical("api-version") == malformed

    # Missing api-version is rejected by the real grammar, and when a grammar
    # permits omission the bound method and validator share the missing error.
    missing_payload = b"<Pandoc><meta/><blocks/></Pandoc>"
    missing_doc = schema.parse(BytesIO(missing_payload))
    assert not missing_doc.is_valid
    assert not hasattr(missing_doc.root, "api_version")
    with pytest.raises(pandoc.PandocAstError, match="expected attribute api-version"):
        validator.validate(_xml_tree(missing_payload))

    optional_schema = compile_relaxng(
        BytesIO(SYNTH_OPTIONAL_GRAMMAR), syntax="compact", extensions=pandoc.pandoc_extensions()
    )
    optional_missing = optional_schema.parse(BytesIO(missing_payload))
    assert optional_missing.is_valid
    with pytest.raises(pandoc.PandocAstError) as method_missing:
        optional_missing.root.api_version()
    optional_validator = pandoc.PandocXmlValidator.from_bytes(SYNTH_OPTIONAL_GRAMMAR)
    with pytest.raises(pandoc.PandocAstError) as validator_missing:
        optional_validator.validate(_xml_tree(missing_payload))
    assert _error_detail(method_missing) == _error_detail(validator_missing)
    assert "is missing its required api-version" in str(method_missing.value)
    assert "@api-version" in str(method_missing.value)

    # Wrong roots are rejected identically and never expose a root method.
    wrong_roots = (
        b'<Wrong api-version="1,23"><meta/><blocks/></Wrong>',
        b'<Pandoc xmlns="urn:wrong" api-version="1,23"><meta/><blocks/></Pandoc>',
    )
    for wrong in wrong_roots:
        with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
            validator.validate(_xml_tree(wrong))
        wrong_doc = schema.parse(BytesIO(wrong))
        assert not wrong_doc.is_valid
        assert not hasattr(wrong_doc.root, "api_version")

    wrong_builder = Extensions()
    wrong_builder.for_element("Wrong", mixin=pandoc.PandocMixin)
    wrong_schema = compile_relaxng(
        BytesIO(SYNTH_WRONG_ROOT_GRAMMAR), syntax="compact", extensions=wrong_builder
    )
    wrong_bound = wrong_schema.parse(BytesIO(b'<Wrong api-version="1,23"/>'))
    assert wrong_bound.is_valid
    with pytest.raises(pandoc.PandocAstError, match="unnamespaced Pandoc root"):
        wrong_bound.root.api_version()

    # Opt-out presets remove the mixin and keep the base grammar verdict intact.
    off_schema = pandoc.compile_schema(cache_root=verified_cache, extension_policy="off")
    off_doc = off_schema.parse(BytesIO(XML_AST))
    assert off_doc.is_valid and not hasattr(off_doc.root, "api_version")
    assert off_doc.validation.status == "disabled"


def test_api_version_fallback_location_and_root_branches():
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

    # A location carrying a byte span produces the same byte-annotated prefix.
    from types import SimpleNamespace

    span_loc = SimpleNamespace(
        source="doc.xml",
        path=(PathStep(name="Pandoc", index=1),),
        span=SimpleNamespace(start=7),
    )
    span_node = _Dummy(span_loc, "bad")
    with pytest.raises(pandoc.PandocAstError) as caught:
        span_node.api_version()
    assert "doc.xml/Pandoc[1]/@api-version (byte 7)" in str(caught.value)

    # Missing lexical attribute on a dummy node raises the shared missing error.
    with pytest.raises(pandoc.PandocAstError, match="missing its required api-version"):
        _Dummy(None, None).api_version()

    # _xml_location and _lexical_xml_location branch arms (span present/absent,
    # source string/None, attribute present/None).
    from dataclasses import replace

    xdm_doc = XdmDocument.parse(XML_AST, source_name="doc.xml")
    root_node_loc = xdm_doc.root_element.source_location()
    assert root_node_loc is not None
    stub_tree = SimpleNamespace(
        source_index=SimpleNamespace(source="doc.xml", span=lambda path: None)
    )
    assert pandoc_ast._xml_location(stub_tree, root_node_loc) == "doc.xml/Pandoc[1]"
    attr_loc = replace(root_node_loc, attribute="api-version")
    assert pandoc_ast._xml_location(xdm_doc, attr_loc).endswith("/@api-version (byte 0)")
    assert pandoc_ast._lexical_xml_location(None, attribute="api-version") == "/@api-version"
    sourced = replace(root_node_loc, source="named.xml")
    assert pandoc_ast._lexical_xml_location(sourced) == "named.xml/Pandoc[1]"


def test_compile_schema_signature_cache_and_fetch(verified_cache: Path, tmp_path: Path):
    signature = inspect.signature(pandoc.compile_schema)
    assert list(signature.parameters) == [
        "cache_root",
        "allow_network",
        "fresh",
        "extension_policy",
        "extensions",
    ]
    for parameter in signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["cache_root"].default is None
    assert signature.parameters["allow_network"].default is False
    assert signature.parameters["fresh"].default is False
    assert signature.parameters["extension_policy"].default is None
    assert signature.parameters["extensions"].default is None

    base = pandoc.compile_schema(cache_root=verified_cache)
    assert isinstance(base, RelaxNGSchema)
    assert pandoc.compile_schema(cache_root=verified_cache) is base
    off1 = pandoc.compile_schema(cache_root=verified_cache, extension_policy="off")
    off2 = pandoc.compile_schema(cache_root=verified_cache, extension_policy="off")
    assert off1 is off2 and off1 is not base
    fresh1 = pandoc.compile_schema(cache_root=verified_cache, fresh=True)
    fresh2 = pandoc.compile_schema(cache_root=verified_cache, fresh=True)
    assert fresh1 is not fresh2 and fresh1 is not base
    assert fresh1.parse(BytesIO(XML_AST)).root.api_version() == "1.23"

    private = pandoc.pandoc_extensions()
    p1 = pandoc.compile_schema(cache_root=verified_cache, extensions=private)
    p2 = pandoc.compile_schema(cache_root=verified_cache, extensions=private)
    assert p1 is not p2 and p1 is not base
    assert p1.parse(BytesIO(XML_AST)).root.api_version() == "1.23"
    assert pandoc.compile_schema(cache_root=verified_cache) is base

    fetched = pandoc.fetch_schema(cache_root=verified_cache)
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    assert fetched[0].digest == PANDOC_GRAMMAR_SHA256

    with pytest.raises(ResourceUnavailable):
        pandoc.compile_schema(cache_root=tmp_path / "empty-cache")
    for bad_policy in ("bogus", 123):
        with pytest.raises(TypeError):
            pandoc.compile_schema(cache_root=verified_cache, extension_policy=bad_policy)
    with pytest.raises(TypeError):
        pandoc.compile_schema(cache_root=verified_cache, extensions=object())


def test_operation_policy_external_gate_and_private_overrides(verified_cache: Path):
    ops_off = ExtensionPolicy(operations="off", extension_validation="off")
    schema = pandoc.compile_schema(cache_root=verified_cache, extension_policy=ops_off)
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.root.api_version() == "1.23"
    assert doc.validation.status == "disabled"
    assert describe_operations(doc).operations == ()
    with pytest.raises(ValueError):
        call_operation(doc, OPERATION_ID, {}, selection=ROOT_PATH)

    default_schema = pandoc.compile_schema(cache_root=verified_cache)
    default_doc = default_schema.parse(BytesIO(XML_AST))
    assert [spec.operation_id for spec in describe_operations(default_doc).operations] == [
        OPERATION_ID
    ]
    ok = call_operation(default_doc, OPERATION_ID, {}, selection=ROOT_PATH).items[0]
    assert (ok.value, ok.error) == ("1.23", None)
    matched = call_operation(
        default_doc, OPERATION_ID, {"expected": "1.23"}, selection=ROOT_PATH
    ).items[0]
    assert (matched.value, matched.error) == ("1.23", None)
    failed = call_operation(
        default_doc, OPERATION_ID, {"expected": "9.9"}, selection=ROOT_PATH
    ).items[0]
    assert failed.value is None and failed.error is not None

    mixin = pandoc.PandocMixin
    assert mixin.__dict__["__slots__"] == ()
    assert "__init__" not in mixin.__dict__
    assert "__pyxsd_validate__" not in mixin.__dict__

    class _PrivateRoot(mixin):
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
    private_schema = pandoc.compile_schema(cache_root=verified_cache, extensions=private)
    assert private_schema.parse(BytesIO(XML_AST)).root.api_version() == "private-1.23"
    assert default_schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"

    class _PlainOverride(mixin):
        __slots__ = ()

        def api_version(self, expected: str | None = None) -> str:
            return "plain"

    hiding = pandoc.pandoc_extensions()
    hiding.for_element("Pandoc", mixin=_PlainOverride)
    hiding_schema = pandoc.compile_schema(cache_root=verified_cache, extensions=hiding)
    hidden_doc = hiding_schema.parse(BytesIO(XML_AST))
    assert hidden_doc.root.api_version() == "plain"
    assert describe_operations(hidden_doc).operations == ()


def test_pandoc_extensions_builder_inventory_and_script(tmp_path: Path):
    first = pandoc.pandoc_extensions()
    second = pandoc.pandoc_extensions()
    assert type(first) is Extensions and first is not second
    snapshot = first.snapshot("rng")
    assert all(origin == ("pyxsd.official:pandoc", "1") for origin in snapshot._origins)
    described = first.describe()
    assert [spec.name for spec in described.operations] == ["api_version"]
    assert described.rules == ()
    assert described.operations[0].selector.kind == "for_element"
    assert described.operations[0].selector.arguments == ("Pandoc", None)

    extra = Extensions()
    extra.for_element("Other", mixin=pandoc.PandocMixin)
    first.include(extra)
    assert len(pandoc.pandoc_extensions().describe().selectors) == len(second.describe().selectors)

    raw_manifest = tomllib.loads(EXTENSIONS_MANIFEST.read_text(encoding="utf-8"))
    assert "required_extensions" not in raw_manifest
    bindings = raw_manifest["extensions"]["pyxsd.bindings.v1"]
    (collection,) = bindings["collections"]
    assert collection["name"] == "pandoc"
    assert collection["revision"] == "1"
    assert collection["target"] == SCHEMA_REF
    assert collection["binding"] == "rng"
    assert collection["supplier"] == "pyxsd-catalog"
    assert collection["entry_point"] == ENTRY_NAME
    assert collection["implementation_revision"] == "1"
    assert collection["inventory"] == tomllib.loads(described.to_manifest())
    assert bindings["defaults"] == [{"target": SCHEMA_REF, "keys": [COLLECTION_KEY]}]
    assert raw_manifest["schemas"]["pandoc-xml"] == {
        "revision": "1",
        "language": "rnc",
        "resource": "resource/pandoc-xml-validation-rnc@2",
        "suggested_for": ["format/pandoc-ast@2"],
    }

    catalog = Catalog.discover()
    schema_record = catalog.get(SCHEMA_ID)
    assert schema_record.language == "rnc"
    assert str(schema_record.resource.to_id()) == RESOURCE_ID
    assert schema_record.namespaces == ()
    assert catalog.extension_index.defaults_for(schema_record.id) == (COLLECTION_KEY,)

    check = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--family", "pandoc", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert check.returncode == 0, check.stderr + check.stdout

    text = EXTENSIONS_MANIFEST.read_text(encoding="utf-8")
    assert "# BEGIN GENERATED PANDOC EXTENSION INVENTORY" in text
    assert "# END GENERATED PANDOC EXTENSION INVENTORY" in text
    perturbed = tmp_path / "pandoc-extensions.toml"
    perturbed.write_text(
        text.replace(
            "# BEGIN GENERATED PANDOC EXTENSION INVENTORY\n",
            '# BEGIN GENERATED PANDOC EXTENSION INVENTORY\nname = "tampered"\n',
            1,
        ),
        encoding="utf-8",
    )
    before = perturbed.read_bytes()
    drift = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--family",
            "pandoc",
            "--check",
            "--manifest",
            str(perturbed),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert drift.returncode == 1
    assert perturbed.read_bytes() == before
    repair = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--family",
            "pandoc",
            "--manifest",
            str(perturbed),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert repair.returncode == 0, repair.stderr
    assert perturbed.read_text(encoding="utf-8") == text


def test_pandoc_xml_manifest_and_legacy_v2_lock_unchanged():
    assert sha256(LEGACY_MANIFEST.read_bytes()).hexdigest() == LEGACY_MANIFEST_SHA256
    catalog = Catalog.discover()
    lock = CatalogLock.create(catalog, FORMULA, implementation=IMPLEMENTATION)
    assert lock.version == 2
    assert sha256(lock.to_json().encode()).hexdigest() == LEGACY_LOCK_SHA256
    assert lock.verify(catalog) == ()
    assert "extensions" not in json.loads(lock.to_json())


def test_entry_point_catalog_trust_defaults_and_activation(verified_cache: Path):
    import importlib.metadata

    points = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.bindings")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    by_name = {point.name: point for point in points}
    assert by_name[ENTRY_NAME].value == ENTRY_VALUE
    assert by_name[ENTRY_NAME].load() is pandoc.pandoc_extensions

    ungranted = Catalog.discover()
    methods = ungranted.methods_for(SCHEMA_ID)
    assert [spec.name for spec in methods.operations] == ["api_version"]
    assert ungranted.methods_for(SCHEMA_ID, extension_policy="off").operations == ()
    claims = ungranted.extension_selection(SCHEMA_ID)
    assert claims.claims and all(
        claim.advertised and not claim.authorized for claim in claims.claims
    )

    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    granted = Catalog.discover(extension_grants=(grant,))
    builder = granted.extensions_for(SCHEMA_ID)
    assert builder.describe().to_manifest() == pandoc.pandoc_extensions().describe().to_manifest()
    schema = pandoc.compile_schema(cache_root=verified_cache, extensions=builder)
    assert schema.parse(BytesIO(XML_AST)).root.api_version() == "1.23"

    off_builder = granted.extensions_for(SCHEMA_ID, extension_policy="off")
    off_doc = pandoc.compile_schema(
        cache_root=verified_cache, extensions=off_builder, extension_policy="off"
    ).parse(BytesIO(XML_AST))
    assert not hasattr(off_doc.root, "api_version")


def test_helper_and_method_run_with_pandoc_executable_absent(
    verified_cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert shutil.which("pandoc") is None

    def deny_process(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess spawned while calling api_version")

    real_popen = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", deny_process)
    schema = pandoc.compile_schema(cache_root=verified_cache, fresh=True)
    doc = schema.parse(BytesIO(XML_AST))
    assert doc.root.api_version() == "1.23"
    monkeypatch.setattr(subprocess, "Popen", real_popen)

    # Subprocess environment carries no PATH entry containing pandoc and no
    # checkout on sys.path.
    code = r"""
import json, shutil, sys
from io import BytesIO
import pyxsd, pyxsd_catalog
from pyxsd_catalog import pandoc
assert "site-packages" in pyxsd.__file__ and "site-packages" in pyxsd_catalog.__file__
assert shutil.which("pandoc") is None
schema = pandoc.compile_schema(cache_root=sys.argv[1])
doc = schema.parse(BytesIO(b'<Pandoc api-version="1,23"><meta/><blocks/></Pandoc>'))
print(json.dumps({"version": doc.root.api_version(), "raw": doc.root.attribute_lexical("api-version")}))
"""
    env = {
        "PATH": str(empty_bin),
        "HOME": str(tmp_path / "home"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg"),
        "TMPDIR": str(tmp_path),
        "LC_ALL": "C",
        "PYTHONUTF8": "0",
    }
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code, str(verified_cache)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == {
        "version": "1.23",
        "raw": "1,23",
    }


def test_metadata_discovery_never_imports_pandoc_modules(tmp_path: Path):
    code = r"""
import json, sys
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

ref = "catalog:pyxsd.official/schema/pandoc-xml@1"
catalog = Catalog.discover()
methods = catalog.methods_for(ref)
off = catalog.methods_for(ref, extension_policy="off")
assert len(methods.operations) == 1 and not methods.rules
assert off.operations == () and off.rules == ()
grant = ExtensionGrant(catalog, "pyxsd.official:pandoc@1", entry_point_value="pyxsd_catalog.pandoc.extensions:pandoc_extensions")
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
