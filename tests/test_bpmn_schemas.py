"""Direct BPMN 2.0 schema acquisition and offline compilation proofs.

These tests use the real pinned Camunda BPMN schema resources through the
public catalog policy. After acquisition, the default transport is replaced
with an empty fake and archive materialization is denied, so the offline
compile can only read verified bytes from the catalog store.
"""

from __future__ import annotations

import inspect
import socket
import tempfile
from io import StringIO
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport, ParseModes
from pyxsd.catalog import (
    CatalogSettings,
    ResolvedArchive,
    ResourceUnavailable,
    resolve_cache_root,
)
from pyxsd_catalog import _schemas, bpmn
from pyxsd_catalog.bpmn import schemas as bpmn_schemas

COMMIT = "ee4826e5e76c2348a1510ef46a2f4ccd3b080e48"
RESOURCE_IDS = tuple(
    f"catalog:pyxsd.official/resource/{name}@{COMMIT}"
    for name in (
        "bpmn-2.0-bpmn20-xsd",
        "bpmn-2.0-bpmndi-xsd",
        "bpmn-2.0-dc-xsd",
        "bpmn-2.0-di-xsd",
        "bpmn-2.0-semantic-xsd",
    )
)
DIGESTS = (
    "165ce3c1d9b9bd39ca0e8884cc0fc3ce1940e163d015d9f1c9d910dd3a6a5306",
    "1bfaab6a1e3b4184055100b15d1404e3414601fd47768feb7e932b4cd49fe77f",
    "b325cd3c0d03628d5a4e10f78a1e8816b4344a2b35c459b4f5ca1a9c71097590",
    "62fa0d89138ac5de62152061be07c899a74e7b983c0486dc6803113e1a5f94a2",
    "521f69e5a1740a6a9817e213af66546b270e9f00e1a0fb616e7350c8faef83fa",
)
SAMPLE = """\
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
                  id="defs" targetNamespace="urn:example:bpmn">
  <bpmn:process id="proc"/>
</bpmn:definitions>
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
    assert schema.mode == ParseModes.NAMESPACED
    assert schema.report.error_count == 0
    assert not schema.report.issues
    document = schema.parse(StringIO(SAMPLE))
    assert document.report.error_count == 0
    assert not document.report.issues


def test_fetch_schema_then_compile_offline(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    fetched = bpmn.fetch_schema(cache_root=cache)
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert all(item.archive is None for item in fetched)

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = bpmn.compile_schema(cache_root=cache)
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert bpmn.compile_schema(cache_root=cache) is schema
    assert bpmn.compile_schema(cache_root=str(cache)) is schema
    fresh = bpmn.compile_schema(cache_root=cache, fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in bpmn.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    schema = bpmn.compile_schema(cache_root=cache, allow_network=True)
    _assert_schema_parses(schema)
    assert bpmn.compile_schema(cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = bpmn.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in bpmn.fetch_schema(cache_root=cache)] == list(
        RESOURCE_IDS
    )
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        bpmn.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_schema_cache_root_follows_catalog_default_and_absolute_override(tmp_path):
    assert _schemas.resolve_root(None) == resolve_cache_root(CatalogSettings())
    assert _schemas.resolve_root(tmp_path) == tmp_path.absolute()


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(bpmn.fetch_schema)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(bpmn.compile_schema)
    assert list(compile_signature.parameters) == ["cache_root", "allow_network", "fresh"]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False

    assert not hasattr(bpmn_schemas, "ENTRIES")
    assert not hasattr(bpmn_schemas, "materialize")
    for call in (
        lambda: bpmn.compile_schema("1.7"),
        lambda: bpmn.compile_schema(variant="1.7"),
        lambda: bpmn.fetch_schema("1.7"),
        lambda: bpmn.fetch_schema(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
