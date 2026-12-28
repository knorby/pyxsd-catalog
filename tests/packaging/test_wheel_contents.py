"""Installed artifact contents for the recursive catalog source and family layout."""

from __future__ import annotations

import configparser
import hashlib
import importlib.metadata
import re
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DIST_INFO = "pyxsd_catalog-0.1.0.dist-info"
FAMILY_NOTICES = {
    f"pyxsd_catalog/{family}/SOURCES.md"
    for family in ("svg", "xrechnung", "ubl", "xhtml", "pandoc", "opendrive")
}
MIGRATED_MANIFESTS = (
    "pyxsd_catalog/bpmn/manifests/schema.toml",
    "pyxsd_catalog/citygml/manifests/schema.toml",
    "pyxsd_catalog/html/manifests/format.toml",
    "pyxsd_catalog/html/manifests/provider.toml",
    "pyxsd_catalog/manifests/formats.toml",
    "pyxsd_catalog/musicxml/manifests/schema.toml",
    "pyxsd_catalog/opendrive/manifests/schema.toml",
    "pyxsd_catalog/pandoc/manifests/xml.toml",
    "pyxsd_catalog/pandoc/manifests/conversion.toml",
    "pyxsd_catalog/pandoc/manifests/operations.toml",
    "pyxsd_catalog/svg/manifests/schema.toml",
    "pyxsd_catalog/svg/manifests/operations.toml",
    "pyxsd_catalog/svg/manifests/publication.toml",
    "pyxsd_catalog/ubl/manifests/schema.toml",
    "pyxsd_catalog/ubl/manifests/operations.toml",
    "pyxsd_catalog/xrechnung/manifests/validation.toml",
    "pyxsd_catalog/xrechnung/manifests/publication.toml",
    "pyxsd_catalog/xhtml/manifests/format.toml",
    "pyxsd_catalog/xhtml/manifests/publication.toml",
)
BARE_FORMATS = {
    "pdf": ("application/pdf", "binary", ("pdf",)),
    "png": ("image/png", "binary", ("png",)),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "binary",
        ("docx",),
    ),
    "docbook": ("application/docbook+xml", "xdm-document", ("dbk", "docbook")),
    "latex": ("application/x-latex", "xdm-sequence", ("tex", "latex")),
    "markdown": ("text/markdown", "xdm-sequence", ("md", "markdown")),
}
# Shared XHTML family modules: composition, the family-local resources and
# WeasyPrint adapters with their transports, and the prepared runner.
XHTML_MODULES = (
    "xhtml/adapters/__init__.py",
    "xhtml/adapters/composition.py",
    "xhtml/adapters/resources.py",
    "xhtml/adapters/weasyprint.py",
    "xhtml/adapters/fetch.py",
    "xhtml/adapters/runner.py",
    "xhtml/adapters/_cli.py",
    "xhtml/adapters/_cli_hook.py",
    "xhtml/adapters/_pdf.py",
    "xhtml/runners/__init__.py",
    "xhtml/runners/weasyprint.py",
)
# HTML family modules: recovery operations, the import-free adapters package,
# and the family-local html5lib provider module.
HTML_MODULES = (
    "html/__init__.py",
    "html/recovery.py",
    "html/adapters/__init__.py",
    "html/adapters/html5lib.py",
)
# SVG family modules: the import-free adapters package, binding integration,
# and two family-local provider modules.
SVG_MODULES = (
    "svg/adapters/__init__.py",
    "svg/adapters/binding.py",
    "svg/adapters/resvg.py",
    "svg/adapters/xhtml.py",
)
# Retired flat adapter layout: the cross-family adapter package that preceded
# family ownership. The data-only root manifests tree carries no package init.
RETIRED_FLAT_PREFIXES = ("pyxsd_catalog/adapters/",)
RETIRED_FLAT_FILES = (
    "pyxsd_catalog/xhtml/composition.py",
    "pyxsd_catalog/manifests/__init__.py",
    "pyxsd_catalog/manifests/core.toml",
    "pyxsd_catalog/manifests/html5lib.toml",
    "pyxsd_catalog/adapters/__init__.py",
    "pyxsd_catalog/adapters/html5lib/__init__.py",
    "pyxsd_catalog/adapters/html5lib/adapter.py",
)
# Retired flat layout of the SVG and resvg adapters and publication manifest.
RETIRED_SVG_PREFIXES = (
    "pyxsd_catalog/adapters/resvg/",
    "pyxsd_catalog/adapters/svg_xhtml/",
)
# Retired flat layout of the shared XHTML and WeasyPrint code.
RETIRED_XHTML_PREFIXES = (
    "pyxsd_catalog/adapters/xhtml/",
    "pyxsd_catalog/adapters/weasyprint/",
)
RETIRED_XHTML_FILES = (
    "pyxsd_catalog/adapters/_cli.py",
    "pyxsd_catalog/adapters/_cli_hook.py",
    "pyxsd_catalog/adapters/_pdf.py",
    "pyxsd_catalog/runners/weasyprint.py",
)
MIGRATED_SCHEMAS = (
    "bpmn",
    "citygml",
    "musicxml",
    "opendrive",
    "pandoc",
    "svg",
    "ubl",
    "xrechnung",
)
BACKEND_DEPENDENCIES = {
    "html5lib": ["html5lib>=1.1"],
    "reportlab": ["reportlab>=5,<6"],
    "weasyprint": ["weasyprint>=70,<71"],
}
CATALOG_ENTRY_POINTS = {"pyxsd-catalog": "pyxsd_catalog.catalog:source"}
PROVIDER_ENTRY_POINTS = {
    "html5lib": "pyxsd_catalog.html.adapters.html5lib:provider",
    "pandoc": "pyxsd_catalog.pandoc.adapters:provider",
    "resvg": "pyxsd_catalog.svg.adapters.resvg:provider",
    "svg-xhtml": "pyxsd_catalog.svg.adapters.xhtml:provider",
    "xhtml-resources": "pyxsd_catalog.xhtml.adapters.resources:provider",
    "weasyprint": "pyxsd_catalog.xhtml.adapters.weasyprint:provider",
    "xrechnung-reportlab": "pyxsd_catalog.xrechnung.adapters.reportlab:provider",
}
BINDING_ENTRY_POINTS = {
    "pandoc": "pyxsd_catalog.pandoc.extensions:pandoc_extensions",
    "svg": "pyxsd_catalog.svg.extensions:svg_extensions",
    "ubl": "pyxsd_catalog.ubl.extensions:ubl_extensions",
}


def read_entry_points(data: bytes) -> dict[str, dict[str, str]]:
    """Return ``{group: {name: target}}`` from a wheel ``entry_points.txt``."""
    points = configparser.ConfigParser()
    points.read_string(data.decode("utf-8"))
    return {group: dict(points[group]) for group in points.sections()}


def canonical_requirement(requirement: str) -> str:
    """Order the clauses of one dependency such as ``name<6,>=5`` by version."""
    match = re.fullmatch(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)\s*", requirement)
    name, clauses = match[1].lower().replace("_", "-"), match[2]
    parts = re.findall(r"[<>=!~]=?[^,\s]+", clauses)
    return name + ",".join(sorted(parts, key=lambda part: (part.lstrip("<>=!~"), part)))


def read_metadata_extras(metadata: str) -> dict[str, list[str]]:
    """Return ``{extra: [requirements]}`` from wheel ``METADATA`` text."""
    extras = {
        line.removeprefix("Provides-Extra: ")
        for line in metadata.splitlines()
        if line.startswith("Provides-Extra: ")
    }
    requirements = {extra: [] for extra in extras}
    base_requirements = []
    for line in metadata.splitlines():
        if not line.startswith("Requires-Dist: "):
            continue
        requirement, _, marker = line.removeprefix("Requires-Dist: ").partition("; ")
        if not marker:
            base_requirements.append(canonical_requirement(requirement))
            continue
        extra = re.fullmatch(r"extra == '([^']+)'", marker)
        assert extra is not None, f"unexpected dependency marker: {line}"
        requirements[extra[1]].append(canonical_requirement(requirement))
    assert base_requirements == ["pyxsd>=1.6,<2"]
    return requirements


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    out = tmp_path_factory.mktemp("catalog-wheel-contents")
    result = subprocess.run(
        ["uv", "build", "--out-dir", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = out.glob("pyxsd_catalog-0.1.0-*.whl")
    (sdist,) = out.glob("pyxsd_catalog-0.1.0.tar.gz")
    return wheel, sdist


def _source_manifests() -> tuple[dict[str, dict], dict[str, list[tuple[str, dict]]]]:
    """Read source manifests and index canonical format IDs without catalog helpers."""
    manifests: dict[str, dict] = {}
    formats: dict[str, list[tuple[str, dict]]] = {}
    source_root = ROOT / "src"
    for path in sorted((source_root / "pyxsd_catalog").glob("**/manifests/*.toml")):
        relative = path.relative_to(source_root).as_posix()
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        manifests[relative] = raw
        for name, record in raw.get("formats", {}).items():
            identity = f"catalog:{raw['namespace']}/format/{name}@{record['revision']}"
            formats.setdefault(identity, []).append((relative, record))
    return manifests, formats


def test_source_bare_formats_share_one_manifest_and_no_package_init():
    manifests, formats = _source_manifests()
    formats_path = "pyxsd_catalog/manifests/formats.toml"
    raw = manifests[formats_path]
    assert raw["catalog_version"] == 1
    assert raw["manifest_id"] == "formats"
    assert raw["namespace"] == "pyxsd-catalog"
    assert raw["manifest_revision"] == "2026-12-27"
    assert set(raw) == {
        "catalog_version",
        "manifest_id",
        "namespace",
        "manifest_revision",
        "formats",
    }
    assert set(BARE_FORMATS) <= set(raw["formats"])
    for name, (media_type, representation, extensions) in BARE_FORMATS.items():
        identity = f"catalog:pyxsd-catalog/format/{name}@1"
        occurrences = formats[identity]
        assert len(occurrences) == 1, (identity, [path for path, _ in occurrences])
        path, record = occurrences[0]
        assert path == formats_path, identity
        assert record["media_type"] == media_type
        assert record["representation"] == representation
        assert tuple(record["extensions"]) == extensions
        assert record["description"]
    assert "svg" not in raw["formats"]["png"]["description"].lower()
    # Every bare record, including one added later, is a complete declaration
    # that lives only in the shared manifest and is unique across sources.
    for name, record in raw["formats"].items():
        identity = f"catalog:pyxsd-catalog/format/{name}@{record['revision']}"
        assert record["description"] and record["media_type"]
        assert record["representation"] in {
            "xdm-document",
            "xdm-map",
            "xdm-sequence",
            "resource-package",
            "binary",
        }
        assert [path for path, _ in formats[identity]] == [formats_path]

    # The converter-specific AST formats remain with Pandoc, and every source
    # catalog record identity is unique.
    pandoc_formats = set()
    identities = []
    for path, manifest in manifests.items():
        for kind in (
            "formats",
            "providers",
            "requirements",
            "resources",
            "transforms",
            "formulas",
            "schemas",
            "profiles",
        ):
            for name, record in manifest.get(kind, {}).items():
                if not isinstance(record, dict) or "revision" not in record:
                    continue
                identities.append(
                    f"catalog:{manifest['namespace']}/{kind}/{name}@{record['revision']}"
                )
                if kind == "formats" and "/pandoc/" in path:
                    pandoc_formats.add(f"{name}@{record['revision']}")
    assert len(identities) == len(set(identities))
    assert pandoc_formats == {"pandoc-ast@1", "pandoc-json@1"}

    package = ROOT / "src" / "pyxsd_catalog"
    assert not (package / "pdf").exists()
    assert not (package / "png").exists()
    assert not (package / "manifests" / "__init__.py").exists()


def test_data_only_contribution_discovers_without_package_init(tmp_path, monkeypatch):
    from pyxsd.catalog import Catalog, PackageCatalogSource

    package = tmp_path / "data_only_format_fixture"
    root_manifests = package / "manifests"
    family_manifests = package / "demo" / "manifests"
    root_manifests.mkdir(parents=True)
    family_manifests.mkdir(parents=True)
    (package / "__init__.py").write_text(
        '"""Data-only fixture distribution."""\n', encoding="utf-8"
    )
    (root_manifests / "formats.toml").write_text(
        'catalog_version = 1\nmanifest_id = "formats"\n'
        'namespace = "data-only-fixture"\nmanifest_revision = "1"\n\n'
        '[formats.probe]\nrevision = "1"\ndescription = "Data-only format fixture."\n'
        'representation = "binary"\nmedia_type = "application/x-data-only-fixture"\n'
        'extensions = ["probe"]\n',
        encoding="utf-8",
    )
    (family_manifests / "formats.toml").write_text(
        'catalog_version = 1\nmanifest_id = "demo/formats"\n'
        'namespace = "data-only-fixture"\nmanifest_revision = "1"\n\n'
        '[formats.other]\nrevision = "1"\ndescription = "Nested data-only format fixture."\n'
        'representation = "binary"\nmedia_type = "application/x-other-fixture"\n'
        'extensions = ["other"]\n',
        encoding="utf-8",
    )
    assert not (root_manifests / "__init__.py").exists()
    assert not (package / "demo" / "__init__.py").exists()

    monkeypatch.syspath_prepend(str(tmp_path))
    catalog = Catalog.load([PackageCatalogSource("data_only_format_fixture", recursive=True)])
    probe = catalog.get("catalog:data-only-fixture/format/probe@1")
    assert probe.media_type == "application/x-data-only-fixture"
    assert probe.extensions == ("probe",)
    assert probe.provenance is not None
    assert probe.provenance.manifest_path == "manifests/formats.toml"
    other = catalog.get("catalog:data-only-fixture/format/other@1")
    assert other.provenance is not None
    assert other.provenance.manifest_path == "demo/manifests/formats.toml"
    assert not (root_manifests / "__init__.py").exists()
    assert not (package / "demo" / "__init__.py").exists()


def test_wheel_contains_generic_source_and_migrated_family_manifests(distributions):
    wheel, _ = distributions
    source_root = ROOT / "src"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert "pyxsd_catalog/catalog.py" in names
        for manifest in MIGRATED_MANIFESTS:
            assert manifest in names
        for family in MIGRATED_SCHEMAS:
            assert f"pyxsd_catalog/{family}/schemas.py" not in names
            assert f"pyxsd_catalog/manifests/{family}.toml" not in names
        # The catalog input is exactly the family manifests below
        # ``manifests`` directories; no flat manifest or adapter package ships.
        assert {
            name for name in names if name.startswith("pyxsd_catalog/") and "/manifests/" in name
        } == set(MIGRATED_MANIFESTS)
        assert not {name for name in names if name.startswith(RETIRED_FLAT_PREFIXES)}
        assert set(RETIRED_FLAT_FILES).isdisjoint(names)
        assert "pyxsd_catalog/pdf/__init__.py" not in names
        assert "pyxsd_catalog/png/__init__.py" not in names
        assert "pyxsd_catalog/manifests/__init__.py" not in names
        assert not {
            name for name in names if name.startswith(("pyxsd_catalog/pdf/", "pyxsd_catalog/png/"))
        }
        assert "pyxsd_catalog/_schemas.py" not in names
        assert not {name for name in names if "pyxsd_catalog/adapters/pandoc/" in name}
        for name in (
            "pyxsd_catalog/pandoc/adapters/__init__.py",
            "pyxsd_catalog/pandoc/adapters/adapter.py",
            "pyxsd_catalog/pandoc/adapters/conversion.py",
        ):
            assert archive.read(name) == (source_root / name).read_bytes()
        for name in ("pyxsd_catalog/catalog.py", *MIGRATED_MANIFESTS):
            assert archive.read(name) == (source_root / name).read_bytes()
        # The shared XHTML family owns its composition, adapters, transports,
        # and runner; none of them ship from the retired flat layout.
        for name in XHTML_MODULES:
            assert (
                archive.read(f"pyxsd_catalog/{name}")
                == (source_root / "pyxsd_catalog" / name).read_bytes()
            )
        for name in SVG_MODULES:
            assert (
                archive.read(f"pyxsd_catalog/{name}")
                == (source_root / "pyxsd_catalog" / name).read_bytes()
            )
        for name in HTML_MODULES:
            assert (
                archive.read(f"pyxsd_catalog/{name}")
                == (source_root / "pyxsd_catalog" / name).read_bytes()
            )
        # The generic runner protocol stays shared by the family runners.
        assert {"pyxsd_catalog/runners/_protocol.py", "pyxsd_catalog/runners/__init__.py"} <= names
        assert not {
            name
            for name in names
            if name.startswith((*RETIRED_XHTML_PREFIXES, *RETIRED_SVG_PREFIXES))
            or name in RETIRED_XHTML_FILES
        }

        points = read_entry_points(archive.read(f"{DIST_INFO}/entry_points.txt"))
        # Extras name backends only and every entry point targets the generic
        # source factory or a family-local module: no vocabulary extra and no
        # flat adapter path can survive an accidental edit.
        assert points == {
            "pyxsd.catalog": CATALOG_ENTRY_POINTS,
            "pyxsd.providers": PROVIDER_ENTRY_POINTS,
            "pyxsd.bindings": BINDING_ENTRY_POINTS,
        }
        assert not [
            target
            for group in points.values()
            for target in group.values()
            if target.startswith("pyxsd_catalog.adapters")
        ]
        metadata = archive.read(f"{DIST_INFO}/METADATA").decode("utf-8")
        assert read_metadata_extras(metadata) == BACKEND_DEPENDENCIES
        assert "Provides-Extra: xrechnung" not in metadata
        assert "extra == 'xrechnung'" not in metadata


def test_wheel_and_sdist_ship_exactly_the_embedded_assets(distributions):
    wheel, sdist = distributions
    manifests, _ = _source_manifests()
    declared = {}
    for manifest in manifests.values():
        for resource in manifest.get("resources", {}).values():
            if "path" in resource:
                member = f"pyxsd_catalog/{resource['path']}"
                assert member not in declared
                declared[member] = resource
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert not any(name.startswith("pyxsd_catalog/xslt/") for name in names)
        embedded = {
            name
            for name in names
            if name.startswith("pyxsd_catalog/") and not name.endswith((".py", ".toml"))
        }
        assert embedded == set(declared) | FAMILY_NOTICES
        for name, record in declared.items():
            raw = archive.read(name)
            assert raw == (ROOT / "src" / name).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == record["sha256"]
            assert len(raw) == record["byte_size"]
        for name in (
            "pyxsd_catalog/xrechnung/adapters/reportlab.py",
            "pyxsd_catalog/xrechnung/runners/reportlab.py",
            "pyxsd_catalog/xrechnung/presentation.py",
        ):
            assert archive.read(name) == (ROOT / "src" / name).read_bytes()
        assert not {name for name in names if "xrechnung_reportlab" in name}
        assert "pyxsd_catalog/runners/reportlab.py" not in names
        assert "pyxsd_catalog/xrechnung/schemas.py" not in names
        assert "pyxsd_catalog/xrechnung/reportlab.py" not in names
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix("pyxsd_catalog-0.1.0/"): member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert not any(name.startswith("src/pyxsd_catalog/xslt/") for name in files)
        assert {
            name
            for name in files
            if name.startswith("src/pyxsd_catalog/") and not name.endswith((".py", ".toml"))
        } == {f"src/{name}" for name in set(declared) | FAMILY_NOTICES}
        for name in declared:
            assert (
                archive.extractfile(files[f"src/{name}"]).read()
                == (ROOT / "src" / name).read_bytes()
            )
        assert "components/xrechnung" not in files
        assert not any(name.startswith("components/xrechnung/") for name in files)
        assert "src/pyxsd_catalog/manifests/xrechnung.toml" not in files
        assert "src/pyxsd_catalog/manifests/profiles.toml" not in files


def test_legal_files_accompany_their_content_in_source_wheel_sdist_and_install(distributions):
    wheel, sdist = distributions
    installed = importlib.metadata.distribution("pyxsd-catalog")
    installed_members = {str(path) for path in installed.files}
    with zipfile.ZipFile(wheel) as wheel_zip, tarfile.open(sdist, "r:gz") as source_tar:
        for member in sorted(FAMILY_NOTICES):
            source = (ROOT / "src" / member).read_bytes()
            assert source.strip()
            assert wheel_zip.read(member) == source
            assert source_tar.extractfile(f"pyxsd_catalog-0.1.0/src/{member}").read() == source
            assert member in installed_members
            assert installed.locate_file(member).read_bytes() == source
        for name in ("LICENSE", "NOTICE"):
            source = (ROOT / name).read_bytes()
            assert wheel_zip.read(f"{DIST_INFO}/licenses/{name}") == source
            assert source_tar.extractfile(f"pyxsd_catalog-0.1.0/{name}").read() == source
        for family in ("citygml", "musicxml"):
            member = f"components/{family}/SOURCES.md"
            assert "Apache-2.0" in (ROOT / member).read_text(encoding="utf-8")
            assert member not in wheel_zip.namelist()
            assert f"pyxsd_catalog-0.1.0/{member}" not in source_tar.getnames()


def test_sdist_pyproject_declares_backend_extras_and_family_entry_points(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        member = next(
            member
            for member in archive.getmembers()
            if member.name == "pyxsd_catalog-0.1.0/pyproject.toml"
        )
        config = tomllib.loads(archive.extractfile(member).read().decode("utf-8"))
    assert config["project"]["dependencies"] == ["pyxsd>=1.6,<2"]
    assert config["project"]["optional-dependencies"] == BACKEND_DEPENDENCIES
    assert config["project"]["entry-points"] == {
        "pyxsd.catalog": CATALOG_ENTRY_POINTS,
        "pyxsd.providers": PROVIDER_ENTRY_POINTS,
        "pyxsd.bindings": BINDING_ENTRY_POINTS,
    }
    # The whole family package ships: no transitional exclusion of flat
    # manifests remains in the build configuration.
    assert config["tool"]["hatch"]["build"]["targets"]["wheel"] == {
        "packages": ["src/pyxsd_catalog"]
    }


def test_sdist_ships_the_inventory_generator_unchanged(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        member = next(
            member
            for member in archive.getmembers()
            if member.name == "pyxsd_catalog-0.1.0/scripts/generate_extension_inventory.py"
        )
        shipped = archive.extractfile(member).read()
    # The contributor tool ships with the source distribution exactly as the
    # checkout has it.
    assert shipped == (ROOT / "scripts" / "generate_extension_inventory.py").read_bytes()


def test_sdist_ships_the_route_matrix_generator_and_document_unchanged(distributions):
    wheel, sdist = distributions
    prefix = "pyxsd_catalog-0.1.0/"
    with tarfile.open(sdist, "r:gz") as archive:
        members = {
            member.name.removeprefix(prefix): member
            for member in archive.getmembers()
            if member.isfile()
        }
        for relative in ("scripts/generate_route_matrix.py", "docs/routes.md"):
            assert relative in members, relative
            shipped = archive.extractfile(members[relative]).read()
            # The generator and its generated document ship exactly as the
            # checkout has them, so ``--check`` from an unpacked sdist is green.
            assert shipped == (ROOT / relative).read_bytes()
    # Documentation and contributor tools never enter the wheel.
    with zipfile.ZipFile(wheel) as wheel_zip:
        assert not any(name.startswith(("docs/", "scripts/")) for name in wheel_zip.namelist())


def test_sdist_contains_every_family_manifest_and_no_flat_layout(distributions):
    _, sdist = distributions
    prefix = "pyxsd_catalog-0.1.0/"
    with tarfile.open(sdist, "r:gz") as archive:
        files = {
            member.name.removeprefix(prefix): member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert "src/pyxsd_catalog/catalog.py" in files
        for manifest in MIGRATED_MANIFESTS:
            assert f"src/{manifest}" in files
        for family in MIGRATED_SCHEMAS:
            assert f"src/pyxsd_catalog/{family}/schemas.py" not in files
            assert f"src/pyxsd_catalog/manifests/{family}.toml" not in files
        assert "src/pyxsd_catalog/_schemas.py" not in files
        assert not any("src/pyxsd_catalog/adapters/pandoc/" in name for name in files)
        assert "src/pyxsd_catalog/pandoc/schemas.py" not in files
        # Exactly the family manifests are catalog input: the flat manifest
        # bucket and adapter package are gone from the source distribution.
        packaged = {name.removeprefix("src/") for name in files}
        assert {
            name for name in packaged if name.startswith("pyxsd_catalog/") and "/manifests/" in name
        } == set(MIGRATED_MANIFESTS)
        assert not {name for name in packaged if name.startswith(RETIRED_FLAT_PREFIXES)}
        assert set(RETIRED_FLAT_FILES).isdisjoint(packaged)
        assert not {
            name
            for name in packaged
            if name.startswith(("pyxsd_catalog/pdf/", "pyxsd_catalog/png/"))
        }
        assert "pyxsd_catalog/manifests/__init__.py" not in packaged
        for name in XHTML_MODULES:
            assert f"src/pyxsd_catalog/{name}" in files
        for name in SVG_MODULES:
            assert f"src/pyxsd_catalog/{name}" in files
        for name in HTML_MODULES:
            assert f"src/pyxsd_catalog/{name}" in files
        assert "src/pyxsd_catalog/runners/_protocol.py" in files
        assert not any(
            name.removeprefix("src/").startswith((*RETIRED_XHTML_PREFIXES, *RETIRED_SVG_PREFIXES))
            or name.removeprefix("src/") in RETIRED_XHTML_FILES
            for name in files
        )
        for name in (
            "src/pyxsd_catalog/pandoc/adapters/__init__.py",
            "src/pyxsd_catalog/pandoc/adapters/adapter.py",
            "src/pyxsd_catalog/pandoc/adapters/conversion.py",
        ):
            assert name in files
        for name in (
            "src/pyxsd_catalog/catalog.py",
            "src/pyxsd_catalog/runners/__init__.py",
            "src/pyxsd_catalog/runners/_protocol.py",
            *(f"src/pyxsd_catalog/{name}" for name in HTML_MODULES),
            *(f"src/{manifest}" for manifest in MIGRATED_MANIFESTS),
        ):
            member = files[name]
            assert archive.extractfile(member).read() == (ROOT / name).read_bytes()


def test_project_metadata_notice_classifiers_and_ruff_config():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = config["project"]
    assert project["name"] == "pyxsd-catalog"
    assert project["version"] == "0.1.0"
    assert project["requires-python"] == ">=3.11"
    assert project["dependencies"] == ["pyxsd>=1.6,<2"]
    assert project["optional-dependencies"] == {
        "html5lib": ["html5lib>=1.1"],
        "reportlab": ["reportlab>=5,<6"],
        "weasyprint": ["weasyprint>=70,<71"],
    }
    assert project["license"] == "Apache-2.0"
    assert "BSD" not in project["license"] and "GPL" not in project["license"]
    assert project["license-files"] == ["LICENSE", "NOTICE"]
    assert not (ROOT / "licenses").exists()
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "BSD" not in notice and "GPL" not in notice
    assert "Apache-2.0" in notice
    for phrase in (
        "components/citygml/",
        "components/musicxml/",
        "components/ubl/",
        "src/pyxsd_catalog/xrechnung/assets/",
        "src/pyxsd_catalog/xhtml/assets/",
        "copyright-documents",
        "copyright-software",
        "ipr-notice#Legal_Disclaimer",
        "ipr-notice#W3C_Trademarks",
        "by-sa/3.0",
    ):
        assert phrase not in notice, phrase
    classifiers = {
        item.removeprefix("Programming Language :: Python :: ")
        for item in project["classifiers"]
        if item.startswith("Programming Language :: Python :: 3.")
    }
    assert classifiers == {"3.11", "3.12", "3.13", "3.14", "3.15"}
    ruff = config["tool"]["ruff"]
    assert ruff["target-version"] == "py311"
    assert ruff["line-length"] == 100
    assert ruff["src"] == ["src", "tests"]
    assert set(ruff["lint"]["select"]) == {"E", "W", "F", "I", "B", "C4", "UP", "SIM", "RUF"}
    assert ruff["lint"]["ignore"] == ["E501"]
    assert not config["tool"].get("uv", {}).get("sources")
