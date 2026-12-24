"""Real SVG Tiny 1.2 archive acquisition and offline RELAX NG proofs.

These tests acquire the real pinned W3C SVG Tiny 1.2 Recommendation archive
through the catalog's bounded acquisition path. After acquisition the default
transport is replaced with an empty fake and archive materialization is
denied, so offline compilation proves that the complete 36-include relative
closure resolves through the verified store with zero requests.
"""

from __future__ import annotations

import hashlib
import inspect
import socket
import tempfile
import zipfile
from io import BytesIO, StringIO
from types import SimpleNamespace

import pytest

from pyxsd import HttpClientTransport
from pyxsd.catalog import (
    Catalog,
    CatalogDefinitionError,
    ResourceCache,
    ResourceLimits,
    ResourceUnavailable,
    ResourceVerificationError,
    VerifiedResourceStore,
)
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog import _schemas, svg
from pyxsd_catalog.svg import schemas as svg_schemas

RESOURCE_ID = "catalog:pyxsd.official/resource/svg-tiny-1.2@2008-12-22"
ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"
ARCHIVE_SHA256 = "658fc2ba70f56bc342276f229473944f2b0780e8cf0af41564b685261c22ae52"
ARCHIVE_BYTES = 6_331_910
ENTRY = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"
ENTRY_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
ENTRY_BYTES = 2_051
DIRECT_INCLUDES = 36
# The archive's URL-space member prefix: every include resolves to a URL
# under the zip's parent directory, carrying the archive record identity.
MEMBER_PREFIX = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
SHAPES = f"""\
<svg xmlns="{SVG_NAMESPACE}" width="100" height="80" viewBox="0 0 100 80">
  <title>Shapes</title>
  <g id="shapes">
    <rect id="plate" x="0" y="0" width="40" height="20"/>
    <circle id="dot" cx="50" cy="40" r="8"/>
    <ellipse id="ring" cx="70" cy="40" rx="9" ry="4"/>
  </g>
</svg>
"""
INVALID_ROOT = '<?xml version="1.0"?>\n<drawing xmlns="http://www.w3.org/2000/svg"/>'
UNNAMESPACED_ROOT = '<?xml version="1.0"?>\n<svg width="1" height="1"/>'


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
    from pyxsd.catalog.resources import ResolvedArchive

    def deny_materialize(self: object) -> object:
        raise AssertionError("archive materialization attempted")

    def deny_tempdir(*args: object, **kwargs: object) -> object:
        raise AssertionError("temporary directory materialization attempted")

    monkeypatch.setattr(ResolvedArchive, "materialize", deny_materialize)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_tempdir)


def _verified_archive(cache: object) -> bytes:
    record = Catalog.discover().get(RESOURCE_ID)
    store = VerifiedResourceStore(
        ResourceCache(cache), ResourceLimits(source_bytes=svg_schemas.SOURCE_BYTES)
    )
    view = store.cached(record, provenance=record.provenance, authorize=lambda _r, _o: None)
    assert view is not None
    archive = view.archive
    assert archive is not None
    return archive.read_bytes()


def _assert_valid_schema(schema: object) -> None:
    schema.require_valid()
    assert schema.report.error_count == 0
    assert not schema.report.issues


def _assert_typing_plan(schema: object) -> None:
    """Record the projection's direct routes; none of the shapes fall back generic."""
    plan = schema.projection
    for local in ("svg", "rect", "circle", "ellipse"):
        (route,) = [
            item
            for item in plan.routes.values()
            if item.expanded_name == f"{{{SVG_NAMESPACE}}}{local}"
        ]
        assert route.generic_reason is None, local
        if local == "svg":
            assert route.route_id in plan.roots


def _assert_typed_parse(schema: object) -> None:
    document = schema.parse(StringIO(SHAPES))
    assert document.report.error_count == 0
    assert not document.report.issues
    plan = schema.projection
    root = document.root
    (group,) = root.g
    rect = group.rect[0]
    circle = group.circle[0]
    ellipse = group.ellipse[0]
    assert [type(item).__name__ for item in (rect, circle, ellipse)] == [
        "Rect",
        "Circle",
        "Ellipse",
    ]
    for element, local in (
        (root, "svg"),
        (group, "g"),
        (rect, "rect"),
        (circle, "circle"),
        (ellipse, "ellipse"),
    ):
        expected = plan.resolve_route(f"{{{SVG_NAMESPACE}}}{local}").route_id
        assert type(element)._relaxng_route_id_ == expected, local


def _assert_rejections(schema: object) -> None:
    invalid = schema.parse(StringIO(INVALID_ROOT))
    assert invalid.report.error_count > 0
    unnamespaced = schema.parse(StringIO(UNNAMESPACED_ROOT))
    assert unnamespaced.report.error_count > 0


@pytest.fixture(scope="session")
def svg_cache(tmp_path_factory: pytest.TempPathFactory) -> object:
    """A session cache holding the verified dated archive, fetched once."""
    cache = tmp_path_factory.mktemp("svg-verified-cache")
    svg.fetch_schema(cache_root=cache)
    return cache


def test_dated_closure_round_trip(svg_cache, monkeypatch):
    fetched = svg.fetch_schema(cache_root=svg_cache)
    assert [str(item.record_id) for item in fetched] == [RESOURCE_ID]
    assert [item.digest for item in fetched] == [ENTRY_SHA256]
    assert [item.source_digest for item in fetched] == [ARCHIVE_SHA256]
    assert [item.archive_entry for item in fetched] == [ENTRY]

    archive = _verified_archive(svg_cache)
    assert len(archive) == ARCHIVE_BYTES
    assert hashlib.sha256(archive).hexdigest() == ARCHIVE_SHA256
    with zipfile.ZipFile(BytesIO(archive)) as members:
        driver = members.read(ENTRY)
    assert len(driver) == ENTRY_BYTES
    assert hashlib.sha256(driver).hexdigest() == ENTRY_SHA256
    assert driver.count(b"<include") == DIRECT_INCLUDES

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = svg.compile_schema(cache_root=svg_cache)
    _assert_valid_schema(schema)
    dependencies = schema.dependencies
    assert len(dependencies) == DIRECT_INCLUDES + 1
    identity = f"#{RESOURCE_ID}"
    for dependency in dependencies:
        assert dependency.canonical_id.startswith(MEMBER_PREFIX)
        assert dependency.canonical_id.endswith(identity)
    (driver_dependency,) = (
        item for item in dependencies if item.canonical_id.startswith(f"{MEMBER_PREFIX}{ENTRY}")
    )
    assert driver_dependency.content_sha256 == ENTRY_SHA256

    _assert_typing_plan(schema)
    _assert_typed_parse(schema)
    _assert_rejections(schema)

    assert svg.compile_schema(cache_root=svg_cache) is schema
    fresh = svg.compile_schema(cache_root=svg_cache, fresh=True)
    assert fresh is not schema
    _assert_valid_schema(fresh)
    _assert_typed_parse(fresh)
    assert [str(item.record_id) for item in svg.fetch_schema(cache_root=svg_cache)] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    schema = svg.compile_schema(cache_root=cache, allow_network=True)
    _assert_valid_schema(schema)
    _assert_typing_plan(schema)
    assert svg.compile_schema(cache_root=cache, allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = svg.compile_schema(cache_root=cache, fresh=True)
    assert offline is not schema
    _assert_valid_schema(offline)
    _assert_rejections(offline)
    assert [str(item.record_id) for item in svg.fetch_schema(cache_root=cache)] == [RESOURCE_ID]
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceUnavailable) as caught:
        svg.compile_schema(cache_root=tmp_path / "empty")
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert "Catalog.fetch" in caught.value.remediation.summary


def test_wrong_digest_fails_closed_without_transport(tmp_path, svg_cache, monkeypatch):
    record = Catalog.discover().get(RESOURCE_ID)
    cache = tmp_path / "tampered"
    store = VerifiedResourceStore(
        ResourceCache(cache), ResourceLimits(source_bytes=svg_schemas.SOURCE_BYTES)
    )
    with pytest.raises(ResourceVerificationError):
        store.put(
            record,
            ResourceData(record.url, b"definitely not the pinned archive"),
            provenance=record.provenance,
        )
    store.put(
        record,
        ResourceData(record.url, _verified_archive(svg_cache)),
        provenance=record.provenance,
    )
    object_path = cache / "objects" / "sha256" / record.sha256
    corrupted = bytearray(object_path.read_bytes())
    corrupted[len(corrupted) // 2] ^= 0xFF
    object_path.write_bytes(bytes(corrupted))

    fake = _install_empty_transport(monkeypatch)
    with pytest.raises(ResourceVerificationError):
        svg.compile_schema(cache_root=cache)
    assert fake.requests == []


def test_archive_member_policy_binds_sibling_reads_to_the_pinned_archive(svg_cache, monkeypatch):
    """The RELAX NG plumbing anchors bare member reads and refuses everything else."""
    fake = _install_empty_transport(monkeypatch)
    catalog = Catalog.discover()
    assert str(catalog.get(RESOURCE_ID).id) == RESOURCE_ID
    store = VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=svg_schemas.SOURCE_BYTES)
    )
    policy = _schemas._archive_member_policy(
        catalog,
        store,
        origins=svg_schemas.ORIGINS,
        source_bytes=svg_schemas.SOURCE_BYTES,
        archive=RESOURCE_ID,
    )
    relaxng_dir = f"{MEMBER_PREFIX}REC-SVGTiny12-20081222/relaxng"

    anchored = policy.read(f"{relaxng_dir}/datatypes.rng", base=None, purpose="schema")
    assert anchored.source_id == f"{relaxng_dir}/datatypes.rng{f'#{RESOURCE_ID}'}"
    assert b"<grammar" in anchored.content
    assert b"relaxng.org/ns/structure/1.0" in anchored.content

    # The same member read with an explicit base delegates unchanged and still
    # resolves through the bound archive.
    explicit = policy.read(
        f"{relaxng_dir}/datatypes.rng", base=anchored.source_id, purpose="schema"
    )
    assert explicit.source_id == anchored.source_id

    # A relative sibling named against the entry's identity resolves the same way.
    relative = policy.read("datatypes.rng", base=anchored.source_id, purpose="schema")
    assert relative.source_id == anchored.source_id
    assert relative.content == anchored.content

    # An absent sibling stays offline and refused: no transport, no materialization.
    with pytest.raises(ResourceUnavailable):
        policy.read(f"{relaxng_dir}/absent.rng", base=None, purpose="schema")

    # A foreign URL is passed through unanchored and refused offline.
    with pytest.raises(ResourceUnavailable):
        policy.read("https://example.invalid/other.rng", base=None, purpose="schema")
    assert fake.requests == []


def test_archive_member_policy_requires_an_archive_record(tmp_path):
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "guard"))
    with pytest.raises(CatalogDefinitionError):
        _schemas._archive_member_policy(
            catalog,
            store,
            origins=svg_schemas.ORIGINS,
            source_bytes=svg_schemas.SOURCE_BYTES,
            archive="catalog:pyxsd.official/resource/musicxml-oasis-catalog@1",
        )


def test_schema_operations_expose_exact_signatures_and_reject_variants():
    fetch_signature = inspect.signature(svg.fetch_schema)
    assert list(fetch_signature.parameters) == ["cache_root", "refresh"]
    for parameter in fetch_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert fetch_signature.parameters["cache_root"].default is None
    assert fetch_signature.parameters["refresh"].default is False

    compile_signature = inspect.signature(svg.compile_schema)
    assert list(compile_signature.parameters) == [
        "cache_root",
        "allow_network",
        "fresh",
        "extension_policy",
        "extensions",
    ]
    for parameter in compile_signature.parameters.values():
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert compile_signature.parameters["cache_root"].default is None
    assert compile_signature.parameters["allow_network"].default is False
    assert compile_signature.parameters["fresh"].default is False
    assert compile_signature.parameters["extension_policy"].default is None
    assert compile_signature.parameters["extensions"].default is None

    assert not hasattr(svg_schemas, "materialize")
    assert not hasattr(svg_schemas, "_localize")
    for call in (
        lambda: svg.compile_schema("1.7"),
        lambda: svg.compile_schema(variant="1.7"),
        lambda: svg.fetch_schema("1.7"),
        lambda: svg.fetch_schema(variant="1.7"),
    ):
        with pytest.raises(TypeError):
            call()
