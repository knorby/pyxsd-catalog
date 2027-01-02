"""Read test expectations from checkout declarations, without catalog discovery."""

import tomllib
from pathlib import Path
from typing import Any

RECORD_KINDS = {
    "formats": "format",
    "providers": "provider",
    "requirements": "requirement",
    "resources": "resource",
    "transforms": "transform",
    "formulas": "formula",
    "schemas": "schema",
    "profiles": "profile",
}


def read_toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def backend_extras(root: Path) -> dict[str, list[str]]:
    """Read optional backend requirements from the project's metadata."""
    return read_toml(root / "pyproject.toml")["project"]["optional-dependencies"]


def assert_backend_extra_names(extras: set[str], vocabulary_names: set[str]) -> None:
    """Reject vocabulary, format, system-tool and aggregate extra names."""
    forbidden = vocabulary_names | {"pandoc", "resvg"}
    invalid = sorted(name for name in extras if name in forbidden or name.endswith("-bundle"))
    assert not invalid, f"extras must name Python backends: {invalid}"


def package_members(package: Path) -> set[str]:
    """List actual package files without interpreter caches."""
    return {
        path.relative_to(package).as_posix()
        for path in package.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }


def assert_package_members(package: Path, actual: set[str]) -> None:
    """Compare an artifact's package members with its source tree."""
    expected = package_members(package)
    missing, unexpected = expected - actual, actual - expected
    assert not missing and not unexpected, (
        f"missing package members: {sorted(missing)}; unexpected package members: {sorted(unexpected)}"
    )


def assert_declared_assets(package: Path) -> None:
    """Require asset files to have a declared package resource."""
    declared = {
        record["path"]
        for manifest in manifests(package).values()
        for record in manifest.get("resources", {}).values()
        if "path" in record
    }
    assets = {path for path in package_members(package) if "/assets/" in path}
    assert assets == declared, (
        f"missing assets: {sorted(declared - assets)}; undeclared assets: {sorted(assets - declared)}"
    )


def manifests(package: Path) -> dict[str, dict[str, Any]]:
    """Read and validate the root and family manifests by logical path."""
    assert not list(package.glob("**/manifests/__init__.py")), "manifests are data-only"
    found = {}
    for path in sorted(package.glob("**/manifests/**/*.toml")):
        relative = path.relative_to(package)
        parts = relative.parts
        assert parts[-2] == "manifests" and len(parts) in (2, 3), relative
        identity = "/".join((*parts[:-2], path.stem))
        data = read_toml(path)
        assert data["catalog_version"] == 1, relative
        assert data["namespace"] == "pyxsd-catalog", relative
        assert data["manifest_id"] == identity, relative
        assert data["manifest_revision"].strip(), relative
        assert "implementations" not in data, relative
        found[relative.as_posix()] = data
    assert found, package
    return found


def manifest_revisions(package: Path) -> dict[str, str]:
    """Map logical manifest IDs to their declared revisions."""
    return {data["manifest_id"]: data["manifest_revision"] for data in manifests(package).values()}


def family_names(package: Path) -> set[str]:
    """Families declared by manifests, independent of package directory listings."""
    return {
        path.split("/", 1)[0] for path in manifests(package) if not path.startswith("manifests/")
    }


def root_manifests(package: Path) -> set[str]:
    """Root-level manifests without fixing their names."""
    return {path for path in manifests(package) if path.startswith("manifests/")}


def record_ids(package: Path) -> set[str]:
    """Independent canonical record IDs from raw source declarations."""
    identities = set()
    for data in manifests(package).values():
        for table, kind in RECORD_KINDS.items():
            for name, record in data.get(table, {}).items():
                if isinstance(record, dict) and "revision" in record:
                    identities.add(
                        f"catalog:{data['namespace']}/{kind}/{name}@{record['revision']}"
                    )
    return identities


def formula_ids(package: Path) -> tuple[str, ...]:
    return tuple(sorted(identity for identity in record_ids(package) if "/formula/" in identity))


def declared_entry_points(package: Path) -> dict[str, set[str]]:
    """Provider and binding names referenced by declarations in the source."""
    providers = set()
    bindings = set()
    for data in manifests(package).values():
        for record in data.get("providers", {}).values():
            if record.get("distribution") == "pyxsd-catalog":
                providers.add(record["entry_point"])
        collections = data.get("extensions", {}).get("pyxsd.bindings.v1", {}).get("collections", [])
        for collection in collections:
            if "entry_point" in collection:
                bindings.add(collection["entry_point"])
    return {"pyxsd.providers": providers, "pyxsd.bindings": bindings}


def example_notices(examples: Path, families: set[str]) -> set[Path]:
    """Check attribution for every vocabulary example present in the checkout."""
    notices = set()
    for directory in examples.iterdir():
        if directory.is_dir() and directory.name != "__pycache__":
            assert directory.name in families, directory
            notice = directory / "SOURCES.md"
            assert notice.read_bytes().strip(), notice
            notices.add(notice)
    return notices


def family_notices(package: Path) -> set[str]:
    return {
        path.relative_to(package.parent).as_posix()
        for path in package.glob("*/SOURCES.md")
        if path.is_file()
    }


def entry_points(root: Path) -> dict[str, dict[str, str]]:
    points = read_toml(root / "pyproject.toml")["project"]["entry-points"]
    assert points["pyxsd.catalog"] == {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
    return points
