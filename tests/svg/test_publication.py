"""Focused SVG publication adapter checks after public XML and archive-policy migration."""

from __future__ import annotations

import tempfile
from io import StringIO
from pathlib import Path

import pytest

from pyxsd import ExtensionPolicy, HttpClientTransport
from pyxsd.catalog import Catalog, CatalogResourcePolicy, ExtensionGrant, FetchMode
from pyxsd.pipeline.native import RelaxNgValidator
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog.svg import publication

NAMESPACE = "pyxsd-catalog"
SCHEMA_ID = f"catalog:{NAMESPACE}/schema/svg-tiny-1.2@1"
RESOURCE_ID = f"catalog:{NAMESPACE}/resource/svg-tiny-1.2@2008-12-22"
COLLECTION_KEY = f"{NAMESPACE}:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
SVG_NS = "http://www.w3.org/2000/svg"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "svg"


@pytest.fixture(scope="module")
def svg_cache() -> Path:
    cache = Path(tempfile.gettempdir()) / "pyxsd-catalog-svg-test-cache"
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    catalog = Catalog.discover(extension_grants=(grant,))
    catalog.schema_source(SCHEMA_ID, cache_root=cache).fetch()
    return cache


@pytest.fixture(autouse=True)
def deny_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(*args: object, **kwargs: object) -> object:
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny)
    monkeypatch.setattr("socket.getaddrinfo", deny)


def _store(svg_cache: Path):
    from pyxsd.catalog import ResourceCache, ResourceLimits, VerifiedResourceStore

    return VerifiedResourceStore(
        ResourceCache(svg_cache), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )


def test_svg_rng_factory_uses_core_archive_policy_without_family_wrapper(svg_cache):
    assert not hasattr(publication, "_ArchiveMemberPolicy")
    catalog = Catalog.discover()
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(),
        store=_store(svg_cache),
        fetch_mode=FetchMode.OFFLINE,
    )
    resource = policy.read(RESOURCE_ID, base=None, purpose="schema")
    assert isinstance(resource, ResourceData)
    validator = publication.svg_rng_factory(
        resource=resource,
        options={},
        resource_policy=policy,
        document=None,
    )
    assert isinstance(validator, RelaxNgValidator)
    schema = validator.schema
    document = schema.parse(StringIO((FIXTURES / "shapes.svg").read_text(encoding="utf-8")))
    assert document.is_valid and document.report.error_count == 0


def test_static_drawing_accepts_gradient_paint_through_public_names(svg_cache):
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE)
    catalog = Catalog.discover(extension_grants=(grant,))
    source = catalog.schema_source(SCHEMA_ID, cache_root=svg_cache)
    schema = source.compile(
        extensions="declared",
        extension_policy=ExtensionPolicy(extension_validation="report"),
    )
    xml = (
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="120" height="80" viewBox="0 0 120 80">'
        '<defs><linearGradient id="grad">'
        '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
        "</linearGradient></defs>"
        '<g id="unit"><rect width="6" height="4"/></g>'
        '<g fill="url(#grad)"><use xlink:href="#unit"/></g>'
        "</svg>"
    )
    document = schema.parse(StringIO(xml))
    assert document.is_valid
    data = publication.static_drawing(document)
    assert data.startswith(b"<svg")
    assert b"pyxsd" not in data.lower()
    assert publication.drawing_viewport(data) == (120.0, 80.0)
