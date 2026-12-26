"""Generated SVG extension inventory, script drift checks and lazy metadata.

Metadata inspection must succeed without importing factory/geometry Python,
renderer packages or fetching grammar resources.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import pyxsd_catalog.svg as svg_pkg
from pyxsd import Extensions
from pyxsd.catalog import Catalog, ExtensionGrant, ManifestReader

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "src" / "pyxsd_catalog" / "svg" / "manifests" / "operations.toml"
SCRIPT_PATH = ROOT / "scripts" / "generate_extension_inventory.py"
SCHEMA_REF = "catalog:pyxsd-catalog/schema/svg-tiny-1.2@1"
COLLECTION_KEY = "pyxsd-catalog:svg@1"
ENTRY_NAME = "svg"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
BEGIN = "# BEGIN GENERATED SVG EXTENSION INVENTORY"
END = "# END GENERATED SVG EXTENSION INVENTORY"


def _script_module():
    spec = importlib.util.spec_from_file_location("generate_extension_inventory", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
    assert len(bindings["collections"]) == 1
    col = bindings["collections"][0]
    assert col["name"] == "svg"
    assert col["revision"] == "1"
    assert col["target"] == "schema/svg-tiny-1.2@1"
    assert col["binding"] == "rng"
    assert col["supplier"] == "pyxsd-catalog"
    assert col["entry_point"] == ENTRY_NAME
    assert col["implementation_revision"]
    assert tomllib.loads(svg_pkg.svg_extensions().describe().to_manifest()) == col["inventory"]
    assert bindings["defaults"] == [{"target": "schema/svg-tiny-1.2@1", "keys": [COLLECTION_KEY]}]

    manifest = ManifestReader.read(
        MANIFEST_PATH.read_bytes(), source_id="svg/manifests/operations.toml"
    )
    assert manifest.extension_bindings is not None
    (draft,) = manifest.extension_bindings.collections
    assert (draft.name, draft.revision, draft.binding) == ("svg", "1", "rng")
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
    assert len(builder.describe().operations) == 9


def test_script_check_passes_and_never_writes_on_real_manifest():
    before = MANIFEST_PATH.read_bytes()
    mtime_before = MANIFEST_PATH.stat().st_mtime_ns
    result = _run_script("--check")
    assert result.returncode == 0, result.stderr + result.stdout
    assert MANIFEST_PATH.read_bytes() == before
    assert MANIFEST_PATH.stat().st_mtime_ns == mtime_before


def test_script_updates_only_delimited_section_and_check_is_read_only(tmp_path: Path):
    original = MANIFEST_PATH.read_text(encoding="utf-8")
    begin_pos = original.index(BEGIN)
    end_pos = original.index(END)
    outside_prefix = original[:begin_pos]
    outside_suffix = original[end_pos + len(END) :]

    # Custom outside text stays byte-for-byte untouched and does not count as drift.
    custom_prefix = outside_prefix.replace(
        'manifest_revision = "2026-12-25"', 'manifest_revision = "custom-keep-1"', 1
    )
    clean_custom = custom_prefix + original[begin_pos : end_pos + len(END)] + outside_suffix
    custom_path = tmp_path / "copy.toml"
    custom_path.write_text(clean_custom, encoding="utf-8")
    outside_only = _run_script("--check", "--manifest", custom_path)
    assert outside_only.returncode == 0, outside_only.stderr

    # Perturb only inside the generated section.
    perturbed = clean_custom.replace(BEGIN + "\n", BEGIN + '\nname = "tampered"\n', 1)
    custom_path.write_text(perturbed, encoding="utf-8")

    before_bytes = custom_path.read_bytes()
    check = _run_script("--check", "--manifest", custom_path)
    assert check.returncode != 0
    assert check.stderr or check.stdout
    assert custom_path.read_bytes() == before_bytes

    write = _run_script("--manifest", custom_path)
    assert write.returncode == 0, write.stderr + write.stdout
    repaired = custom_path.read_text(encoding="utf-8")
    assert repaired[: repaired.index(BEGIN)] == custom_prefix
    assert repaired[repaired.index(END) + len(END) :] == outside_suffix
    assert "tampered" not in repaired

    # Second check is clean and idempotent write does not touch bytes.
    check2 = _run_script("--check", "--manifest", custom_path)
    assert check2.returncode == 0, check2.stderr
    write2 = _run_script("--manifest", custom_path)
    assert write2.returncode == 0
    assert custom_path.read_text(encoding="utf-8") == repaired

    # Marker failure modes leave file untouched and fail cleanly.
    for broken in (
        clean_custom.replace(BEGIN, "# missing begin"),
        clean_custom.replace(END, "# missing end"),
        clean_custom.replace(BEGIN, BEGIN + "\n" + BEGIN),
        clean_custom.replace(BEGIN, "TEMP-BEGIN").replace(END, BEGIN).replace("TEMP-BEGIN", END),
    ):
        broken_path = tmp_path / "broken.toml"
        broken_path.write_text(broken, encoding="utf-8")
        result = _run_script("--manifest", broken_path)
        assert result.returncode != 0
        assert broken_path.read_text(encoding="utf-8") == broken
        check_broken = _run_script("--check", "--manifest", broken_path)
        assert check_broken.returncode != 0
        assert broken_path.read_text(encoding="utf-8") == broken

    missing_result = _run_script("--check", "--manifest", tmp_path / "absent.toml")
    assert missing_result.returncode != 0

    # Direct module-level helper branches (pure functions).
    module = _script_module()
    fragment_text = module.render_generated_section()
    assert BEGIN in fragment_text and END in fragment_text
    assert module.replace_generated_section(original, fragment_text) == original
    replaced_custom = module.replace_generated_section(clean_custom, fragment_text)
    assert replaced_custom == custom_prefix + fragment_text + outside_suffix
    with pytest.raises(ValueError):
        module.replace_generated_section("no markers here", fragment_text)
    with pytest.raises(ValueError):
        module.replace_generated_section(BEGIN + "\n" + BEGIN + "\n" + END, fragment_text)
    with pytest.raises(ValueError):
        module.replace_generated_section(BEGIN + "\n" + END + "\n" + END, fragment_text)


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
assert len(methods.rules) == 4
print(json.dumps({
    "ops": len(methods.operations),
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
    assert payload["ops"] == 9
    assert payload["rules"] == ["circular-use", "negative-dimensions"]
    assert payload["loaded_svg"] == []
    assert payload["selection_collections"] == [COLLECTION_KEY]
