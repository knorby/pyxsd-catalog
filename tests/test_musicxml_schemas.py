"""Direct MusicXML 4.0 schema acquisition and offline compilation proofs.

These tests use the real pinned MusicXML 4.0 archive and packaged OASIS
mapping through the public catalog policy. After acquisition, the default
transport is replaced with an empty fake and archive materialization is
denied, so offline compilation proves that the absolute XML/XLink imports
resolve through the declared catalog resources with zero requests.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from conftest import seed_components
from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    Catalog,
    ResolvedArchive,
    ResourceCache,
    ResourceUnavailable,
    VerifiedResourceStore,
)
from pyxsd_catalog import musicxml
from pyxsd_catalog.musicxml import schemas as musicxml_schemas

RESOURCE_IDS = (
    "catalog:pyxsd.official/resource/musicxml-4.0-xsd@4.0",
    "catalog:pyxsd.official/resource/musicxml-4.0-xml-xsd@4.0",
    "catalog:pyxsd.official/resource/musicxml-4.0-xlink-xsd@4.0",
    "catalog:pyxsd.official/resource/musicxml-oasis-catalog@1",
)
DIGESTS = (
    "bfe37ed25a9ec00e6f2591d53df260b84efe12aed209ba3ac0a76f9287665a99",
    "616a3077df5cfc954ac74a75abe9697b95eef7a85dbe09367d995a483e840eb5",
    "6e601f8eeb41618b50e4c7f944dff754e57ea43b602755470dda24c9c2f6df92",
    "4b27c759b1de17415148c0c65293092a74f1bad8576ca5f4fb59305526143937",
)
SAMPLE = """\
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Voice</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note>
        <pitch><step>C</step><octave>4</octave></pitch>
        <duration>4</duration>
        <type>whole</type>
      </note>
    </measure>
  </part>
</score-partwise>
"""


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
    assert schema.mode == ParseModes.LAX_NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues


def _seed_local_components(cache) -> None:
    store = VerifiedResourceStore(ResourceCache(cache))
    seed_components(Catalog.discover(), store)


def test_fetch_schema_then_compile_offline_with_oasis_mappings(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    _seed_local_components(cache)
    fetched = musicxml.fetch_schema(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert [item.archive_entry for item in fetched] == [
        "schema/musicxml.xsd",
        "schema/xml.xsd",
        "schema/xlink.xsd",
        None,
    ]

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = musicxml.compile_schema(cache_root=cache)
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert musicxml.compile_schema(cache_root=cache) is schema
    assert musicxml.compile_schema(cache_root=str(cache)) is schema
    fresh = musicxml.compile_schema(cache_root=cache, fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in musicxml.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    _seed_local_components(cache)
    schema = musicxml.compile_schema(cache_root=cache, allow_network=True)
    _assert_schema_parses(schema)
    assert musicxml.compile_schema(cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = musicxml.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in musicxml.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        musicxml.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(musicxml.fetch_schema)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(musicxml.compile_schema)
    assert list(compile_signature.parameters) == ["cache_root", "allow_network", "fresh"]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False

    assert not hasattr(musicxml_schemas, "ENTRIES")
    assert not hasattr(musicxml_schemas, "materialize")
    assert not hasattr(musicxml_schemas, "_localize")
    for call in (
        lambda: musicxml.compile_schema("1.7"),
        lambda: musicxml.compile_schema(variant="1.7"),
        lambda: musicxml.fetch_schema("1.7"),
        lambda: musicxml.fetch_schema(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
