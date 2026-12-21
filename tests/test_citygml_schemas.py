"""Direct CityGML 2.0 schema acquisition and offline compilation proofs.

These tests use the real pinned CityGML 2.0 archive, GML 3.1.1 modules, W3C
XML/XLink schemas, OASIS xAL schema, and packaged OASIS mapping through the
public catalog policy. CityGML's absolute legacy URLs resolve only through the
pinned OASIS mapping; relative GML includes resolve against declared catalog
resource URLs. After acquisition, the default transport is replaced with an
empty fake and archive materialization is denied, so offline compilation proves
that both reference kinds read only declared verified resources with zero
requests.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from conftest import seed_components
from pyxsd import HttpClientTransport, ParseModes, Schema
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    ResolvedArchive,
    ResourceCache,
    ResourceLimits,
    ResourceUnavailable,
    VerifiedResourceStore,
)
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy
from pyxsd_catalog import citygml
from pyxsd_catalog.citygml import schemas as citygml_schemas

ARCHIVE = "2012-03-09"
COMMON = "2026-11-03"
ARCHIVE_NAMES = (
    "citygml-2.0-building-xsd",
    "citygml-2.0-citygmlbase-xsd",
    "citygml-2.0-appearance-xsd",
    "citygml-2.0-bridge-xsd",
    "citygml-2.0-cityfurniture-xsd",
    "citygml-2.0-cityobjectgroup-xsd",
    "citygml-2.0-noise-ade-xsd",
    "citygml-2.0-robotics-stdop-xsd",
    "citygml-2.0-robotics-unr-xsd",
    "citygml-2.0-generics-xsd",
    "citygml-2.0-landuse-xsd",
    "citygml-2.0-profile-base-xsd",
    "citygml-2.0-relief-xsd",
    "citygml-2.0-texturedsurface-xsd",
    "citygml-2.0-transportation-xsd",
    "citygml-2.0-tunnel-xsd",
    "citygml-2.0-vegetation-xsd",
    "citygml-2.0-waterbody-xsd",
    "citygml-2.0-xal-xsd",
)
COMMON_NAMES = (
    "citygml-w3c-xlink-xsd",
    "citygml-w3c-xml-2001-xsd",
    "citygml-w3c-xml-2009-01-xsd",
    "citygml-oasis-xal-xsd",
    "citygml-gml-basictypes-xsd",
    "citygml-gml-coordinateoperations-xsd",
    "citygml-gml-coordinatereferencesystems-xsd",
    "citygml-gml-coordinatesystems-xsd",
    "citygml-gml-coverage-xsd",
    "citygml-gml-dataquality-xsd",
    "citygml-gml-datums-xsd",
    "citygml-gml-defaultstyle-xsd",
    "citygml-gml-dictionary-xsd",
    "citygml-gml-direction-xsd",
    "citygml-gml-dynamicfeature-xsd",
    "citygml-gml-feature-xsd",
    "citygml-gml-geometryaggregates-xsd",
    "citygml-gml-geometrybasic0d1d-xsd",
    "citygml-gml-geometrybasic2d-xsd",
    "citygml-gml-geometrycomplexes-xsd",
    "citygml-gml-geometryprimitives-xsd",
    "citygml-gml-gml-xsd",
    "citygml-gml-gmlbase-xsd",
    "citygml-gml-grids-xsd",
    "citygml-gml-measures-xsd",
    "citygml-gml-observation-xsd",
    "citygml-gml-referencesystems-xsd",
    "citygml-gml-temporal-xsd",
    "citygml-gml-temporalreferencesystems-xsd",
    "citygml-gml-temporaltopology-xsd",
    "citygml-gml-topology-xsd",
    "citygml-gml-units-xsd",
    "citygml-gml-valueobjects-xsd",
    "citygml-gml-smil20-language-xsd",
    "citygml-gml-smil20-xsd",
)
RESOURCE_IDS = (
    *(f"catalog:pyxsd.official/resource/{name}@{ARCHIVE}" for name in ARCHIVE_NAMES),
    *(f"catalog:pyxsd.official/resource/{name}@{COMMON}" for name in COMMON_NAMES),
    "catalog:pyxsd.official/resource/citygml-oasis-catalog@1",
)
DIGESTS = (
    "906c8f7ed29ed6352b8d1372661a80de113794c938c4a0865ef2d7bdb38e7d15",
    "f87fe8de043a835ca6dedef7d198ac53fbe0aa8d6496b4d230145c765f38f431",
    "4199977b3c2775f7382cb49820a05d65270261fdbcf96ec40e196d1165d25eb3",
    "9fd548e0e20d1c47973f04ef40721cac82160e766ed2ee36bc5a4f2c5a656cb6",
    "4acc55c502ede8d009b589a7f7a9a173d113730a903c36a744463e99e2ee253f",
    "abdbab7e0ce8b475c4b1f6e7086eecea8b6df6ca29daa0b0e90b3d55894e5936",
    "0b29b57df6e6f527a5514e4b30d8c1f716a946966a2621544dba56758ca7e785",
    "e1c37a90455807ccd3becc9f56be9db1934e5fc0c580d5eef33c17c5b4c0b41b",
    "7c4bb2e3b7c159194aa67fa0d61b85716a15ae4785c8a3c6cd14e192b4cc3665",
    "47b8bd89589ef221c3b97fe7a707cd867a14fa299010be8f27e99e0970c12d29",
    "f98bdec0bc3ab81cc89e1574ffa7e0244042a4bae409ac9a971bed09c3247d8d",
    "a511ec64ec364134fbcc2ebe0958c87289ac318490e6e539aa2b38fc4bcc6e68",
    "9cafca7d53f9d0fd9f2991fcb6d1abd527dcb6bd8394c01c977834c5ce2343fc",
    "af9b0e17621afd64758926432ec52715ac8369acc9e0ac353650892cb555bf0f",
    "61623e4c11dc0dc914ba905cb797481d2bbd2e512ea35094a55b0f3527c52369",
    "e340351793ed8db7e980a89a632468ef41fa16ba2a57ea58535373d7db060dc9",
    "c9b3d43504399876d94d124c5f7af7f811c3259795ff69888a9d90aa619b2864",
    "150ffcbb3c822236741e9efb60612ce05f8d5db96b911ab2f808cbc493992b16",
    "c180d378496dd41551c64e0cd4a66ea323855f6de85018e05ab8114dbfa562f5",
    "c3dbbaa28b884377ecd4a6c49d1f12566d8227cb0dce8ced10c0f66f8fa266e3",
    "61960fb3131e38022caad5360e2f33a3382578ab3c80cd58bd74320ede61b20c",
    "cc701736c42cc64126fad063bb95f94484b5de3b5f808a86ea098b0957aff829",
    "cc8353e803f2ccb594cea247b00935477d672f2c5b5affc95a04cb3721a50f0e",
    "1ad3ab76ce16b5d272d3b2adad25144eef5c340dcf4709f360ecbc092dc9111e",
    "31e238a7625bb6f08d3b7f2d8cadd3817e0ccb269279ce0d4134d5848ad824b3",
    "5d194502380d66f6750c481f68ffbabefb4a8790dbebb4e3047135a871b29f83",
    "ba5d4d351d1ecc275abaa88bc3f4e263526e869056ec8d11b6b4cfa6cf1eb5fd",
    "68f46c8de0c0ccd9ccd02b0f490117edc2ca8d57c0609796173f2f4c658dabb3",
    "5e0398809ebf1885b04f413df12569a7eddc7773975db1ad3e57329b844a8151",
    "68b341e83a6b7132e1ee63f8fcffadc5125a2bdbdda2e7d1a5611d8162ae4649",
    "365b26485e119440901a25dd46886de12cfd2b0f27d8b465f1c506afa275d5a3",
    "0c031a4cf085a1e495a85762172a13c5221c25af23007b3328f95ecc63601b79",
    "6dcede87a2fec8d9daa1fcd605a5596481c528147990ca0856c33e60bee066f7",
    "a17d6b052cb75ed6b342f9d7526b642daf31b715e588bc3b72cb0068a18b6afe",
    "36dd578e74bfc913e7b8f78e1003a98bbabaadb693ea7d577dcb7ae8b5d86806",
    "b438f20abb5697b87d68979c44021117a859bbb8f0bdf44488c68bfc8145ca2b",
    "addfe8997866b9b19e06dcab4c36ec99a23cc352c9d66ca0c0dbac9b245d8421",
    "f70d60629adf0e6cb17a735c0aa1367d4073458822c4a89e1034cfffebd050a9",
    "2ce094104fa5bde175fe1246e2c2612ae16862bd730b16896e04146954f7cb3d",
    "298d359d83610e0c0efd4ae14bdd3d38ab6167e08b065bfb72e66a209cac70fe",
    "b7fcaf63660b8f9505c383edaf7ed4aa25d0750129eeb3819e1654dd996ff755",
    "5853e7faf42272adeb8dea0c7739243fc5221228dd4ac2f16ea4eaf30ac67709",
    "184a953eb4ee6bfe17c62e2a407446af602782d167916f1b7b2c0529f22114cd",
    "c53bf83033bf989baa6ca50d956a46f90b23862ae2463879b9051d779ecdfaec",
    "000a77173d4979e2cad9d696d173abad2d30c807e197f2cf05c45dc9e294187d",
    "d07424782a210b1719e3131a104a1f95dbd84ee789a9e8fed4f7d2a6c11c2b57",
    "208f43442ebcf91666885396d2cac5dc06cb8da880a30bf26902d56fe2acbfe3",
    "a849439f6cf97b6f1ddc5ec6d0eace9d96d234cd6003277eab6787855b330e6e",
    "c507feed9f9393e616c887189a6ad4dfb227e0cb51d9410a2f80dce395266925",
    "08cbe50aa848765dfecda183106a91cc533e9615f46e0feebcc9d6d03d9ab23e",
    "d7044a7aac4f4ed239dc5d6075cb9d8ce3cbf821472fb9bc3ac0007037052055",
    "3e2eb6a488ec4ed70089b9ec8edc0d830305dd5efc8c754b6dec57566332679d",
    "71a6af850b0701b34c594ba749ed42ce621cf669b3cb0ec339ce9dd254314787",
    "3e5224ef365247c202680e64d8e7bba4882697bc38442bbb883a8dd12cb86315",
    "61429ece6d881b9cad87a01c419ff847b39a45fc9ab2d7bc99b97c720ba7091d",
)
CORE = "http://www.opengis.net/citygml/2.0"
BLDG = "http://www.opengis.net/citygml/building/2.0"
GML = "http://www.opengis.net/gml"
SAMPLE = """\
<?xml version="1.0" encoding="UTF-8"?>
<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0"
                xmlns:bldg="http://www.opengis.net/citygml/building/2.0"
                xmlns:gml="http://www.opengis.net/gml">
  <gml:name>Example</gml:name>
  <core:cityObjectMember>
    <bldg:Building gml:id="b1">
      <gml:name>House</gml:name>
      <bldg:function>1000</bldg:function>
    </bldg:Building>
  </core:cityObjectMember>
</core:CityModel>
"""
INVALID = SAMPLE.replace("</bldg:Building>", "<bldg:unknownElement/></bldg:Building>")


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


def _assert_schema_parses(schema):
    assert schema.mode == ParseModes.NAMESPACED
    assert all(issue.phase == "schema" for issue in schema.report.issues)
    document = schema.parse(StringIO(SAMPLE))
    assert type(document.root).__name__ == "CityModelType"
    assert not [issue for issue in document.report.issues if issue.phase != "schema"]
    building = document.to_dict(typed=False)[f"{{{CORE}}}cityObjectMember"][f"{{{BLDG}}}Building"]
    assert building[f"@{{{GML}}}id"] == "b1"
    assert building[f"{{{BLDG}}}function"] == "1000"
    bad = schema.parse(StringIO(INVALID))
    instance = [issue for issue in bad.report.issues if issue.phase != "schema"]
    assert [issue.code for issue in instance] == ["unexpected-element"]
    return document


def _seed_local_components(cache) -> None:
    store = VerifiedResourceStore(ResourceCache(cache))
    seed_components(Catalog.discover(), store)


def _offline_policy(cache) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        Catalog.discover(),
        RemoteResourcePolicy(
            allowed_origins=citygml_schemas.ORIGINS,
            limits=RemoteLimits(response_bytes=citygml_schemas.SOURCE_BYTES),
        ),
        store=VerifiedResourceStore(
            ResourceCache(cache),
            ResourceLimits(source_bytes=citygml_schemas.SOURCE_BYTES),
        ),
        fetch_mode=FetchMode.OFFLINE,
    )


def test_fetch_schema_then_compile_offline_with_oasis_mappings(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    _seed_local_components(cache)
    fetched = citygml.fetch_schema(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert fetched[0].archive_entry == "citygml/building/2.0/building.xsd"
    assert fetched[-1].archive_entry is None

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = citygml.compile_schema(cache_root=cache)
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert citygml.compile_schema(cache_root=cache) is schema
    assert citygml.compile_schema(cache_root=str(cache)) is schema
    fresh = citygml.compile_schema(cache_root=cache, fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in citygml.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []

    with pytest.raises(ResourceUnavailable) as caught:
        Schema.compile(
            citygml_schemas.SCHEMA_ID,
            mode=citygml_schemas.MODE,
            resource_policy=_offline_policy(cache),
        )
    assert "http://schemas.opengis.net/gml/3.1.1/base/gml.xsd" in (caught.value.remediation.summary)
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    _seed_local_components(cache)
    schema = citygml.compile_schema(cache_root=cache, allow_network=True)
    _assert_schema_parses(schema)
    assert citygml.compile_schema(cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = citygml.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in citygml.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        citygml.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(citygml.fetch_schema)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(citygml.compile_schema)
    assert list(compile_signature.parameters) == ["cache_root", "allow_network", "fresh"]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False

    assert not hasattr(citygml_schemas, "ENTRIES")
    assert not hasattr(citygml_schemas, "materialize")
    assert not hasattr(citygml_schemas, "_localize")
    for call in (
        lambda: citygml.compile_schema("1.7"),
        lambda: citygml.compile_schema(variant="1.7"),
        lambda: citygml.fetch_schema("1.7"),
        lambda: citygml.fetch_schema(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
