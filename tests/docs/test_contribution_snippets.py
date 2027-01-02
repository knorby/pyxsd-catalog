"""Validate executable declarations in the contribution guide."""

import hashlib
import re
import tomllib
from pathlib import Path

import pytest

from pyxsd.catalog import (
    Catalog,
    FileCatalogSource,
    FormulaPreflight,
    ResourceCache,
    VerifiedResourceStore,
)

GUIDE = Path(__file__).resolve().parents[2] / "CONTRIBUTING.md"


def _toml_fences(text: str) -> list[str]:
    return re.findall(r"```toml\n(.*?)```", text, re.DOTALL)


def test_contribution_toml_fences_parse():
    snippets = _toml_fences(GUIDE.read_text(encoding="utf-8"))
    assert snippets
    for snippet in snippets:
        tomllib.loads(snippet)


def test_invalid_contribution_toml_is_rejected():
    (snippet,) = _toml_fences("```toml\n[broken\n```")
    with pytest.raises(tomllib.TOMLDecodeError):
        tomllib.loads(snippet)


def test_contributing_stylesheet_snippet_loads_and_describes_its_route(tmp_path: Path):
    section = (
        GUIDE.read_text(encoding="utf-8")
        .split("### Add a TOML-plus-stylesheet transform", 1)[1]
        .split("### Add another binding collection", 1)[0]
    )
    (snippet,) = _toml_fences(section)
    asset = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">\n'
        b'  <xsl:template match="/"><html xmlns="http://www.w3.org/1999/xhtml">'
        b"<head><title>Foo</title></head><body><p>Foo</p></body></html></xsl:template>\n"
        b"</xsl:stylesheet>\n"
    )
    package = tmp_path / "contribution"
    (package / "foo/assets").mkdir(parents=True)
    (package / "foo/assets/foo-xhtml.xsl").write_bytes(asset)
    manifest = snippet.replace("<digest of the saved bytes>", hashlib.sha256(asset).hexdigest())
    manifest = re.sub(r"byte_size = \d+", f"byte_size = {len(asset)}", manifest)
    manifest_path = package / "publication.toml"
    manifest_path.write_text(manifest, encoding="utf-8")
    catalog = Catalog.discover(sources=[FileCatalogSource(manifest_path)])
    assert str(catalog.get("catalog:pyxsd-catalog/format/foo@1").media_type) == (
        "application/vnd.example.foo+xml"
    )
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    report = FormulaPreflight(catalog, store).describe("catalog:pyxsd-catalog/formula/foo-xhtml@1")
    routes = [
        route
        for route in report.routes
        if tuple(str(step.transform_id) for step in route.steps)
        == ("catalog:pyxsd-catalog/transform/foo-xhtml@1",)
    ]
    assert len(routes) == 1
    assert routes[0].state == "declared"
