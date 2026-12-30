"""Installed OpenDRIVE variant discovery and declarative schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise the
three separate versioned OpenDRIVE schema records through the public
:class:`~pyxsd.catalog.SchemaSource` interface. Each variant selects exactly
its own ordered closure: 1.4H and 1.5M are standalone entry schemas, while the
1.7.0 core includes six companion modules by relative location that resolve
through declared catalog resource URLs. After explicit acquisition, the
default transport is replaced with an empty fake and archive materialization
is denied, so offline compilation can only read verified bytes from the
catalog store.
"""

from __future__ import annotations

import importlib.resources
import importlib.util
import inspect
import socket
import sys
import tempfile
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    Catalog,
    FormatRecord,
    ManifestReader,
    ResolvedArchive,
    ResourceRecord,
    ResourceUnavailable,
    SchemaRecord,
    SchemaSource,
)
from pyxsd_catalog import opendrive

NAMESPACE = "pyxsd-catalog"
SCHEMA_COMMIT = "8baf0a5ccd8d7867427d66c874d713af1d8e3491"
SCHEMA_BASE = (
    f"https://raw.githubusercontent.com/asam-ev/qc-opendrive/{SCHEMA_COMMIT}/qc_opendrive/schema/"
)
SCHEMA_LICENSE = "MPL-2.0 (mirror); schemas Copyright ASAM e.V."
SCHEMA_ROLE = "ASAM OpenDRIVE XSDs from ASAM's own repository: 1.4H, 1.5M, and the 1.7.0 module set"
SCHEMA_REVISION = f"asam-ev/qc-opendrive @ {SCHEMA_COMMIT}"
CARLA_COMMIT = "5929b67cc414b611b701ad251fe1e6d30f465bba"
CARLA_BASE = (
    "https://raw.githubusercontent.com/carla-simulator/opendrive-test-files/"
    f"{CARLA_COMMIT}/OpenDrive/"
)
ESMINI_COMMIT = "d1d4423bf1104473840f59855a3b12bd6618a170"
ESMINI_BASE = f"https://raw.githubusercontent.com/esmini/esmini/{ESMINI_COMMIT}/resources/xodr/"
DATA_LICENSE = "MIT (CARLA files); MPL-2.0 (esmini files)"
DATA_ROLE = (
    "Real road networks: CARLA Town01/Town02 (v1.4, dense junctions) and esmini "
    "feature demos (spirals, paramPoly3, elevation)"
)
CARLA_REVISION = f"carla-simulator/opendrive-test-files @ {CARLA_COMMIT}"
ESMINI_REVISION = f"esmini/esmini @ {ESMINI_COMMIT}"
SCHEMA_RESOURCES = {
    "opendrive-1.4h-xsd": (
        f"{SCHEMA_BASE}1.4/OpenDRIVE_1.4H.xsd",
        "4faba810eee3a31baa5b226f26ea57f35fcb5046159567a84a621c410f6626e2",
        "OpenDRIVE_1.4H.xsd",
    ),
    "opendrive-1.5m-xsd": (
        f"{SCHEMA_BASE}1.5/OpenDRIVE_1.5M.xsd",
        "c72d012accbd0c6a2462af15c21cc395238a46bad248425c3c384b5223b22f71",
        "OpenDRIVE_1.5M.xsd",
    ),
    "opendrive-1.7-core-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_core.xsd",
        "cbcd9400f222435ca6cf62f9a57d5ef72dff7b54313b697dc47d4d54da047aa6",
        "opendrive_17_core.xsd",
    ),
    "opendrive-1.7-junction-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_junction.xsd",
        "0368e5b29f1c6ad4bcfc7f36477b64a63dadfc3e2f45daa88e7498fb6c35e7e6",
        "opendrive_17_junction.xsd",
    ),
    "opendrive-1.7-lane-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_lane.xsd",
        "58eb512802282d5f1b9ad5c23f16382867ca426ccedea9c45382ba26a1c40de2",
        "opendrive_17_lane.xsd",
    ),
    "opendrive-1.7-object-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_object.xsd",
        "e0a73391a5184450a98f1784d1a10a7db1d8eda09ad88e707ea6abc90c611a7a",
        "opendrive_17_object.xsd",
    ),
    "opendrive-1.7-railroad-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_railroad.xsd",
        "90752714e6958cba306dff2b94dc0cc9551733ced1a6b2041b8a55f0645bfb56",
        "opendrive_17_railroad.xsd",
    ),
    "opendrive-1.7-road-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_road.xsd",
        "f988a164ec5549eb8c152e7a6c0503c862af3fdb83e9ae388cf8e1e21f774df6",
        "opendrive_17_road.xsd",
    ),
    "opendrive-1.7-signal-xsd": (
        f"{SCHEMA_BASE}1.7.0/opendrive_17_signal.xsd",
        "33d06647acd07369a4ba8cd8bab25dc88c7af746f590a7938372ead901182345",
        "opendrive_17_signal.xsd",
    ),
}
DATA_RESOURCES = {
    "opendrive-carla-town01-xodr": (
        f"{CARLA_BASE}Town01.xodr",
        "15794f0dff5911837e6059ed628618ad666b3526748b698c0be25cdef7b27f70",
        CARLA_COMMIT,
        CARLA_REVISION,
        "Town01.xodr",
    ),
    "opendrive-carla-town02-xodr": (
        f"{CARLA_BASE}Town02.xodr",
        "a6f47c763e09cdf34e759540eef8ef9399e2d899d8eaa33054a5203bceb5494b",
        CARLA_COMMIT,
        CARLA_REVISION,
        "Town02.xodr",
    ),
    "opendrive-esmini-curves-elevation-xodr": (
        f"{ESMINI_BASE}curves_elevation.xodr",
        "f1c6ea2c39dc979b87bcae2bec36d6c5dddde7ccfe04f1205d7e670c4af6ab9e",
        ESMINI_COMMIT,
        ESMINI_REVISION,
        "curves_elevation.xodr",
    ),
    "opendrive-esmini-fabriksgatan-xodr": (
        f"{ESMINI_BASE}fabriksgatan.xodr",
        "dbb33d400c90845092275d7e4b4ffef336cc2599215e64b66b1b579756129a67",
        ESMINI_COMMIT,
        ESMINI_REVISION,
        "fabriksgatan.xodr",
    ),
    "opendrive-esmini-soderleden-xodr": (
        f"{ESMINI_BASE}soderleden.xodr",
        "1ddfb98678f31521ceb2d9015fc5e35e78f30d636e8932752a0be8cc07fbc05e",
        ESMINI_COMMIT,
        ESMINI_REVISION,
        "soderleden.xodr",
    ),
}
CLOSURES = {
    "1.4": (f"catalog:{NAMESPACE}/resource/opendrive-1.4h-xsd@{SCHEMA_COMMIT}",),
    "1.5": (f"catalog:{NAMESPACE}/resource/opendrive-1.5m-xsd@{SCHEMA_COMMIT}",),
    "1.7": (
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-core-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-junction-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-lane-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-object-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-railroad-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-road-xsd@{SCHEMA_COMMIT}",
        f"catalog:{NAMESPACE}/resource/opendrive-1.7-signal-xsd@{SCHEMA_COMMIT}",
    ),
}
DIGESTS = {
    "1.4": ("4faba810eee3a31baa5b226f26ea57f35fcb5046159567a84a621c410f6626e2",),
    "1.5": ("c72d012accbd0c6a2462af15c21cc395238a46bad248425c3c384b5223b22f71",),
    "1.7": (
        "cbcd9400f222435ca6cf62f9a57d5ef72dff7b54313b697dc47d4d54da047aa6",
        "0368e5b29f1c6ad4bcfc7f36477b64a63dadfc3e2f45daa88e7498fb6c35e7e6",
        "58eb512802282d5f1b9ad5c23f16382867ca426ccedea9c45382ba26a1c40de2",
        "e0a73391a5184450a98f1784d1a10a7db1d8eda09ad88e707ea6abc90c611a7a",
        "90752714e6958cba306dff2b94dc0cc9551733ced1a6b2041b8a55f0645bfb56",
        "f988a164ec5549eb8c152e7a6c0503c862af3fdb83e9ae388cf8e1e21f774df6",
        "33d06647acd07369a4ba8cd8bab25dc88c7af746f590a7938372ead901182345",
    ),
}
VARIANTS = ("1.4", "1.5", "1.7")
SAMPLE = """\
<?xml version="1.0"?>
<OpenDRIVE>
  <header revMajor="1" revMinor="{minor}" name="test"/>
  <road name="r1" length="10.0" id="1" junction="-1">
    <planView>
      <geometry s="0.0" x="0.0" y="0.0" hdg="0.0" length="10.0">
        <line/>
      </geometry>
    </planView>
    <lanes>
      <laneSection s="0.0">
        <center><lane id="0" type="none"/></center>
        <right>
          <lane id="-1" type="driving">
            <width sOffset="0.0" a="3.5" b="0.0" c="0.0" d="0.0"/>
          </lane>
        </right>
      </laneSection>
    </lanes>
  </road>
</OpenDRIVE>
"""


def schema_id(variant: str) -> str:
    return f"catalog:{NAMESPACE}/schema/opendrive-{variant}@1"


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


def _assert_schema_parses(schema, variant: str):
    assert schema.mode == ParseModes.LAX
    assert all(issue.phase == "schema" for issue in schema.report.issues)
    document = schema.parse(StringIO(SAMPLE.format(minor=variant.split(".")[1])))
    assert not [issue for issue in document.report.issues if issue.phase != "schema"]
    payload = document.to_dict(typed=False)
    assert payload["header"]["@revMajor"] == "1"
    assert payload["header"]["@revMinor"] == variant.split(".")[1]
    assert payload["road"]["@name"] == "r1"
    assert payload["road"]["lanes"]["laneSection"]["right"]["lane"]["width"]["@a"] == "3.5"
    return document


def test_tests_run_against_the_installed_catalog_distribution():
    import pyxsd_catalog

    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_opendrive_through_recursive_source():
    catalog = Catalog.discover()
    assert "installed:pyxsd-catalog:pyxsd-catalog:opendrive/schema" in catalog.sources
    for variant in VARIANTS:
        schema = catalog.get(schema_id(variant))
        assert isinstance(schema, SchemaRecord)
        assert schema.namespace == NAMESPACE
        assert schema.provenance is not None
        assert schema.provenance.manifest_id == "opendrive/schema"
        assert schema.provenance.manifest_path == "opendrive/manifests/schema.toml"
        assert schema.provenance.manifest_revision == "2026-12-25"
        assert (
            schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:opendrive/schema"
        )
        assert schema.language == "xsd"
        assert schema.namespaces == ()
        assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "opendrive")]
        assert [str(item.to_id()) for item in schema.closure] == list(CLOSURES[variant])
        assert schema.binding is not None
        assert schema.binding.preset == "lax"
        assert dict(schema.binding.overrides) == {}
        assert schema.acquisition is not None
        assert schema.acquisition.origins == ("https://raw.githubusercontent.com",)
        assert schema.acquisition.max_response_bytes == 80 * 1024 * 1024
        assert schema.resolver is None and schema.extensions is None

    entry = catalog.get(schema_id("1.4"))
    assert str(entry.resource.to_id()) == CLOSURES["1.4"][0]
    entry = catalog.get(schema_id("1.5"))
    assert str(entry.resource.to_id()) == CLOSURES["1.5"][0]
    entry = catalog.get(schema_id("1.7"))
    assert str(entry.resource.to_id()) == CLOSURES["1.7"][0]

    opendrive = catalog.get(cid("format", "opendrive"))
    assert isinstance(opendrive, FormatRecord)
    assert opendrive.representation == "xdm-document"
    assert opendrive.media_type == "application/xml"
    assert opendrive.extensions == ("xodr",)
    assert opendrive.root_namespaces == ()
    assert opendrive.root_local_names == ("OpenDRIVE",)
    assert [str(item.to_id()) for item in opendrive.suggested_schemas] == [
        schema_id("1.4"),
        schema_id("1.5"),
        schema_id("1.7"),
    ]


def test_opendrive_manifest_publishes_verified_schema_and_sample_resources():
    import pyxsd_catalog

    catalog = Catalog.discover()
    for name, (url, digest, filename) in SCHEMA_RESOURCES.items():
        record = catalog.get(cid("resource", name, SCHEMA_COMMIT))
        assert isinstance(record, ResourceRecord)
        assert record.revision == SCHEMA_COMMIT
        assert filename in record.description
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
    for name, (url, digest, revision, revision_label, filename) in DATA_RESOURCES.items():
        record = catalog.get(cid("resource", name, revision))
        assert isinstance(record, ResourceRecord)
        assert record.revision == revision
        assert filename in record.description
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

    resource_names = {
        str(record.id).split("/resource/", 1)[1].split("@", 1)[0]
        for record in catalog.records.values()
        if isinstance(record, ResourceRecord) and "/resource/opendrive-" in str(record.id)
    }
    assert resource_names == set(SCHEMA_RESOURCES) | set(DATA_RESOURCES)
    assert not any("1.6" in name or "1.8" in name or "1.9" in name for name in resource_names)

    manifest_path = (
        Path(pyxsd_catalog.opendrive.__file__).resolve().parent / "manifests" / "schema.toml"
    )
    assert manifest_path.is_file()
    manifest = ManifestReader.read(
        manifest_path.read_bytes(),
        source_id="package:pyxsd_catalog:opendrive/manifests/schema.toml",
    )
    assert manifest.manifest_id == "opendrive/schema"
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2026-12-25"
    assert manifest.extension_data == {}
    assert manifest.aliases == {}


def test_opendrive_schema_wrapper_and_flat_manifest_are_absent():
    import pyxsd_catalog

    assert importlib.util.find_spec("pyxsd_catalog.opendrive.schemas") is None
    assert not hasattr(opendrive, "compile_schema")
    assert not hasattr(opendrive, "fetch_schema")
    opendrive_root = Path(opendrive.__file__).resolve().parent
    assert not (opendrive_root / "schemas.py").exists()
    assert (
        importlib.resources.files("pyxsd_catalog.opendrive")
        .joinpath("manifests", "schema.toml")
        .is_file()
    )
    manifests_root = Path(pyxsd_catalog.__file__).resolve().parent / "manifests"
    assert not (manifests_root / "opendrive.toml").exists()
    assert "variant" not in inspect.signature(Catalog.schema_source).parameters
    for method in (SchemaSource.fetch, SchemaSource.compile):
        assert "variant" not in inspect.signature(method).parameters


def test_schema_source_declares_closure_binding_and_acquisition(tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    for variant in VARIANTS:
        source = catalog.schema_source(schema_id(variant), cache_root=cache)
        assert isinstance(source, SchemaSource)
        assert str(source.record.id) == schema_id(variant)
        assert source.schema is source.record
        assert [str(item.id) for item in source.closure] == list(CLOSURES[variant])
        assert source.binding.preset == "lax"
        assert dict(source.binding.overrides) == {}
        assert source.acquisition is not None
        assert source.acquisition.origins == ("https://raw.githubusercontent.com",)
        assert source.acquisition.max_response_bytes == 80 * 1024 * 1024
        assert source.resolver is None
        assert source.extensions is None
        assert not cache.exists()


@pytest.mark.parametrize("variant", VARIANTS)
def test_fetch_schema_then_compile_offline(variant, tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = catalog.schema_source(schema_id(variant), cache_root=cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == list(CLOSURES[variant])
    assert [item.digest for item in fetched] == list(DIGESTS[variant])
    assert all(item.archive is None for item in fetched)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_schema_parses(schema, variant)
    assert fake.requests == []

    assert source.compile() is schema
    assert catalog.schema_source(schema_id(variant), cache_root=str(cache)).compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh, variant)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(CLOSURES[variant])
    assert fake.requests == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_compile_schema_allows_network_only_for_requested_variant(variant, tmp_path, monkeypatch):
    catalog = Catalog.discover()
    cache = tmp_path / "ondemand"
    source = catalog.schema_source(schema_id(variant), cache_root=cache)
    schema = source.compile(allow_network=True)
    _assert_schema_parses(schema, variant)
    assert source.compile(allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline, variant)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(CLOSURES[variant])
    assert fake.requests == []

    for other in VARIANTS:
        if other == variant:
            continue
        other_source = catalog.schema_source(schema_id(other), cache_root=cache)
        with pytest.raises(ResourceUnavailable):
            other_source.compile()
    assert fake.requests == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_compile_schema_without_network_never_fetches_missing_resources(
    variant, tmp_path, monkeypatch
):
    fake = _install_empty_transport(monkeypatch)
    catalog = Catalog.discover()
    cache = tmp_path / "empty"
    source = catalog.schema_source(schema_id(variant), cache_root=cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert not cache.exists()
