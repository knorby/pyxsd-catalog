"""Installed BPMN discovery and declarative schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise
the declarative BPMN schema record through public core interfaces. Real
pinned Camunda resources are fetched explicitly once into a verified store;
after acquisition the default transport is replaced with an empty fake and
archive materialization is denied so offline compilation can only read
verified bytes from that store.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    Catalog,
    FormatRecord,
    ManifestReader,
    PackageCatalogSource,
    ResolvedArchive,
    ResourceRecord,
    ResourceUnavailable,
    SchemaRecord,
    SchemaSource,
)

NAMESPACE = "pyxsd-catalog"
BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
SCHEMA_COMMIT = "ee4826e5e76c2348a1510ef46a2f4ccd3b080e48"
SCHEMA_BASE = (
    "https://raw.githubusercontent.com/camunda/camunda-bpm-platform/"
    f"{SCHEMA_COMMIT}/model-api/bpmn-model/src/main/resources/org/camunda/bpm/model/bpmn/schema/"
)
BPMN_JS_COMMIT = "e7b7435ed60f662b3d80caaefe5dccba5d3a4c75"
BPMN_JS_BASE = (
    f"https://raw.githubusercontent.com/bpmn-io/bpmn-js/{BPMN_JS_COMMIT}/test/fixtures/bpmn/"
)
BPMN_EXAMPLES_COMMIT = "e6a99f5c6741599476859c65c6c05a17e2186ae5"
STARTER_URL = (
    "https://raw.githubusercontent.com/bpmn-io/bpmn-js-examples/"
    f"{BPMN_EXAMPLES_COMMIT}/starter/diagram.bpmn"
)
SCHEMA_LICENSE = "Apache-2.0 (mirror); schemas Copyright (c) Object Management Group"
SCHEMA_ROLE = "OMG BPMN 2.0 XSD set (BPMN20, Semantic, BPMNDI, DC, DI) via the Camunda mirror"
DATA_LICENSE = "MIT"
SCHEMA_REVISION = f"camunda/camunda-bpm-platform @ {SCHEMA_COMMIT}"
BPMN_JS_REVISION = f"bpmn-io/bpmn-js @ {BPMN_JS_COMMIT}"
BPMN_EXAMPLES_REVISION = f"bpmn-io/bpmn-js-examples @ {BPMN_EXAMPLES_COMMIT}"
DATA_ROLE = (
    "Real bpmn.io diagrams carrying BPMNDI layout: the starter diagram (pool, lane, "
    "gateways) and three bpmn-js fixtures"
)
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/bpmn-2.0@1"
SCHEMA_RESOURCES = {
    "bpmn-2.0-bpmn20-xsd": (
        f"{SCHEMA_BASE}BPMN20.xsd",
        "165ce3c1d9b9bd39ca0e8884cc0fc3ce1940e163d015d9f1c9d910dd3a6a5306",
    ),
    "bpmn-2.0-bpmndi-xsd": (
        f"{SCHEMA_BASE}BPMNDI.xsd",
        "1bfaab6a1e3b4184055100b15d1404e3414601fd47768feb7e932b4cd49fe77f",
    ),
    "bpmn-2.0-dc-xsd": (
        f"{SCHEMA_BASE}DC.xsd",
        "b325cd3c0d03628d5a4e10f78a1e8816b4344a2b35c459b4f5ca1a9c71097590",
    ),
    "bpmn-2.0-di-xsd": (
        f"{SCHEMA_BASE}DI.xsd",
        "62fa0d89138ac5de62152061be07c899a74e7b983c0486dc6803113e1a5f94a2",
    ),
    "bpmn-2.0-semantic-xsd": (
        f"{SCHEMA_BASE}Semantic.xsd",
        "521f69e5a1740a6a9817e213af66546b270e9f00e1a0fb616e7350c8faef83fa",
    ),
}
DATA_RESOURCES = {
    "bpmn-js-nested-subprocesses-bpmn": (
        f"{BPMN_JS_BASE}nested-subprocesses.bpmn",
        "b9227f15acfd06876d9a61488cb2984ba50eb281922ac1ae6b90873fb63c271f",
        BPMN_JS_COMMIT,
    ),
    "bpmn-js-sequence-flows-bpmn": (
        f"{BPMN_JS_BASE}sequence-flows.bpmn",
        "a7ae766a5a95816bed1691a35106f47a698b8eb2fe5698214a1e7c961d12d5c5",
        BPMN_JS_COMMIT,
    ),
    "bpmn-js-simple-bpmn": (
        f"{BPMN_JS_BASE}simple.bpmn",
        "48e0f2877bd5d1e947f424313cf6ad9822fcd852f6bb31ad6d7cda56f7c7546f",
        BPMN_JS_COMMIT,
    ),
    "bpmn-js-examples-starter-bpmn": (
        STARTER_URL,
        "985c2c317af60a00b83d62fd218b63e2949b293d612b32c50937cd1304f1aba2",
        BPMN_EXAMPLES_COMMIT,
    ),
}
RESOURCE_IDS = tuple(
    f"catalog:{NAMESPACE}/resource/{name}@{SCHEMA_COMMIT}" for name in SCHEMA_RESOURCES
)
DIGESTS = tuple(digest for _, digest in SCHEMA_RESOURCES.values())
SAMPLE = """\
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
                  id="defs" targetNamespace="urn:example:bpmn">
  <bpmn:process id="proc"/>
</bpmn:definitions>
"""
SYNTHETIC_MANIFEST = """\
catalog_version = 1
manifest_id = "synthetic/schema"
namespace = "synthetic-catalog"
manifest_revision = "1"

[resources.probe-xsd]
revision = "1"
url = "https://example.invalid/probe.xsd"
sha256 = "0000000000000000000000000000000000000000000000000000000000000000"
media_type = "application/xml"

[schemas.probe]
revision = "1"
language = "xsd"
resource = "resource/probe-xsd@1"
namespaces = ["urn:example:probe"]
closure = ["resource/probe-xsd@1"]
"""


def cid(kind: str, name: str, revision: str = "1") -> str:
    return f"catalog:{NAMESPACE}/{kind}/{name}@{revision}"


def _install_empty_transport(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake = SimpleNamespace(requests=[])

    def deny_fetch(self, url: str, *, limits: object) -> object:
        fake.requests.append(url)
        raise AssertionError(f"network fetch attempted: {url}")

    def deny_resolution(*args: object, **kwargs: object) -> object:
        raise AssertionError("network address resolution attempted")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_resolution)
    return fake


def _deny_temporary_materialization(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_materialize(self: object) -> object:
        raise AssertionError("archive materialization attempted")

    def deny_tempdir(*args: object, **kwargs: object) -> object:
        raise AssertionError("temporary directory materialization attempted")

    monkeypatch.setattr(ResolvedArchive, "materialize", deny_materialize)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_tempdir)


def _assert_schema_parses(schema) -> None:
    assert schema.mode == ParseModes.NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues


def test_tests_run_against_the_installed_catalog_distribution():
    import pyxsd_catalog

    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_generic_source_factory_returns_recursive_package_source():
    from pyxsd_catalog.catalog import source

    factory = source()
    assert isinstance(factory, PackageCatalogSource)
    assert factory.package.anchor == "pyxsd_catalog"
    assert factory.package.directory == ""
    assert factory.recursive is True
    assert factory.overrides == ()


def test_installed_catalog_discovers_bpmn_through_recursive_source():
    catalog = Catalog.discover()
    assert "installed:pyxsd-catalog:pyxsd-catalog:bpmn/schema" in catalog.sources
    schema = catalog.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "bpmn/schema"
    assert schema.provenance.manifest_path == "bpmn/manifests/schema.toml"
    assert schema.provenance.manifest_revision == "2026-12-25"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:bpmn/schema"
    assert schema.language == "xsd"
    assert str(schema.resource.to_id()) == cid("resource", "bpmn-2.0-bpmn20-xsd", SCHEMA_COMMIT)
    assert schema.namespaces == (BPMN_NS,)
    assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "bpmn")]
    assert [str(item.to_id()) for item in schema.closure] == list(RESOURCE_IDS)
    assert schema.binding is not None
    assert schema.binding.preset == "namespaced"
    assert dict(schema.binding.overrides) == {}
    assert schema.acquisition is not None
    assert schema.acquisition.origins == ("https://raw.githubusercontent.com",)
    assert schema.acquisition.max_response_bytes == 80 * 1024 * 1024
    assert schema.resolver is None and schema.extensions is None

    format_record = catalog.get(cid("format", "bpmn"))
    assert isinstance(format_record, FormatRecord)
    assert format_record.representation == "xdm-document"
    assert format_record.media_type == "application/xml"
    assert format_record.extensions == ("bpmn",)
    assert format_record.root_namespaces == (BPMN_NS,)
    assert format_record.root_local_names == ("definitions",)
    assert [str(item.to_id()) for item in format_record.suggested_schemas] == [SCHEMA_ID]


def test_bpmn_manifest_publishes_verified_schema_and_sample_resources():
    import pyxsd_catalog.bpmn

    catalog = Catalog.discover()
    for name, (url, digest) in SCHEMA_RESOURCES.items():
        record = catalog.get(cid("resource", name, SCHEMA_COMMIT))
        assert isinstance(record, ResourceRecord)
        assert record.revision == SCHEMA_COMMIT
        assert record.description.endswith(f"({SCHEMA_REVISION}).")
        assert record.url == url
        assert record.path is None
        assert record.sha256 == digest
        assert record.archive_entry is None
        assert record.entry_sha256 is None
        assert record.media_type == "application/xml"
        assert record.license == SCHEMA_LICENSE
        assert record.role == SCHEMA_ROLE
        assert record.byte_size is None
        assert record.provenance is not None
        assert record.provenance.manifest_id == "bpmn/schema"
    for name, (url, digest, revision) in DATA_RESOURCES.items():
        record = catalog.get(cid("resource", name, revision))
        assert isinstance(record, ResourceRecord)
        assert record.revision == revision
        revision_label = (
            BPMN_EXAMPLES_REVISION if revision == BPMN_EXAMPLES_COMMIT else BPMN_JS_REVISION
        )
        assert record.description.endswith(f"({revision_label}).")
        assert record.url == url
        assert record.path is None
        assert record.sha256 == digest
        assert record.archive_entry is None
        assert record.entry_sha256 is None
        assert record.media_type == "application/xml"
        assert record.license == DATA_LICENSE
        assert record.role == DATA_ROLE
        assert record.byte_size is None

    manifest_path = Path(pyxsd_catalog.bpmn.__file__).resolve().parent / "manifests" / "schema.toml"
    assert manifest_path.is_file()
    manifest = ManifestReader.read(
        manifest_path.read_bytes(),
        source_id="package:pyxsd_catalog:bpmn/manifests/schema.toml",
    )
    assert manifest.manifest_id == "bpmn/schema"
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2026-12-25"
    assert manifest.extension_data == {}
    assert manifest.aliases == {}


def test_bpmn_schema_wrapper_and_flat_manifest_are_absent():
    import importlib.resources
    import importlib.util

    import pyxsd_catalog
    import pyxsd_catalog.bpmn

    assert importlib.util.find_spec("pyxsd_catalog.bpmn.schemas") is None
    assert not hasattr(pyxsd_catalog.bpmn, "compile_schema")
    assert not hasattr(pyxsd_catalog.bpmn, "fetch_schema")
    bpmn_root = Path(pyxsd_catalog.bpmn.__file__).resolve().parent
    assert not (bpmn_root / "schemas.py").exists()
    assert (
        importlib.resources.files("pyxsd_catalog.bpmn")
        .joinpath("manifests", "schema.toml")
        .is_file()
    )
    manifests_root = Path(pyxsd_catalog.__file__).resolve().parent / "manifests"
    assert not (manifests_root / "bpmn.toml").exists()


def test_schema_source_declares_closure_binding_and_acquisition(tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == list(RESOURCE_IDS)
    assert source.binding.preset == "namespaced"
    assert dict(source.binding.overrides) == {}
    assert source.acquisition is not None
    assert source.acquisition.origins == ("https://raw.githubusercontent.com",)
    assert source.acquisition.max_response_bytes == 80 * 1024 * 1024
    assert source.resolver is None
    assert source.extensions is None
    assert not cache.exists()


def test_explicit_fetch_then_offline_compile(tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert all(item.archive is None for item in fetched)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert source.compile() is schema
    assert catalog.schema_source(SCHEMA_ID, cache_root=str(cache)).compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []


def test_compile_allows_explicit_network_from_empty_cache(tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "ondemand"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    schema = source.compile(allow_network=True)
    _assert_schema_parses(schema)
    assert source.compile(allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []
    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []


def test_compile_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    catalog = Catalog.discover()
    cache = tmp_path / "empty"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert not cache.exists()


def test_synthetic_nested_manifest_is_discovered_without_factory_edit(tmp_path):
    import pyxsd_catalog

    installed_package = Path(pyxsd_catalog.__file__).resolve().parent
    site = tmp_path / "site"
    copied = site / "pyxsd_catalog"
    shutil.copytree(
        installed_package,
        copied,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    manifest = copied / "synthetic" / "manifests" / "schema.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(SYNTHETIC_MANIFEST, encoding="utf-8")
    ignored_asset = copied / "synthetic" / "assets" / "ignored.toml"
    ignored_asset.parent.mkdir(parents=True)
    ignored_asset.write_text("this is not valid toml [[[", encoding="utf-8")

    script = textwrap.dedent(
        """
        import json
        import sys
        from pathlib import Path

        site = Path(sys.argv[1]).resolve()
        sys.path.insert(0, str(site))

        import pyxsd_catalog
        from pyxsd.catalog import Catalog, PackageCatalogSource
        from pyxsd_catalog.catalog import source

        assert Path(pyxsd_catalog.__file__).resolve().is_relative_to(site)
        factory = source()
        assert isinstance(factory, PackageCatalogSource)
        assert factory.recursive is True
        catalog = Catalog.discover()
        assert not any(
            name == "pyxsd_catalog.bpmn" or name.startswith("pyxsd_catalog.bpmn.")
            for name in sys.modules
        )
        assert not any(
            name == "pyxsd_catalog.adapters" or name.startswith("pyxsd_catalog.adapters.")
            for name in sys.modules
        )
        print(
            json.dumps(
                {
                    "sources": list(catalog.sources),
                    "names": sorted(
                        str(record_id) for record_id in catalog.records
                    ),
                }
            )
        )
        """
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script, str(site)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert "installed:pyxsd-catalog:pyxsd-catalog:bpmn/schema" in payload["sources"]
    assert "installed:pyxsd-catalog:pyxsd-catalog:synthetic/schema" in payload["sources"]
    assert SCHEMA_ID in payload["names"]
    assert "catalog:synthetic-catalog/schema/probe@1" in payload["names"]
    assert "catalog:synthetic-catalog/resource/probe-xsd@1" in payload["names"]
