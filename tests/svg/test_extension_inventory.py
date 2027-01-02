"""SVG extension inventory, script drift checks and lazy metadata.

Metadata inspection must succeed without importing factory/geometry Python,
renderer packages or fetching grammar resources. Generic generator behavior is
proved in ``tests/packaging/test_extension_inventory.py``.
"""

from __future__ import annotations

import importlib.metadata
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pyxsd_catalog.svg as svg_pkg
from pyxsd import Extensions
from pyxsd.catalog import Catalog, ExtensionGrant, ManifestReader

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = ROOT / "src" / "pyxsd_catalog" / "svg" / "manifests" / "operations.toml"
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"
BEGIN = "# BEGIN GENERATED EXTENSION INVENTORY"
END = "# END GENERATED EXTENSION INVENTORY"
SCHEMA_REF = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
COLLECTION_KEY = "pyxsd-catalog:svg@1"
ENTRY_NAME = "svg"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"


def _run_script(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *(str(a) for a in args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_svg_manifest_extension_binding_matches_builder():
    raw = tomllib.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    bindings = raw["extensions"]["pyxsd.bindings.v1"]
    assert len(bindings["collections"]) == 2
    col = bindings["collections"][0]
    assert col["name"] == "svg"
    assert col["revision"] == "1"
    assert col["target"] == "schema/svg-tiny-1.2@1"
    assert col["binding"] == "rng"
    assert col["supplier"] == "pyxsd-catalog"
    assert col["entry_point"] == ENTRY_NAME
    assert col["implementation_revision"]
    assert tomllib.loads(svg_pkg.svg_extensions().describe().to_manifest()) == col["inventory"]
    svg2 = bindings["collections"][1]
    assert (svg2["name"], svg2["binding"], svg2["target"]) == ("svg2", "xml", "format/svg@1")
    assert tomllib.loads(svg_pkg.svg2_extensions().describe().to_manifest()) == svg2["inventory"]
    assert bindings["defaults"] == [{"target": "schema/svg-tiny-1.2@1", "keys": [COLLECTION_KEY]}]
    # The inventory sits between the generic delimited markers.
    lines = MANIFEST_PATH.read_text(encoding="utf-8").splitlines()
    assert lines.count(BEGIN) == 2 and lines.count(END) == 2
    assert lines[lines.index(BEGIN) + 1] == (
        '[extensions."pyxsd.bindings.v1".collections.inventory]'
    )

    manifest = ManifestReader.read(
        MANIFEST_PATH.read_bytes(), source_id="svg/manifests/operations.toml"
    )
    assert manifest.extension_bindings is not None
    draft, lexical = manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("svg", "1", "rng")
    assert (lexical.name, lexical.revision, lexical.binding) == ("svg2", "1", "xml")
    # Optional namespace stays data-only in extension_data and does not break readers.
    assert "pyxsd.bindings.v1" in manifest.extension_data

    # Index resolution on the installed catalog publishes exact identity and target.
    catalog = Catalog.discover()
    indexed = catalog.extension_index.collections[COLLECTION_KEY]
    assert str(indexed.target) == SCHEMA_REF
    assert indexed.binding == "rng"
    assert indexed.entry_point == ENTRY_NAME
    assert indexed.supplier == "pyxsd-catalog"
    assert str(indexed.provenance.distribution) == "pyxsd-catalog"
    assert catalog.extension_index.defaults_for(indexed.target) == (COLLECTION_KEY,)


def test_binding_entry_point_installed_and_factory_matches():
    points = [
        point
        for point in importlib.metadata.entry_points(group="pyxsd.bindings")
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    ]
    by_name = {point.name: point for point in points}
    assert ENTRY_NAME in by_name
    assert by_name[ENTRY_NAME].value == ENTRY_VALUE
    factory = by_name[ENTRY_NAME].load()
    assert factory is svg_pkg.svg_extensions
    built = factory()
    assert isinstance(built, Extensions)
    assert built.describe().to_manifest() == svg_pkg.svg_extensions().describe().to_manifest()

    # In-process factory grant form also resolves through the same collection.
    base = Catalog.discover()
    grant = ExtensionGrant(base, COLLECTION_KEY, factory=svg_pkg.svg_extensions)
    catalog = Catalog.discover(extension_grants=(grant,))
    builder = catalog.extensions_for(SCHEMA_REF)
    assert builder.describe().operations == svg_pkg.svg_extensions().describe().operations


def test_discovered_svg_methods_match_supplier_by_target():
    methods = Catalog.discover().methods_for(SCHEMA_REF)
    supplied = svg_pkg.svg_extensions().describe()
    assert {(op.name, op.selector) for op in methods.operations} == {
        (op.name, op.selector) for op in supplied.operations
    }
    assert {(rule.local_id, rule.selector) for rule in methods.rules} == {
        (rule.local_id, rule.selector) for rule in supplied.rules
    }


def test_script_check_passes_and_never_writes_on_real_manifest():
    before = MANIFEST_PATH.read_bytes()
    mtime_before = MANIFEST_PATH.stat().st_mtime_ns
    result = _run_script("--check", MANIFEST_PATH)
    assert result.returncode == 0, result.stderr + result.stdout
    assert MANIFEST_PATH.read_bytes() == before
    assert MANIFEST_PATH.stat().st_mtime_ns == mtime_before


def test_metadata_discovery_without_supplier_renderers_or_grammar(tmp_path: Path):
    code = r"""
import builtins
import json
import sys
import socket
from pyxsd import HttpClientTransport
from pyxsd.catalog import Catalog, ExtensionGrant

forbidden_prefixes = (
    "reportlab", "weasyprint", "html5lib",
    "pyxsd_catalog.svg.extensions", "pyxsd_catalog.svg.geometry",
    "pyxsd_catalog.svg.references", "pyxsd_catalog.svg.validation",
)

class Blocker:
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == p or fullname.startswith(p + ".") for p in forbidden_prefixes):
            raise AssertionError(f"forbidden module import during metadata: {fullname}")
        return None

sys.meta_path.insert(0, Blocker())

def deny(*args, **kwargs):
    raise AssertionError("network access attempted during metadata discovery")

HttpClientTransport.fetch = deny
socket.getaddrinfo = deny
socket.socket.connect = deny

catalog = Catalog.discover()
ref = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
methods = catalog.methods_for(ref)
off_methods = catalog.methods_for(ref, extension_policy="off")
claims_only = catalog.methods_for(ref, extension_policy="off")
assert methods.operations and not off_methods.operations and not off_methods.rules

# Factory module is genuinely on disk and loadable later, yet metadata never loaded it.
base = Catalog.discover()
grant = ExtensionGrant(base, "pyxsd-catalog:svg@1", entry_point_value="pyxsd_catalog.svg.extensions:svg_extensions")
granted = Catalog.discover(extension_grants=(grant,))
selection = granted.extension_selection(ref)
assert selection.collections and selection.claims[0].effective

loaded_svg = sorted(name for name in sys.modules if name.startswith("pyxsd_catalog.svg"))
assert loaded_svg == [], loaded_svg
assert {rule.local_id for rule in methods.rules} >= {"negative-dimensions", "circular-use"}
print(json.dumps({
    "ops": sorted({op.name for op in methods.operations}),
    "rules": sorted({rule.local_id for rule in methods.rules}),
    "loaded_svg": loaded_svg,
    "selection_collections": list(selection.policy.collections),
}))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "XDG_CACHE_HOME": str(tmp_path / "empty-cache-home"),
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert {"area", "point_at_length", "total_length"} <= set(payload["ops"])
    assert {"circular-use", "negative-dimensions"} <= set(payload["rules"])
    assert payload["loaded_svg"] == []
    assert payload["selection_collections"] == [COLLECTION_KEY]
