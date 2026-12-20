"""Direct OpenDRIVE 1.4, 1.5, and 1.7 schema acquisition and offline proofs.

These tests use the real pinned ASAM OpenDRIVE schemas through the public
catalog policy. Each variant selects exactly its own closure: 1.4H and 1.5M
are standalone entry schemas, while the 1.7.0 core includes six companion
modules by relative location that resolve through declared catalog resource
URLs. After acquisition, the default transport is replaced with an empty fake
and archive materialization is denied, so offline compilation can only read
verified bytes from the catalog store.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import ResolvedArchive, ResourceUnavailable
from pyxsd_catalog import opendrive
from pyxsd_catalog.opendrive import schemas as opendrive_schemas

COMMIT = "8baf0a5ccd8d7867427d66c874d713af1d8e3491"
CLOSURES = {
    "1.4": (f"catalog:pyxsd.official/resource/opendrive-1.4h-xsd@{COMMIT}",),
    "1.5": (f"catalog:pyxsd.official/resource/opendrive-1.5m-xsd@{COMMIT}",),
    "1.7": (
        f"catalog:pyxsd.official/resource/opendrive-1.7-core-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-junction-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-lane-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-object-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-railroad-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-road-xsd@{COMMIT}",
        f"catalog:pyxsd.official/resource/opendrive-1.7-signal-xsd@{COMMIT}",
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
VARIANTS = ("1.4", "1.5", "1.7")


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


@pytest.mark.parametrize("variant", VARIANTS)
def test_fetch_schema_then_compile_offline(variant, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    fetched = opendrive.fetch_schema(variant, cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(CLOSURES[variant])
    assert [item.digest for item in fetched] == list(DIGESTS[variant])
    assert all(item.archive is None for item in fetched)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = opendrive.compile_schema(variant, cache_root=cache)
    _assert_schema_parses(schema, variant)
    assert fake.requests == []

    assert opendrive.compile_schema(variant, cache_root=cache) is schema
    assert opendrive.compile_schema(variant, cache_root=str(cache)) is schema
    fresh = opendrive.compile_schema(variant, cache_root=cache, fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh, variant)
    assert fake.requests == []

    assert [str(item.record_id) for item in opendrive.fetch_schema(variant, cache_root=cache)] == (
        list(CLOSURES[variant])
    )
    assert fake.requests == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_compile_schema_allows_network_only_for_requested_variant(variant, tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    schema = opendrive.compile_schema(variant, cache_root=cache, allow_network=True)
    _assert_schema_parses(schema, variant)
    assert opendrive.compile_schema(variant, cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = opendrive.compile_schema(variant, cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline, variant)
    assert fake.requests == []

    assert [str(item.record_id) for item in opendrive.fetch_schema(variant, cache_root=cache)] == (
        list(CLOSURES[variant])
    )
    assert fake.requests == []

    for other in VARIANTS:
        if other == variant:
            continue
        with pytest.raises(ResourceUnavailable):
            opendrive.compile_schema(other, cache_root=cache)
    assert fake.requests == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_compile_schema_without_network_never_fetches_missing_resources(
    variant, tmp_path, monkeypatch
):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        opendrive.compile_schema(variant, cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_default_variant_is_1_7_and_unknown_variants_are_rejected(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    fetched = opendrive.fetch_schema(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(CLOSURES["1.7"])
    assert [item.digest for item in fetched] == list(DIGESTS["1.7"])

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = opendrive.compile_schema(cache_root=cache)
    _assert_schema_parses(schema, "1.7")
    assert schema is opendrive.compile_schema("1.7", cache_root=cache)
    assert schema is opendrive.compile_schema(variant="1.7", cache_root=cache)
    assert fake.requests == []

    for unknown in ("1.6", "1.7.0", "1.4H", "", None, 1.7):
        with pytest.raises(KeyError):
            opendrive.compile_schema(unknown, cache_root=cache)
        with pytest.raises(KeyError):
            opendrive.fetch_schema(unknown, cache_root=cache)
    assert fake.requests == []


def test_schema_operations_expose_exact_signatures():
    fetch_signature = inspect.signature(opendrive.fetch_schema)
    assert list(fetch_signature.parameters) == ["variant", "cache_root", "refresh"]
    assert fetch_signature.parameters["variant"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert fetch_signature.parameters["variant"].default == "1.7"
    for name, default in (("cache_root", None), ("refresh", False)):
        parameter = fetch_signature.parameters[name]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
        assert parameter.default is default

    compile_signature = inspect.signature(opendrive.compile_schema)
    assert list(compile_signature.parameters) == ["variant", "cache_root", "allow_network", "fresh"]
    assert compile_signature.parameters["variant"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert compile_signature.parameters["variant"].default == "1.7"
    for name, default in (("cache_root", None), ("allow_network", False), ("fresh", False)):
        parameter = compile_signature.parameters[name]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
        assert parameter.default is default

    assert not hasattr(opendrive_schemas, "materialize")
    assert not hasattr(opendrive_schemas, "_localize")
