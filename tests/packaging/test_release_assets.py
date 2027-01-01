"""Release assets, compatibility metadata, and verification contracts for v1 records."""

from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.metadata
import importlib.util
import io
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pyxsd.catalog import (
    Catalog,
    CatalogConflict,
    CatalogId,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FileCatalogSource,
    FormulaPreflight,
    ProviderRecord,
    ResourceCache,
    ResourceRecord,
    ResourceVerificationError,
    VerifiedResourceStore,
    core_catalog_source,
    import_bundle,
    resolve_formula,
)
from pyxsd.pipeline import (
    DocumentProvenance,
    FormatRef,
    PipelineDocument,
    RoutePlanner,
    RoutePlanningError,
    RoutePreferences,
    SourceRef,
)
from pyxsd.providers import ProviderProbe, ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog import release
from pyxsd_catalog.release import ReleaseMetadataError

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_release_assets.py"
VERSION = "0.1.0"
TAG = "v0.1.0"
FORMULA = "catalog:demo/formula/demo@1"
TRANSFORM = "catalog:demo/transform/demo@1"
OTHER_TRANSFORM = "catalog:demo/transform/other@1"
RESOURCE = "catalog:demo/resource/data@1"
ROUTE = "formula-route-" + "a" * 64
OTHER_ROUTE = "formula-route-" + "b" * 64
BUNDLE_NAME = release.release_asset_name(FORMULA, VERSION, ROUTE)
OTHER_BUNDLE_NAME = release.release_asset_name(FORMULA, VERSION, OTHER_ROUTE)
WHEEL_NAME = release.wheel_asset_name(VERSION)
CORE_XSLT = "catalog:pyxsd/provider/xslt@1"
SITE_ASSET = "pyxsd_catalog/demo/assets/site.css"
SITE_NOTICE = "pyxsd_catalog/demo/SOURCES.md"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_release_assets", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def builder():
    return load_builder()


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_release_admits_exactly_the_installed_package_resources(builder, tmp_path):
    package = ROOT / "src" / "pyxsd_catalog"
    declared = {}
    for manifest in package.glob("**/manifests/**/*.toml"):
        raw = tomllib.loads(manifest.read_text(encoding="utf-8"))
        for name, item in raw.get("resources", {}).items():
            if "path" in item:
                identity = f"catalog:{raw['namespace']}/resource/{name}@{item['revision']}"
                member = f"pyxsd_catalog/{item['path']}"
                assert member not in declared
                data = (package / item["path"]).read_bytes()
                assert (_hash_bytes(data), len(data)) == (item["sha256"], item["byte_size"])
                declared[member] = (identity, item)
    discovered = {
        f"pyxsd_catalog/{record.path}": record
        for record in Catalog.discover().records.values()
        if isinstance(record, ResourceRecord) and record.path is not None
    }
    candidate = _fake_release_wheel(ROOT, VERSION, tmp_path)
    wheel = builder._verify_wheel_snapshot(candidate, ROOT, VERSION)
    admitted = {entry["member"]: entry for entry in wheel["package_assets"]}
    assert set(admitted) == set(declared) == set(discovered)
    for member, (identity, item) in declared.items():
        record = discovered[member]
        assert str(record.id) == identity
        assert admitted[member] == {
            "member": member,
            "resource_id": identity,
            "sha256": record.sha256,
            "size": record.byte_size,
            "media_type": item["media_type"],
            "license": item["license"],
        }


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("digest", "digest"),
        ("size", "size"),
        ("media", "media_type"),
        ("license", "license"),
        ("invalid-toml", "invalid package manifest"),
        ("invalid-identity", "identity"),
        ("invalid-name", "member path"),
        ("extra", "undeclared"),
        ("markdown", "undeclared"),
        ("traversal", "path"),
        ("missing", "missing"),
        ("notice", "SOURCES.md"),
        ("empty-notice", "is empty"),
        ("orphan-notice", "without owning manifests"),
        ("duplicate", "duplicate"),
        ("symlink", "symlink"),
        ("root-symlink", "symlink"),
        ("large-notice", "family notice.*size limit"),
        ("large-manifest", "package manifest.*size limit"),
        ("many-members", "member or byte limit"),
        ("valid", None),
    ],
)
def test_release_source_rejects_invalid_package_assets(
    builder, tmp_path, monkeypatch, change, message
):
    family = tmp_path / "src/pyxsd_catalog/demo"
    (family / "manifests").mkdir(parents=True)
    (family / "assets").mkdir()
    data = b"arbitrary binary payload"
    path = "demo/assets/template.bin"
    digest = _hash_bytes(data)
    size = len(data)
    media = "application/octet-stream"
    license_field = 'license = "Apache-2.0"\n'
    if change == "digest":
        digest = "e" * 64
    if change == "size":
        size += 1
    if change == "media":
        media = "not a media type"
    if change == "license":
        license_field = ""
    if change == "traversal":
        path = "demo/assets/../assets/template.bin"
    if change != "missing":
        asset = family / "assets/template.bin"
        if change == "symlink":
            outside = tmp_path / "outside.bin"
            outside.write_bytes(data)
            asset.symlink_to(outside)
        else:
            asset.write_bytes(data)
    if change != "notice":
        (family / "SOURCES.md").write_text(
            "" if change == "empty-notice" else "Synthetic asset source.\n",
            encoding="utf-8",
        )
    if change == "orphan-notice":
        orphan = family.parent / "orphan"
        orphan.mkdir()
        (orphan / "SOURCES.md").write_text("An orphan note.\n", encoding="utf-8")
    if change == "invalid-name":
        (family / "invalid name.py").write_bytes(b"")
    if change == "extra":
        (family / "assets/undeclared.css").write_bytes(data)
    if change == "markdown":
        (family / "assets/RANDOM.md").write_bytes(data)
    resource = (
        f'revision = "1"\npath = "{path}"\nsha256 = "{digest}"\nbyte_size = {size}\n'
        f'media_type = "{media}"\n{license_field}'
    )
    manifest = 'namespace = "demo"\n[resources.template]\n' + resource
    if change == "duplicate":
        manifest += "[resources.second]\n" + resource
    if change == "invalid-identity":
        manifest = manifest.replace('namespace = "demo"', "namespace = 42")
    if change == "invalid-toml":
        manifest += "[incomplete\n"
    (family / "manifests/source.toml").write_text(manifest, encoding="utf-8")
    if change == "root-symlink":
        package = family.parent
        moved = tmp_path / "real-package"
        package.rename(moved)
        package.symlink_to(moved, target_is_directory=True)
    if change in {"large-notice", "large-manifest"}:
        monkeypatch.setattr(
            release, "_MAX_WHEEL_METADATA_BYTES", 10 if change == "large-notice" else 40
        )
    if change == "many-members":
        monkeypatch.setattr(release, "_MAX_WHEEL_MEMBERS", 2)
    for name in ("LICENSE", "NOTICE"):
        (tmp_path / name).write_text("Synthetic legal file.\n", encoding="utf-8")
    wheel = _fake_release_wheel(tmp_path, VERSION, tmp_path)
    if message is None:
        contents = builder._verify_wheel_snapshot(wheel, tmp_path, VERSION)
        assert contents["package_assets"] == [
            {
                "resource_id": "catalog:demo/resource/template@1",
                "member": f"pyxsd_catalog/{path}",
                "sha256": digest,
                "size": size,
                "media_type": media,
                "license": "Apache-2.0",
            }
        ]
        return
    with pytest.raises(RuntimeError, match=message):
        builder._verify_wheel_snapshot(wheel, tmp_path, VERSION)


def _file_info(member: str, data: bytes) -> dict[str, object]:
    return {"member": member, "sha256": _hash_bytes(data), "size": len(data)}


def _wheel_bytes(*, legal: dict[str, bytes], extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("pyxsd_catalog/__init__.py", b"# synthetic package\n")
        if extra:
            for name, data in extra.items():
                archive.writestr(name, data)
        for member, data in legal.items():
            archive.writestr(
                f"pyxsd_catalog-{VERSION}.dist-info/licenses/{member}",
                data,
            )
    return buffer.getvalue()


def _bundle_doc(route: str = ROUTE) -> dict[str, object]:
    resource_bytes = b"synthetic resource bytes\n"
    resource_digest = _hash_bytes(resource_bytes)
    resource = {
        "resource_id": RESOURCE,
        "member": f"objects/{resource_digest}",
        "digest": resource_digest,
        "size": len(resource_bytes),
        "archive_entry": None,
        "entry_sha256": None,
        "license": "Apache-2.0",
        "source_url": "https://example.invalid/data",
    }
    transform = OTHER_TRANSFORM if route == OTHER_ROUTE else TRANSFORM
    return {
        "kind": "bundle",
        "formula": FORMULA,
        "route": route,
        "transforms": [transform],
        "name": release.release_asset_name(FORMULA, VERSION, route),
        "sha256": _hash_bytes(b"synthetic bundle payload\n"),
        "size": len(b"synthetic bundle payload\n"),
        "namespace": "demo",
        "manifest_revision": "1",
        "records": sorted([FORMULA, transform, RESOURCE]),
        "core_providers": [],
        "resources": [resource],
        "licenses": [
            {
                "resource_id": RESOURCE,
                "member": "licenses/upstream",
                "license": "Apache-2.0",
                "sha256": "b" * 64,
                "size": 12,
            }
        ],
        "notice": {"member": "NOTICE", "sha256": "c" * 64, "size": 40},
        "bundle_json": {"member": "bundle.json", "sha256": "d" * 64, "size": 80},
    }


def _bundle_bytes(
    raw: bytes, *, member: str = "bundle.json", kind: bytes = tarfile.REGTYPE
) -> bytes:
    name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    codec = importlib.import_module(name)
    buffer = io.BytesIO()
    with (
        codec.open(buffer, "wb") as stream,
        tarfile.open(fileobj=stream, mode="w|", format=tarfile.USTAR_FORMAT) as archive,
    ):
        header = tarfile.TarInfo(member)
        header.type = kind
        header.size = len(raw)
        archive.addfile(header, io.BytesIO(raw))
    return buffer.getvalue()


def _truncated_bundle_index(raw: bytes) -> bytes:
    name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    codec = importlib.import_module(name)
    header = tarfile.TarInfo("bundle.json")
    header.size = len(raw) + 1
    buffer = io.BytesIO()
    with codec.open(buffer, "wb") as stream:
        stream.write(header.tobuf(format=tarfile.USTAR_FORMAT) + raw)
    return buffer.getvalue()


def _create_synthetic_release(directory: Path, *, bundles: dict | None = None) -> tuple[Path, dict]:
    directory.mkdir(parents=True, exist_ok=True)
    legal_files = {member: f"legal {member}\n".encode() for member in sorted(release.LEGAL_MEMBERS)}
    css = b"body { color: black }\n"
    source = b"Site stylesheet source.\n"
    wheel_bytes = _wheel_bytes(
        legal=legal_files,
        extra={
            SITE_ASSET: css,
            SITE_NOTICE: source,
            "pyxsd_catalog/demo/manifests/source.toml": (
                'namespace = "demo"\n[resources.data]\nrevision = "1"\n'
                'path = "demo/assets/site.css"\n'
                f'sha256 = "{_hash_bytes(css)}"\nbyte_size = {len(css)}\n'
                'media_type = "text/css"\nlicense = "MIT"\n'
            ).encode(),
        },
    )
    selected = {ROUTE: _bundle_doc()} if bundles is None else bundles
    provisional = {
        "schema_version": release.RELEASE_SCHEMA_VERSION,
        "catalog": {"name": release.DISTRIBUTION, "version": VERSION, "tag": TAG},
        "origin": release.DEFAULT_ORIGIN,
        "compatibility": {
            "core": release.SUPPORTED_CORE_RANGE,
            "manifest_versions": list(release.MANIFEST_VERSIONS),
            "provider_protocols": list(release.PROVIDER_PROTOCOLS),
        },
        "legal": [_file_info(member, legal_files[member]) for member in sorted(legal_files)],
        "catalog_records": sorted([FORMULA, TRANSFORM, OTHER_TRANSFORM, RESOURCE]),
        "catalog_resources": [RESOURCE],
        "assets": {
            "wheel": {
                "kind": "wheel",
                "name": WHEEL_NAME,
                "sha256": "0" * 64,
                "size": 0,
                "package_assets": [
                    {
                        **_file_info(SITE_ASSET, css),
                        "resource_id": RESOURCE,
                        "media_type": "text/css",
                        "license": "MIT",
                    }
                ],
                "family_notices": [_file_info(SITE_NOTICE, source)],
            },
            "bundles": selected,
        },
    }
    assert release.core_release_index(provisional)["version"] == 1
    document = copy.deepcopy(provisional)
    document["assets"]["wheel"].update(
        {"sha256": _hash_bytes(wheel_bytes), "size": len(wheel_bytes)}
    )
    for entry in document["assets"]["bundles"].values():
        index = release.canonical_json({"records": entry["records"]})
        bundle_bytes = _bundle_bytes(index)
        entry["bundle_json"] = _file_info("bundle.json", index)
        entry.update(sha256=_hash_bytes(bundle_bytes), size=len(bundle_bytes))
        (directory / entry["name"]).write_bytes(bundle_bytes)
    assert release.validate_release_index(document) is None
    core_bytes = release.canonical_json(release.core_release_index(document))
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    (directory / release.CORE_RELEASE_INDEX_NAME).write_bytes(core_bytes)
    (directory / WHEEL_NAME).write_bytes(wheel_bytes)
    files = sorted(
        path.name
        for path in directory.iterdir()
        if path.is_file() and path.name != release.CHECKSUMS_NAME
    )
    (directory / release.CHECKSUMS_NAME).write_text(
        "".join(f"{_hash_bytes((directory / name).read_bytes())}  {name}\n" for name in files),
        encoding="utf-8",
    )
    return directory, document


@pytest.fixture
def synthetic_release(tmp_path):
    return _create_synthetic_release(tmp_path / "release")


def _valid_synthetic(synthetic_release):
    directory, document = synthetic_release
    return directory, copy.deepcopy(document)


def _set(path, value):
    def mutate(document):
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return mutate


def _delete(path):
    def mutate(document):
        target = document
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]

    return mutate


def _at(path, transform):
    def mutate(document):
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = transform(target[path[-1]])

    return mutate


def _add_route(document):
    document["assets"]["bundles"][OTHER_ROUTE] = _bundle_doc(OTHER_ROUTE)
    return document


# ---------------------------------------------------------------------------
# compatibility ranges and deterministic names


def test_compatibility_range_and_name_contracts():
    assert release.LEGAL_MEMBERS == ("LICENSE", "NOTICE")
    assert release.SUPPORTED_CORE_RANGE == ">=1.6,<2"
    assert release.MANIFEST_VERSIONS == (1,)
    assert release.core_version_compatible("1.6.0")
    assert release.core_version_compatible("1.9.9")
    assert not release.core_version_compatible("1.5.0")
    assert not release.core_version_compatible("2.0.0")
    assert release.core_version_compatible("1.7.0", "<=1.7,>1.6,==1.7.0")
    assert not release.core_version_compatible("1.6.5", ">1.6.5")
    assert not release.core_version_compatible("1.6.5", "<1.6.5")
    assert not release.core_version_compatible("1.6.5", "==1.6.4")


@pytest.mark.parametrize(
    ("version", "specifier", "message"),
    [
        ("1.6.0rc1", release.SUPPORTED_CORE_RANGE, "version"),
        ("1.6.0.1", release.SUPPORTED_CORE_RANGE, "version"),
        ("1.6", release.SUPPORTED_CORE_RANGE, "version"),
        ("", release.SUPPORTED_CORE_RANGE, "version"),
        ("1.6.0", ">=1.6.0,", "range"),
        ("1.6.0", "~=1.6", "range"),
        ("1.6.0", ">=1.6.0, <1.7", "range"),
        ("1.6.0", "", "range"),
        ("1.6.0", 3, "range"),
    ],
)
def test_invalid_versions_and_ranges_fail_closed(version, specifier, message):
    with pytest.raises(ReleaseMetadataError, match=message):
        release.core_version_compatible(version, specifier)


def test_asset_names_are_deterministic_and_validate_inputs():
    assert release.wheel_asset_name(VERSION) == WHEEL_NAME
    assert release.release_asset_name(FORMULA, VERSION) == ("pyxsd_catalog-demo-1-0.1.0.tar.zst")
    assert release.release_asset_name(FORMULA, VERSION, ROUTE) == BUNDLE_NAME
    assert release.release_asset_name("catalog:demo/formula/a.b@v2-rc", "1.2.3", ROUTE) == (
        "pyxsd_catalog-a.b-v2-rc-aaaaaaaaaaaa-1.2.3.tar.zst"
    )
    for value in ("catalog:demo/resource/data@1", "catalog:demo/formula/demo", 7):
        with pytest.raises(ReleaseMetadataError):
            release.release_asset_name(value, VERSION)
    for value in ("route-abc", "formula-route-short", 7):
        with pytest.raises(ReleaseMetadataError, match="route"):
            release.release_asset_name(FORMULA, VERSION, value)
    with pytest.raises(ReleaseMetadataError, match="version"):
        release.wheel_asset_name("v0.1.0")
    with pytest.raises(ReleaseMetadataError, match="version"):
        release.release_asset_name(FORMULA, "0.1")


# ---------------------------------------------------------------------------
# metadata validation


def test_release_schema_is_version_three_and_core_projection_is_version_one(tmp_path):
    _directory, document = _create_synthetic_release(tmp_path / "release-schema")
    assert release.RELEASE_SCHEMA_VERSION == 3
    assert document["schema_version"] == 3
    assert release.core_release_index(document)["version"] == 1


def test_release_index_rejects_core_provider_claimed_as_catalog_owned(synthetic_release):
    _, document = _valid_synthetic(synthetic_release)
    document["catalog_records"] = sorted([*document["catalog_records"], CORE_XSLT])
    with pytest.raises(ReleaseMetadataError, match=r"core record.*catalog_records"):
        release.validate_release_index(document)


def test_release_index_rejects_untrusted_core_provider(synthetic_release):
    directory, document = _valid_synthetic(synthetic_release)
    document["assets"]["bundles"][ROUTE]["core_providers"] = ["catalog:pyxsd/provider/impostor@1"]
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    with pytest.raises(ReleaseMetadataError, match="unsupported core provider"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_core_projection_sorts_formulas_and_picks_first_route(tmp_path):
    document = {
        "schema_version": release.RELEASE_SCHEMA_VERSION,
        "catalog": {"name": release.DISTRIBUTION, "version": VERSION, "tag": TAG},
        "origin": release.DEFAULT_ORIGIN,
        "compatibility": {
            "core": release.SUPPORTED_CORE_RANGE,
            "manifest_versions": list(release.MANIFEST_VERSIONS),
            "provider_protocols": list(release.PROVIDER_PROTOCOLS),
        },
        "legal": [
            _file_info(member, f"legal {member}\n".encode())
            for member in sorted(release.LEGAL_MEMBERS)
        ],
        "catalog_records": sorted([FORMULA, TRANSFORM, OTHER_TRANSFORM, RESOURCE]),
        "catalog_resources": [RESOURCE],
        "assets": {
            "wheel": {
                "kind": "wheel",
                "name": WHEEL_NAME,
                "sha256": "0" * 64,
                "size": 0,
                "package_assets": [],
                "family_notices": [],
            },
            "bundles": {ROUTE: _bundle_doc(ROUTE), OTHER_ROUTE: _bundle_doc(OTHER_ROUTE)},
        },
    }
    core = release.core_release_index(document)
    assert list(core["assets"]) == [FORMULA]
    assert core["assets"][FORMULA]["name"] == release.release_asset_name(FORMULA, VERSION, ROUTE)


SYNTH_INVALID = [
    ("root-not-object", lambda d: d.clear() or None, "release index"),
    ("missing-key", _delete(["origin"]), "keys"),
    ("extra-key", _set(["surprise"], 1), "keys"),
    ("schema-bool", _set(["schema_version"], True), "schema version"),
    ("schema-two", _set(["schema_version"], 2), "schema version"),
    ("catalog-type", _set(["catalog"], []), "catalog"),
    ("catalog-key", _set(["catalog", "extra"], 1), "keys"),
    ("catalog-name", _set(["catalog", "name"], "other"), "catalog name"),
    ("tag-mismatch", lambda d: d["catalog"].update({"tag": "v0.2.0"}), "tag"),
    ("tag-unsafe", lambda d: d["catalog"].update({"tag": "latest"}), "tag"),
    ("origin-http", _set(["origin"], "http://example.invalid/releases"), "origin"),
    ("origin-query", _set(["origin"], "https://example.invalid/r?x=1"), "origin"),
    ("origin-userinfo", _set(["origin"], "https://u@example.invalid/r"), "origin"),
    ("origin-float-port", _set(["origin"], "https://example.invalid:99999/r"), "origin"),
    ("origin-blank", _set(["origin"], "  "), "origin"),
    ("compat-type", _set(["compatibility"], []), "compatibility"),
    ("compat-key", _set(["compatibility", "extra"], 1), "keys"),
    ("compat-core", _set(["compatibility", "core"], ">=1.5,<2"), "compatibility.core"),
    (
        "compat-manifest-bool",
        _set(["compatibility", "manifest_versions"], [True]),
        "manifest_versions",
    ),
    (
        "compat-manifest-wrong",
        _set(["compatibility", "manifest_versions"], [1, 2]),
        "manifest_versions",
    ),
    (
        "compat-provider-wrong",
        _set(["compatibility", "provider_protocols"], ["2"]),
        "provider_protocols",
    ),
    ("legal-type", _set(["legal"], {}), "legal"),
    ("legal-member", _set(["legal", 0, "member"], "other"), "legal member"),
    ("legal-order", lambda d: d["legal"].reverse(), "legal"),
    ("legal-digest", _set(["legal", 0, "sha256"], "ABC"), "sha256"),
    ("legal-size", _set(["legal", 0, "size"], True), "size"),
    ("records-type", _set(["catalog_records"], "x"), "catalog record"),
    ("records-non-id", _set(["catalog_records", 0], "bogus"), "catalog record"),
    ("records-order", lambda d: d["catalog_records"].reverse(), "catalog_records"),
    (
        "records-duplicate",
        lambda d: d["catalog_records"].append(d["catalog_records"][-1]),
        "catalog_records",
    ),
    ("resources-kind", _set(["catalog_resources", 0], FORMULA), "catalog_resources"),
    (
        "resources-outside",
        _set(["catalog_resources"], ["catalog:demo/resource/missing@1"]),
        "catalog_resources",
    ),
    ("assets-type", _set(["assets"], []), "assets"),
    ("assets-key", _set(["assets", "extra"], 1), "keys"),
    ("wheel-type", _set(["assets", "wheel"], []), "wheel"),
    ("wheel-kind", _set(["assets", "wheel", "kind"], "bundle"), "wheel"),
    ("wheel-name", _set(["assets", "wheel", "name"], "wrong.whl"), "wheel"),
    ("bundles-type", _set(["assets", "bundles"], []), "bundles"),
    (
        "bundles-route-key",
        lambda d: d["assets"].update({"bundles": {"not-a-route": d["assets"]["bundles"][ROUTE]}}),
        "route ID",
    ),
    (
        "bundles-unsorted",
        lambda d: (
            d["assets"]["bundles"].update({OTHER_ROUTE: _bundle_doc(OTHER_ROUTE)})
            or d["assets"].update(
                {
                    "bundles": {
                        OTHER_ROUTE: d["assets"]["bundles"][OTHER_ROUTE],
                        ROUTE: d["assets"]["bundles"][ROUTE],
                    }
                }
            )
        ),
        "sorted",
    ),
    ("bundle-type", _set(["assets", "bundles", ROUTE], []), "bundle"),
    ("bundle-missing", _delete(["assets", "bundles", ROUTE, "kind"]), "keys"),
    ("bundle-kind", _set(["assets", "bundles", ROUTE, "kind"], "wheel"), "bundle"),
    (
        "bundle-route-mismatch",
        _set(["assets", "bundles", ROUTE, "route"], OTHER_ROUTE),
        "route field",
    ),
    (
        "bundle-formula",
        _set(["assets", "bundles", ROUTE, "formula"], "catalog:demo/formula/other@1"),
        "formula",
    ),
    (
        "bundle-formula-outside",
        lambda d: d["assets"].update(
            {
                "bundles": {
                    ROUTE: {
                        **_bundle_doc(),
                        "formula": "catalog:demo/formula/missing@1",
                        "name": release.release_asset_name(
                            "catalog:demo/formula/missing@1", VERSION, ROUTE
                        ),
                    }
                }
            }
        ),
        "catalog_records",
    ),
    (
        "bundle-transforms-type",
        _set(["assets", "bundles", ROUTE, "transforms"], {}),
        "bundle transform",
    ),
    ("bundle-transforms-empty", _set(["assets", "bundles", ROUTE, "transforms"], []), "empty"),
    (
        "bundle-transforms-kind",
        _set(["assets", "bundles", ROUTE, "transforms"], [RESOURCE]),
        "transform",
    ),
    (
        "bundle-transforms-duplicate",
        _set(["assets", "bundles", ROUTE, "transforms"], [TRANSFORM, TRANSFORM]),
        "unique",
    ),
    (
        "bundle-transforms-outside",
        _set(["assets", "bundles", ROUTE, "transforms"], ["catalog:demo/transform/missing@1"]),
        "catalog_records",
    ),
    ("bundle-name", _set(["assets", "bundles", ROUTE, "name"], "wrong.tar.zst"), "bundle"),
    ("bundle-namespace", _set(["assets", "bundles", ROUTE, "namespace"], "other"), "namespace"),
    (
        "bundle-revision",
        _set(["assets", "bundles", ROUTE, "manifest_revision"], ""),
        "manifest_revision",
    ),
    (
        "bundle-records-order",
        lambda d: d["assets"]["bundles"][ROUTE]["records"].append(FORMULA),
        "records",
    ),
    (
        "bundle-records-outside",
        _set(["assets", "bundles", ROUTE, "records"], ["catalog:demo/resource/missing@1"]),
        "records",
    ),
    (
        "bundle-records-omit-formula",
        _set(["assets", "bundles", ROUTE, "records"], sorted([TRANSFORM, RESOURCE])),
        "omit its formula",
    ),
    (
        "bundle-records-omit-transform",
        _set(["assets", "bundles", ROUTE, "records"], sorted([FORMULA, RESOURCE])),
        "omit its transform",
    ),
    ("bundle-resources-type", _set(["assets", "bundles", ROUTE, "resources"], {}), "resources"),
    ("bundle-resource-type", _set(["assets", "bundles", ROUTE, "resources", 0], []), "resource"),
    (
        "bundle-resource-key",
        _delete(["assets", "bundles", ROUTE, "resources", 0, "digest"]),
        "keys",
    ),
    (
        "bundle-resource-kind",
        _set(["assets", "bundles", ROUTE, "resources", 0, "resource_id"], FORMULA),
        "resource",
    ),
    (
        "bundle-resource-outside",
        _set(
            ["assets", "bundles", ROUTE, "resources", 0, "resource_id"],
            "catalog:demo/resource/missing@1",
        ),
        "resource",
    ),
    (
        "bundle-resource-member",
        _set(["assets", "bundles", ROUTE, "resources", 0, "member"], "objects/other"),
        "member",
    ),
    (
        "bundle-resource-digest",
        _set(["assets", "bundles", ROUTE, "resources", 0, "digest"], "z" * 64),
        "digest",
    ),
    (
        "bundle-resource-size",
        _set(["assets", "bundles", ROUTE, "resources", 0, "size"], -1),
        "size",
    ),
    (
        "bundle-resource-archive",
        _set(["assets", "bundles", ROUTE, "resources", 0, "archive_entry"], 3),
        "archive_entry",
    ),
    (
        "bundle-resource-entry",
        _set(["assets", "bundles", ROUTE, "resources", 0, "entry_sha256"], "short"),
        "entry_sha256",
    ),
    (
        "bundle-resource-entry-no-archive",
        lambda d: d["assets"]["bundles"][ROUTE]["resources"][0].update(
            {"archive_entry": None, "entry_sha256": "a" * 64}
        ),
        "entry_sha256",
    ),
    (
        "bundle-resource-license",
        _set(["assets", "bundles", ROUTE, "resources", 0, "license"], ""),
        "license",
    ),
    (
        "bundle-resource-url",
        _set(
            ["assets", "bundles", ROUTE, "resources", 0, "source_url"], "http://example.invalid/x"
        ),
        "source_url",
    ),
    ("bundle-licenses-type", _set(["assets", "bundles", ROUTE, "licenses"], {}), "licenses"),
    ("bundle-license-type", _set(["assets", "bundles", ROUTE, "licenses", 0], []), "license"),
    (
        "bundle-license-key",
        _delete(["assets", "bundles", ROUTE, "licenses", 0, "member"]),
        "keys",
    ),
    (
        "bundle-license-resource",
        _set(
            ["assets", "bundles", ROUTE, "licenses", 0, "resource_id"],
            "catalog:demo/resource/missing@1",
        ),
        "license",
    ),
    (
        "bundle-license-member",
        _set(["assets", "bundles", ROUTE, "licenses", 0, "member"], "other"),
        "license member",
    ),
    (
        "bundle-license-digest",
        _set(["assets", "bundles", ROUTE, "licenses", 0, "sha256"], "="),
        "sha256",
    ),
    (
        "bundle-license-blank",
        _set(["assets", "bundles", ROUTE, "licenses", 0, "license"], ""),
        "license expression",
    ),
    (
        "bundle-licenses-duplicate",
        lambda d: d["assets"]["bundles"][ROUTE]["licenses"].append(
            copy.deepcopy(d["assets"]["bundles"][ROUTE]["licenses"][0])
        ),
        "licenses",
    ),
    (
        "bundle-notice-type",
        _set(["assets", "bundles", ROUTE, "notice"], []),
        "NOTICE",
    ),
    (
        "bundle-notice-key",
        _delete(["assets", "bundles", ROUTE, "notice", "size"]),
        "keys",
    ),
    (
        "bundle-notice-member",
        _set(["assets", "bundles", ROUTE, "notice", "member"], "OTHER"),
        "NOTICE",
    ),
    (
        "bundle-json-member",
        _set(["assets", "bundles", ROUTE, "bundle_json", "member"], "OTHER"),
        "bundle.json",
    ),
    (
        "bundle-resources-duplicate",
        lambda d: d["assets"]["bundles"][ROUTE]["resources"].append(
            copy.deepcopy(d["assets"]["bundles"][ROUTE]["resources"][0])
        ),
        "resources",
    ),
    (
        "bundle-duplicate-name",
        lambda d: d["assets"].update(
            {
                "bundles": dict(
                    sorted(
                        {
                            ROUTE: _bundle_doc(ROUTE),
                            "formula-route-" + "a" * 63 + "0": _bundle_doc(
                                "formula-route-" + "a" * 63 + "0"
                            ),
                        }.items()
                    )
                )
            }
        ),
        "repeat release asset name",
    ),
]


@pytest.mark.parametrize(
    ("name", "mutator", "message"), SYNTH_INVALID, ids=[c[0] for c in SYNTH_INVALID]
)
def test_release_index_rejects_malformed_metadata(synthetic_release, name, mutator, message):
    _directory, document = _valid_synthetic(synthetic_release)
    mutator(document)
    with pytest.raises(ReleaseMetadataError, match=message):
        release.validate_release_index(document)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("member", "pyxsd_catalog/demo/assets/../prefix.css", "path"),
        ("member", 0, "path"),
        ("resource_id", "catalog:demo/resource/missing@1", "not in catalog_resources"),
        ("size", 128 * 1024 * 1024 + 1, "size limit"),
        ("media_type", None, "media_type"),
        ("license", " \t", "license"),
    ],
)
def test_release_index_rejects_invalid_package_asset_metadata(
    synthetic_release, field, value, message
):
    _, document = synthetic_release
    document["assets"]["wheel"]["package_assets"][0][field] = value
    with pytest.raises(ReleaseMetadataError, match=message):
        release.validate_release_index(document)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("member", "pyxsd_catalog/demo/assets/SOURCES.md", "path"),
        ("member", 0, "path"),
        ("sha256", "7" * 63, "digest"),
        ("size", 1024 * 1024 + 1, "size limit"),
    ],
)
def test_release_index_rejects_invalid_notice_metadata(synthetic_release, field, value, message):
    _, document = synthetic_release
    document["assets"]["wheel"]["family_notices"][0][field] = value
    with pytest.raises(ReleaseMetadataError, match=message):
        release.validate_release_index(document)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("package_assets", "unique paths and resource identities"),
        ("family_notices", "sorted unique paths"),
    ],
)
def test_release_index_rejects_duplicate_package_members(synthetic_release, field, message):
    _, document = synthetic_release
    entries = document["assets"]["wheel"][field]
    entries += entries
    with pytest.raises(ReleaseMetadataError, match=message):
        release.validate_release_index(document)


@pytest.mark.parametrize(
    ("limit", "maximum", "message"),
    [
        ("_MAX_WHEEL_MEMBERS", 1, "too many"),
        ("_MAX_WHEEL_MEMBERS", 4, "wheel exceeds the member"),
        ("_MAX_WHEEL_CONTENT_BYTES", 150, "wheel exceeds the member"),
    ],
)
def test_verify_rejects_wheel_exceeding_limits(
    synthetic_release, monkeypatch, limit, maximum, message
):
    directory, _ = synthetic_release
    monkeypatch.setattr(release, limit, maximum)
    with pytest.raises(ReleaseMetadataError, match=message):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_validate_accepts_archive_and_package_bundle_resources(tmp_path):
    archive_resource = "catalog:demo/resource/archive@1"
    package_resource = "catalog:demo/resource/package@1"
    bundle = _bundle_doc()
    bundle["resources"] = [
        {
            "resource_id": archive_resource,
            "member": "objects/" + "1" * 64,
            "digest": "1" * 64,
            "size": 10,
            "archive_entry": "schema.xsd",
            "entry_sha256": "2" * 64,
            "license": None,
            "source_url": "https://example.invalid/archive.zip",
        },
        {
            "resource_id": package_resource,
            "member": "objects/" + "3" * 64,
            "digest": "3" * 64,
            "size": 8,
            "archive_entry": None,
            "entry_sha256": None,
            "license": "Apache-2.0",
            "source_url": None,
        },
    ]
    bundle["licenses"] = []
    document = {
        "schema_version": release.RELEASE_SCHEMA_VERSION,
        "catalog": {"name": release.DISTRIBUTION, "version": VERSION, "tag": TAG},
        "origin": release.DEFAULT_ORIGIN,
        "compatibility": {
            "core": release.SUPPORTED_CORE_RANGE,
            "manifest_versions": list(release.MANIFEST_VERSIONS),
            "provider_protocols": list(release.PROVIDER_PROTOCOLS),
        },
        "legal": [
            _file_info(member, f"legal {member}\n".encode())
            for member in sorted(release.LEGAL_MEMBERS)
        ],
        "catalog_records": sorted(
            [FORMULA, TRANSFORM, RESOURCE, archive_resource, package_resource]
        ),
        "catalog_resources": sorted([RESOURCE, archive_resource, package_resource]),
        "assets": {
            "wheel": {
                "kind": "wheel",
                "name": WHEEL_NAME,
                "sha256": "0" * 64,
                "size": 0,
                "package_assets": [],
                "family_notices": [],
            },
            "bundles": {ROUTE: bundle},
        },
    }
    assert release.validate_release_index(document) is None


def test_load_release_document_is_strict_json(synthetic_release):
    _directory, document = synthetic_release
    raw = release.canonical_json(document)
    assert release.load_release_document(raw) == document
    assert release.load_release_document(raw.decode("utf-8")) == document
    for bad, message in (
        (b"\xff{}", "UTF-8"),
        (b"{", "JSON"),
        (b'{"a": NaN}', "constant"),
        (b'{"a": 1, "a": 2}', "repeats"),
        (b"[]", "object"),
        (7, "text or bytes"),
    ):
        with pytest.raises(ReleaseMetadataError, match=message):
            release.load_release_document(bad)
    with pytest.raises(ReleaseMetadataError, match="JSON"):
        release.canonical_json({"bad": {1, 2}})


# ---------------------------------------------------------------------------
# verification corruption and fail-closed checks


def _rewrite_sums(directory: Path, names: list[str] | None = None) -> None:
    chosen = names or sorted(
        path.name
        for path in directory.iterdir()
        if path.is_file() and path.name != release.CHECKSUMS_NAME
    )
    (directory / release.CHECKSUMS_NAME).write_text(
        "".join(f"{_hash_bytes((directory / name).read_bytes())}  {name}\n" for name in chosen),
        encoding="utf-8",
    )


def test_verify_accepts_synthetic_release(synthetic_release):
    directory, document = synthetic_release
    result = release.verify_release_assets(directory, core_version="1.6.0")
    assert result == {
        "version": VERSION,
        "tag": TAG,
        "core_range": release.SUPPORTED_CORE_RANGE,
        "assets": 2,
        "bundles": [ROUTE],
    }
    assert release.verify_release_assets(directory, core_version="1.9.8")["tag"] == TAG
    for incompatible in ("1.5.0", "2.0.0"):
        with pytest.raises(ReleaseMetadataError, match=incompatible):
            release.verify_release_assets(directory, core_version=incompatible)
    core_index = json.loads((directory / release.CORE_RELEASE_INDEX_NAME).read_bytes())
    assert core_index["version"] == 1
    assert set(core_index["assets"]) == {FORMULA}
    assert core_index["assets"][FORMULA] == {
        "name": document["assets"]["bundles"][ROUTE]["name"],
        "sha256": document["assets"]["bundles"][ROUTE]["sha256"],
        "size": document["assets"]["bundles"][ROUTE]["size"],
    }


def test_verify_rejects_corrupted_asset_directory(synthetic_release):
    directory, _document = synthetic_release
    payload = directory / BUNDLE_NAME
    payload.write_bytes(b"tampered")
    with pytest.raises(ReleaseMetadataError, match="SHA-256"):
        release.verify_release_assets(directory, core_version="1.6.0")


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("not-tar", "cannot read bundle.json"),
        ("wrong-member", "must start with a bounded bundle.json"),
        ("not-file", "must start with a bounded bundle.json"),
        ("wrong-size", "must start with a bounded bundle.json"),
        ("oversize", "must start with a bounded bundle.json"),
        ("short-index", "bundle.json size or SHA-256 mismatch"),
        ("wrong-digest", "bundle.json size or SHA-256 mismatch"),
        ("extra-provider", "bundle.json records do not match"),
    ],
)
def test_verify_checks_bundle_index_against_the_release_projection(
    synthetic_release, problem, message
):
    directory, document = _valid_synthetic(synthetic_release)
    entry = document["assets"]["bundles"][ROUTE]
    raw = release.canonical_json({"records": entry["records"]})
    if problem == "not-tar":
        data = b"invalid Zstandard frame"
    elif problem == "wrong-member":
        data = _bundle_bytes(raw, member="NOTICE")
    elif problem == "not-file":
        data = _bundle_bytes(raw, kind=tarfile.SYMTYPE)
    elif problem == "wrong-size":
        data = _bundle_bytes(raw + b"\n")
    elif problem == "oversize":
        raw = b" " * (1024 * 1024 + 1)
        data = _bundle_bytes(raw)
        entry["bundle_json"] = _file_info("bundle.json", raw)
    elif problem == "short-index":
        data = _truncated_bundle_index(raw)
        entry["bundle_json"]["size"] += 1
    else:
        data = _bundle_bytes(raw)
        if problem == "wrong-digest":
            entry["bundle_json"]["sha256"] = "0" * 64
        else:
            entry["core_providers"] = [CORE_XSLT]
    entry.update(sha256=_hash_bytes(data), size=len(data))
    (directory / entry["name"]).write_bytes(data)
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    (directory / release.CORE_RELEASE_INDEX_NAME).write_bytes(
        release.canonical_json(release.core_release_index(document))
    )
    _rewrite_sums(directory)
    with pytest.raises(ReleaseMetadataError, match=message):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_reports_missing_bundle_codec(synthetic_release, monkeypatch):
    directory, _ = synthetic_release
    with monkeypatch.context() as patch:
        patch.setattr(release.importlib, "import_module", Mock(side_effect=ImportError))
        with pytest.raises(ReleaseMetadataError, match=r"requires the pyxsd\[bundles\] codec"):
            release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_missing_and_extra_files(synthetic_release):
    directory, _document = synthetic_release
    (directory / BUNDLE_NAME).unlink()
    with pytest.raises(ReleaseMetadataError, match="missing"):
        release.verify_release_assets(directory, core_version="1.6.0")


@pytest.mark.parametrize(
    "extra",
    [
        "extra.txt",
        "pyxsd_catalog-0.1.0.tar.gz",
        "svg-png.lock.json",
        "pyxsd_catalog-svg-png-1.tar.zst",
    ],
    ids=["other-file", "sdist", "lock", "formula-only-bundle"],
)
def test_verify_rejects_unlisted_extra_file(synthetic_release, extra):
    directory, _document = synthetic_release
    (directory / extra).write_bytes(b"not part of the release asset directory\n")
    with pytest.raises(
        ReleaseMetadataError, match="unexpected files not listed in SHA256SUMS"
    ) as caught:
        release.verify_release_assets(directory, core_version="1.6.0")
    assert extra in str(caught.value)


def test_verify_rejects_malformed_checksum_manifest(synthetic_release):
    directory, _document = synthetic_release
    (directory / release.CHECKSUMS_NAME).write_text("bad\n", encoding="utf-8")
    with pytest.raises(ReleaseMetadataError, match="SHA256SUMS"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_wheel_with_embedded_release_non_python_or_legal(
    synthetic_release, tmp_path
):
    def rewrite_wheel(directory, document, change):
        wheel_path = directory / WHEEL_NAME
        with zipfile.ZipFile(wheel_path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        change(members)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in sorted(members.items()):
                archive.writestr(name, data)
        raw = buffer.getvalue()
        wheel_path.write_bytes(raw)
        document["assets"]["wheel"]["sha256"] = _hash_bytes(raw)
        document["assets"]["wheel"]["size"] = len(raw)
        (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
        _rewrite_sums(directory)
        return directory

    directory, document = synthetic_release
    rewrite_wheel(
        directory,
        document,
        lambda members: members.update({"pyxsd_catalog/release.json": b"{}\n"}),
    )
    with pytest.raises(ReleaseMetadataError, match="embed"):
        release.verify_release_assets(directory, core_version="1.6.0")

    directory2, document2 = _create_synthetic_release(tmp_path / "release-package")
    rewrite_wheel(
        directory2,
        document2,
        lambda members: members.update({"pyxsd_catalog/payload.bin": b"not python or toml"}),
    )
    with pytest.raises(ReleaseMetadataError, match="undeclared"):
        release.verify_release_assets(directory2, core_version="1.6.0")

    directory3, document3 = _create_synthetic_release(tmp_path / "release-legal")
    rewrite_wheel(
        directory3,
        document3,
        lambda members: members.pop(f"pyxsd_catalog-{VERSION}.dist-info/licenses/NOTICE"),
    )
    with pytest.raises(ReleaseMetadataError, match="legal"):
        release.verify_release_assets(directory3, core_version="1.6.0")


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("asset-bytes", "digest"),
        ("asset-size", "size"),
        ("asset-missing", "missing"),
        ("asset-extra", "undeclared"),
        ("asset-identity", "declarations"),
        ("asset-media", "declarations"),
        ("asset-license", "declarations"),
        ("asset-index-digest", "declarations"),
        ("asset-index-size", "declarations"),
        ("notice-bytes", "family notices"),
        ("notice-missing", "SOURCES.md"),
        ("duplicate-member", "duplicate"),
        ("unsafe-member", "path"),
        ("outside-package", "undeclared"),
        ("asset-symlink", "symlink"),
    ],
)
def test_verify_rejects_wheel_package_asset_or_notice_tampering(
    synthetic_release, mutation, message
):
    directory, document = synthetic_release
    wheel = directory / WHEEL_NAME
    with zipfile.ZipFile(wheel) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    asset = SITE_ASSET
    notice = SITE_NOTICE
    wheel_index = document["assets"]["wheel"]
    if mutation == "asset-bytes":
        members[asset] = members[asset].replace(b"black", b"white")
    elif mutation == "asset-size":
        members[asset] += b" "
    elif mutation == "asset-missing":
        del members[asset]
    elif mutation == "asset-extra":
        members["pyxsd_catalog/demo/assets/unpinned.xsl"] = b"unlisted"
    elif mutation == "asset-identity":
        other = "catalog:demo/resource/other@1"
        document["catalog_records"] = sorted([*document["catalog_records"], other])
        document["catalog_resources"] = sorted([RESOURCE, other])
        wheel_index["package_assets"][0]["resource_id"] = other
    elif mutation in ("asset-media", "asset-license", "asset-index-digest", "asset-index-size"):
        field, value = {
            "asset-media": ("media_type", "image/png"),
            "asset-license": ("license", "Apache-2.0"),
            "asset-index-digest": ("sha256", "f" * 64),
            "asset-index-size": ("size", 0),
        }[mutation]
        wheel_index["package_assets"][0][field] = value
    elif mutation == "notice-bytes":
        members[notice] = b"Wrong family notice."
    elif mutation == "notice-missing":
        del members[notice]
    elif mutation == "unsafe-member":
        members["pyxsd_catalog/demo/../payload.py"] = b""
    elif mutation == "outside-package":
        members["another_package/assets/payload.bin"] = b""
    with zipfile.ZipFile(wheel, "w") as archive:
        for member, data in sorted(members.items()):
            if mutation == "asset-symlink" and member == asset:
                info = zipfile.ZipInfo(member)
                info.create_system = 3
                info.external_attr = 0o120777 << 16
                archive.writestr(info, data)
            else:
                archive.writestr(member, data)
        if mutation == "duplicate-member":
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr(asset, members[asset])
    raw = wheel.read_bytes()
    wheel_index.update(sha256=_hash_bytes(raw), size=len(raw))
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    _rewrite_sums(directory)
    with pytest.raises(ReleaseMetadataError, match=message):
        release.verify_release_assets(directory, core_version="1.6.0")


@pytest.mark.parametrize("kind", ["asset", "family notice", "legal file"])
def test_verify_checks_member_size_against_actual_bytes_and_zip_directory(synthetic_release, kind):
    directory, document = synthetic_release
    wheel = directory / WHEEL_NAME
    wheel_index = document["assets"]["wheel"]
    if kind == "asset":
        member = SITE_ASSET
        index_entry = wheel_index["package_assets"][0]
    elif kind == "family notice":
        member = SITE_NOTICE
        index_entry = wheel_index["family_notices"][0]
    else:
        member = f"pyxsd_catalog-{VERSION}.dist-info/licenses/LICENSE"
        index_entry = next(item for item in document["legal"] if item["member"] == "LICENSE")
    with zipfile.ZipFile(wheel) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    original_size = len(members[member])
    claimed_size = original_size + 1
    if kind == "asset":
        declaration = "pyxsd_catalog/demo/manifests/source.toml"
        members[declaration] = members[declaration].replace(
            f"byte_size = {original_size}".encode(), f"byte_size = {claimed_size}".encode()
        )
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in sorted(members.items()):
            archive.writestr(name, data)
    # A central-directory file header is 46 bytes before the name; the
    # four-byte uncompressed size field is at byte 24 in that header.
    raw = bytearray(wheel.read_bytes())
    central_directory = raw.index(b"PK\x01\x02")
    filename = raw.index(member.encode(), central_directory)
    size_offset = filename - 46 + 24
    assert int.from_bytes(raw[size_offset : size_offset + 4], "little") == original_size
    raw[size_offset : size_offset + 4] = claimed_size.to_bytes(4, "little")
    wheel.write_bytes(raw)
    with zipfile.ZipFile(wheel) as archive:
        assert archive.getinfo(member).file_size == claimed_size
        assert archive.read(member) == members[member]
    index_entry["size"] = claimed_size
    wheel_index.update(sha256=_hash_bytes(raw), size=len(raw))
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    _rewrite_sums(directory)
    with pytest.raises(ReleaseMetadataError, match=f"{kind}.*size|{kind}.*metadata"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_bad_index_and_checksums_sorting(synthetic_release):
    directory, document = synthetic_release
    document["catalog"]["tag"] = "v9.9.9"
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    with pytest.raises(ReleaseMetadataError, match="tag"):
        release.verify_release_assets(directory, core_version="1.6.0")
    directory2, _document2 = _create_synthetic_release(directory.parent / "release2")
    names = sorted(
        path.name
        for path in directory2.iterdir()
        if path.is_file() and path.name != release.CHECKSUMS_NAME
    )
    (directory2 / release.CHECKSUMS_NAME).write_text(
        "".join(
            f"{_hash_bytes((directory2 / name).read_bytes())}  {name}\n" for name in reversed(names)
        ),
        encoding="utf-8",
    )
    with pytest.raises(ReleaseMetadataError, match="sorted"):
        release.verify_release_assets(directory2, core_version="1.6.0")


def test_verify_rejects_missing_directory_index_and_non_files(synthetic_release, tmp_path):
    with pytest.raises(ReleaseMetadataError, match="does not exist"):
        release.verify_release_assets(tmp_path / "missing-release", core_version="1.6.0")
    empty = tmp_path / "empty-directory"
    empty.mkdir()
    with pytest.raises(ReleaseMetadataError, match=rf"missing {release.RELEASE_INDEX_NAME}"):
        release.verify_release_assets(empty, core_version="1.6.0")
    directory, _document = synthetic_release
    (directory / "nested").mkdir()
    with pytest.raises(ReleaseMetadataError, match="regular files"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_unreadable_duplicate_and_incomplete_checksums(synthetic_release, tmp_path):
    directory, _document = synthetic_release
    (directory / release.CHECKSUMS_NAME).write_bytes(b"\xff\xfe")
    with pytest.raises(ReleaseMetadataError, match="cannot be read"):
        release.verify_release_assets(directory, core_version="1.6.0")

    directory2, _document2 = _create_synthetic_release(tmp_path / "release-dup")
    sums = (directory2 / release.CHECKSUMS_NAME).read_text(encoding="utf-8")
    first = sums.splitlines()[0]
    (directory2 / release.CHECKSUMS_NAME).write_text(sums + first + "\n", encoding="utf-8")
    with pytest.raises(ReleaseMetadataError, match="repeats"):
        release.verify_release_assets(directory2, core_version="1.6.0")

    directory3, _document3 = _create_synthetic_release(tmp_path / "release-short")
    lines = (directory3 / release.CHECKSUMS_NAME).read_text(encoding="utf-8").splitlines()
    (directory3 / release.CHECKSUMS_NAME).write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(ReleaseMetadataError, match="cover exactly"):
        release.verify_release_assets(directory3, core_version="1.6.0")


def test_verify_rejects_size_core_index_and_legal_mismatches(synthetic_release, tmp_path):
    directory, document = synthetic_release
    document["assets"]["wheel"]["size"] += 1
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    _rewrite_sums(directory)
    with pytest.raises(ReleaseMetadataError, match="size mismatch"):
        release.verify_release_assets(directory, core_version="1.6.0")

    directory2, _document2 = _create_synthetic_release(tmp_path / "release-core")
    (directory2 / release.CORE_RELEASE_INDEX_NAME).write_bytes(b"{}\n")
    _rewrite_sums(directory2)
    with pytest.raises(ReleaseMetadataError, match="strict version-1 projection"):
        release.verify_release_assets(directory2, core_version="1.6.0")

    directory3, document3 = _create_synthetic_release(tmp_path / "release-legal-bytes")
    wheel_path = directory3 / WHEEL_NAME
    with zipfile.ZipFile(wheel_path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    notice = f"pyxsd_catalog-{VERSION}.dist-info/licenses/NOTICE"
    members[notice] = b"tampered notice\n"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(members.items()):
            archive.writestr(name, data)
    raw = buffer.getvalue()
    wheel_path.write_bytes(raw)
    document3["assets"]["wheel"]["sha256"] = _hash_bytes(raw)
    document3["assets"]["wheel"]["size"] = len(raw)
    (directory3 / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document3))
    _rewrite_sums(directory3)
    with pytest.raises(ReleaseMetadataError, match="legal file NOTICE"):
        release.verify_release_assets(directory3, core_version="1.6.0")


# ---------------------------------------------------------------------------
# release asset builder


def _synthetic_builder_catalog(tmp_path):
    content = b"verified synthetic resource bytes\n"
    resource_digest = _hash_bytes(content)
    tmp_path.mkdir(parents=True, exist_ok=True)
    manifest = tmp_path / "manifest.toml"
    manifest.write_text(
        f'''
catalog_version = 1
manifest_id = "release/demo"
namespace = "demo"
manifest_revision = "1"

[resources.data]
revision = "1"
url = "https://example.invalid/data.txt"
sha256 = "{resource_digest}"
byte_size = {len(content)}
media_type = "text/plain"
license = "Apache-2.0"

[formats.source]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[formats.target]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[providers.demo]
revision = "1"
kind = "python"
distribution = "demo"
entry_point = "demo"
capabilities = ["convert"]

[transforms.demo]
revision = "1"
input = "format/source@1"
output = "format/target@1"
provider = "provider/demo@1"
capability = "convert"
resources = {{ data = "resource/data@1" }}

[formulas.demo]
revision = "1"
input = "format/source@1"
output = "format/target@1"
''',
        encoding="utf-8",
    )
    catalog = Catalog.load([FileCatalogSource(manifest)])
    cache_root = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(cache_root), load_builder().STORE_LIMITS)
    record = catalog.get("catalog:demo/resource/data@1")
    store.put(record, ResourceData(record.url, content), provenance=record.provenance)
    return catalog, cache_root, content


def _fake_release_wheel(root, version, out_dir):
    wheel = out_dir / release.wheel_asset_name(version)
    source = root / "src" / "pyxsd_catalog"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                archive.write(path, path.relative_to(root / "src").as_posix())
        for member in release.LEGAL_MEMBERS:
            archive.write(root / member, f"pyxsd_catalog-{version}.dist-info/licenses/{member}")
    return wheel


def _install_synthetic_builder(builder, monkeypatch, directory: Path) -> tuple[Catalog, Path]:
    """Point the real builder at the synthetic catalog; return it and its cache root."""
    catalog, cache_root, _content = _synthetic_builder_catalog(directory)
    monkeypatch.setattr(builder.Catalog, "discover", lambda: catalog)
    monkeypatch.setattr(builder, "_verify_installed_snapshot", lambda root, version: None)
    monkeypatch.setattr(builder, "_build_wheel", _fake_release_wheel)
    monkeypatch.setattr(
        builder,
        "_snapshot",
        lambda discovered: _synthetic_snapshot(discovered),
    )
    return catalog, cache_root


def test_build_and_verify_synthetic_catalog_offline(builder, tmp_path, monkeypatch, capsys):
    catalog, cache_root = _install_synthetic_builder(builder, monkeypatch, tmp_path / "synthetic")
    out = tmp_path / "release-out"
    document = builder.build_release_assets(out, cache_root=cache_root)
    assert document["schema_version"] == 3
    assert set(document["assets"]["bundles"]) == {
        bundle["route"] for bundle in document["assets"]["bundles"].values()
    }
    (entry,) = document["assets"]["bundles"].values()
    assert entry["formula"] == "catalog:demo/formula/demo@1"
    assert entry["transforms"] == ["catalog:demo/transform/demo@1"]
    assert entry["resources"][0]["resource_id"] == "catalog:demo/resource/data@1"
    assert {path.name for path in out.iterdir()} == {
        WHEEL_NAME,
        release.RELEASE_INDEX_NAME,
        release.CORE_RELEASE_INDEX_NAME,
        release.CHECKSUMS_NAME,
        entry["name"],
    }
    core = json.loads((out / release.CORE_RELEASE_INDEX_NAME).read_bytes())
    assert core == release.core_release_index(document)
    fresh = VerifiedResourceStore(ResourceCache(tmp_path / "import-cache"), builder.STORE_LIMITS)
    report = import_bundle(out / entry["name"], catalog=catalog, store=fresh)
    assert report.formula == "catalog:demo/formula/demo@1"
    assert report.imported == ("catalog:demo/resource/data@1",)
    assert builder.main(["verify", "--directory", str(out), "--core-version", "1.6.0"]) == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["tag"] == TAG and captured["assets"] == 2
    before = {path.name: path.read_bytes() for path in out.iterdir()}
    repeat = tmp_path / "release-repeat"
    assert builder.build_release_assets(repeat, cache_root=cache_root) == document
    assert {path.name: path.read_bytes() for path in repeat.iterdir()} == before
    assert (
        builder.main(
            ["build", "--out-dir", str(tmp_path / "cli-out"), "--cache-root", str(cache_root)]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["version"] == VERSION
    assert summary["bundles"] == [entry["route"]]


def test_cli_network_opt_in_requests_selected_resources(builder, monkeypatch, tmp_path, capsys):
    _catalog, cache_root = _install_synthetic_builder(
        builder, monkeypatch, tmp_path / "synthetic-net"
    )
    calls = []

    def fake_fetch(discovered, store, ids):
        calls.append(sorted(set(ids)))

    monkeypatch.setattr(builder, "_fetch_resources", fake_fetch)
    assert (
        builder.main(
            [
                "build",
                "--out-dir",
                str(tmp_path / "net-out"),
                "--cache-root",
                str(cache_root),
                "--allow-network",
            ]
        )
        == 0
    )
    assert calls == [["catalog:demo/resource/data@1"]]
    capsys.readouterr()


def test_cli_preserves_nonempty_output(builder, tmp_path, capsys):
    out = tmp_path / "release"
    out.mkdir()
    (out / "keep").write_bytes(b"previous release")
    with pytest.raises(SystemExit) as error:
        builder.main(["build", "--out-dir", str(out), "--cache-root", str(tmp_path / "cache")])
    assert error.value.code == 1
    assert "must be absent or empty" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        (
            "missing",
            "install the built pyxsd-catalog wheel in this environment before building assets",
        ),
        (
            "editable",
            "release assets require an installed catalog wheel, not an editable checkout",
        ),
        ("version", "installed catalog version '9.9.9' does not match source '0.1.0'"),
        (
            "inventory",
            "installed catalog snapshot does not match source "
            "(missing=['pyxsd_catalog/__init__.py'], extra=['pyxsd_catalog/obsolete.py'])",
        ),
        ("bytes", "installed catalog file pyxsd_catalog/__init__.py does not match source"),
    ],
)
def test_installed_snapshot_guards(builder, tmp_path, monkeypatch, problem, message):
    source = ROOT / "src"
    package_init = "pyxsd_catalog/__init__.py"
    files = [
        path.relative_to(source).as_posix()
        for path in (source / "pyxsd_catalog").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    ]
    different_file = tmp_path / "different.py"
    different_file.write_bytes(b"# not the installed source\n")
    if problem == "inventory":
        files.remove(package_init)
        files.append("pyxsd_catalog/obsolete.py")
    distribution = SimpleNamespace(
        version="9.9.9" if problem == "version" else VERSION,
        files=files,
        read_text=Mock(
            return_value=(
                '{"dir_info":{"editable":true}}'
                if problem == "editable"
                else '{"archive_info":{}}'
                if problem == "bytes"
                else None
            ),
        ),
        locate_file=lambda name: (
            different_file if problem == "bytes" and name == package_init else source / name
        ),
    )
    get_distribution = Mock(
        return_value=distribution,
        side_effect=importlib.metadata.PackageNotFoundError if problem == "missing" else None,
    )
    monkeypatch.setattr(builder.importlib.metadata, "distribution", get_distribution)
    with pytest.raises(RuntimeError, match=re.escape(message)):
        builder._verify_installed_snapshot(ROOT, VERSION)


def test_release_snapshot_excludes_the_installed_core_provider(builder):
    catalog = builder.Catalog.discover()
    records, resources = builder._snapshot(catalog)
    assert "catalog:pyxsd/provider/xslt@1" not in records
    assert set(records) == {
        str(record.id)
        for record in catalog.records.values()
        if record.provenance.distribution == "pyxsd-catalog"
    }
    assert resources


def test_release_snapshot_rejects_the_core_provider_without_installed_provenance(builder):
    catalog = Catalog.load([core_catalog_source()])
    with pytest.raises(RuntimeError, match="installed pyxsd-catalog entry point"):
        builder._snapshot(catalog)


@pytest.mark.parametrize(
    ("lock", "expected"),
    [
        ('[[package]]\nname = "pyxsd"\nversion = "1.6.0"\n', False),
        ('[[package]]\nname = "other"\nversion = "1.6.0"\n', False),
        (
            '[[package]]\nname = "pyxsd"\nversion = "1.6.0"\n'
            'wheels = [{ url = "https://example.invalid/pyxsd-1.6.0-py3-none-any.whl" }]\n',
            True,
        ),
        (
            '[[package]]\nname = "pyxsd"\nversion = "1.6.0"\n'
            'sdist = { url = "https://example.invalid/pyxsd-1.6.0.tar.gz" }\n',
            True,
        ),
    ],
)
def test_check_release_lock_requires_core_artifacts(builder, tmp_path, capsys, lock, expected):
    path = tmp_path / "uv.lock"
    path.write_text(lock, encoding="utf-8")
    command = ["check-lock", "--lock", str(path)]
    if expected:
        assert builder.main(command) == 0
    else:
        with pytest.raises(SystemExit) as error:
            builder.main(command)
        assert error.value.code == 1
        stderr = capsys.readouterr().err
        assert "no core release artifact" in stderr
        assert "uv lock --refresh-package pyxsd --upgrade-package pyxsd" in stderr


def test_project_version_and_snapshot_validation(builder, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "other"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="project name"):
        builder._project_version(project)
    (project / "pyproject.toml").write_text(
        '[project]\nname = "pyxsd-catalog"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    assert builder._project_version(project) == VERSION

    good = SimpleNamespace(
        provenance=SimpleNamespace(distribution="pyxsd-catalog", entry_point="pyxsd-catalog"),
        id=CatalogId.parse("catalog:demo/resource/a@1"),
    )
    formula = SimpleNamespace(
        provenance=SimpleNamespace(distribution="pyxsd-catalog", entry_point="pyxsd-catalog"),
        id=CatalogId.parse("catalog:demo/formula/f@1"),
    )
    records = {str(good.id): good, str(formula.id): formula}
    assert builder._snapshot(SimpleNamespace(records=records)) == (
        ["catalog:demo/formula/f@1", "catalog:demo/resource/a@1"],
        ["catalog:demo/resource/a@1"],
    )
    for provenance in (
        None,
        SimpleNamespace(distribution="private", entry_point="pyxsd-catalog"),
        SimpleNamespace(distribution="pyxsd-catalog", entry_point="other"),
    ):
        bad = SimpleNamespace(provenance=provenance, id=good.id)
        with pytest.raises(RuntimeError, match="installed pyxsd-catalog entry point"):
            builder._snapshot(SimpleNamespace(records={str(good.id): bad}))


def test_wheel_snapshot_rejects_mismatches_and_forbidden_metadata(builder, tmp_path):
    root = tmp_path / "root"
    (root / "src" / "pyxsd_catalog").mkdir(parents=True)
    (root / "src" / "pyxsd_catalog" / "__init__.py").write_text("", encoding="utf-8")
    (root / "LICENSE").write_text("license\n", encoding="utf-8")
    (root / "NOTICE").write_text("notice\n", encoding="utf-8")

    def wheel_with(members):
        path = tmp_path / "wheel.whl"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        return path

    legal = {
        f"pyxsd_catalog-{VERSION}.dist-info/licenses/{member}": (root / member).read_bytes()
        for member in release.LEGAL_MEMBERS
    }
    good = wheel_with({"pyxsd_catalog/__init__.py": b"", **legal})
    assert builder._verify_wheel_snapshot(good, root, VERSION) == {
        "package_assets": [],
        "family_notices": [],
    }
    for members, message in (
        ({"pyxsd_catalog/release.json": b"{}\n", **legal}, "embed"),
        ({"pyxsd_catalog/__init__.py": b"", **legal, "pyxsd_catalog/extra.py": b""}, "match"),
        ({"pyxsd_catalog/__init__.py": b"x", **legal}, "does not match source"),
        (
            {
                "pyxsd_catalog/__init__.py": b"",
                **{k: v for k, v in legal.items() if "NOTICE" not in k},
            },
            "missing legal file NOTICE",
        ),
        (
            {
                "pyxsd_catalog/__init__.py": b"",
                **{**legal, f"pyxsd_catalog-{VERSION}.dist-info/licenses/NOTICE": b"x"},
            },
            "match",
        ),
    ):
        with pytest.raises((RuntimeError, KeyError), match=message):
            builder._verify_wheel_snapshot(wheel_with(members), root, VERSION)
    (root / "NOTICE").write_text("changed\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="legal file NOTICE"):
        builder._verify_wheel_snapshot(good, root, VERSION)


def test_read_bundle_members_reports_missing_members(builder, tmp_path):
    codec_name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    codec = importlib.import_module(codec_name)
    path = tmp_path / "empty.tar.zst"
    with path.open("wb") as raw:
        writer = codec.open(raw, "wb", level=3)
        with tarfile.open(fileobj=writer, mode="w"):
            pass
        writer.close()
    with pytest.raises(RuntimeError, match="missing members"):
        builder._read_bundle_members(path, {"bundle.json"})


# ---------------------------------------------------------------------------
# release selection uses complete core eligibility
# ---------------------------------------------------------------------------

NS = "catalog:pyxsd-catalog"
OUTPUT_FORMULA = "catalog:demo/formula/output@1"
DEMO_RESOURCE = "catalog:demo/resource/data@1"
DEMO_PROVIDER = "catalog:demo/provider/demo@1"
DEMO_CONTENT = b"verified synthetic resource bytes\n"
# Core orders candidates by canonical route ID. For these names the candidate
# that drops the required preservation sorts first and the eligible original
# sorts after it, so a selection that stops at the first structural candidate
# never reaches a selectable route.
LEXICAL_DROP = "catalog:demo/transform/lexical-drop@1"
ELIGIBLE_TRANSFORM = "catalog:demo/transform/eligible@1"
BLOCKED_TRANSFORM = "catalog:demo/transform/blocked@1"
ALTERNATIVE_TRANSFORMS = tuple(
    f"catalog:demo/transform/alt-{index:02d}@1" for index in range(1, 32)
)
# The original plus 32 alternatives: 33 one-step routes satisfy the formula.
# One of them is eligible but declares a CLI mode that needs an executable no
# environment here installs; it is the locally blocked eligible candidate.
PRESERVING_TRANSFORMS = (ELIGIBLE_TRANSFORM, *ALTERNATIVE_TRANSFORMS, BLOCKED_TRANSFORM)
OFFICIAL_SELECTIONS = [
    (f"{NS}/formula/commonmark@1", (f"{NS}/transform/markdown-commonmark@1",)),
    (
        f"{NS}/formula/pandoc-xml-ast@1",
        (
            f"{NS}/transform/markdown-pandoc-json-ast@1",
            f"{NS}/transform/pandoc-json-ast-xhtml@1",
            f"{NS}/transform/xhtml-pandoc-xml-ast@1",
        ),
    ),
    (
        f"{NS}/formula/pandoc-xml-ast@1",
        (
            f"{NS}/transform/markdown-pandoc-json-ast@1",
            f"{NS}/transform/pandoc-json-ast-pandoc-xml-ast@1",
        ),
    ),
    (f"{NS}/formula/pandoc-xml-ast@1", (f"{NS}/transform/markdown-pandoc-xml-ast@1",)),
    (
        f"{NS}/formula/svg-pdf@1",
        (f"{NS}/transform/svg-xhtml-package@1", f"{NS}/transform/xhtml-pdf@1"),
    ),
    (f"{NS}/formula/svg-png@1", (f"{NS}/transform/svg-png-resvg@1",)),
    (
        f"{NS}/formula/xhtml-docx@1",
        (f"{NS}/transform/xhtml-pandoc-xml-ast@1", f"{NS}/transform/pandoc-xml-ast-docx@1"),
    ),
    (
        f"{NS}/formula/xrechnung-invoice-pdf@1",
        (
            f"{NS}/transform/ubl-invoice-xhtml@1",
            f"{NS}/transform/xhtml-resources@1",
            f"{NS}/transform/xhtml-pdf@1",
        ),
    ),
    (
        f"{NS}/formula/xrechnung-invoice-pdf@1",
        (f"{NS}/transform/xrechnung-reportlab-pdf@1",),
    ),
]


def _eligibility_manifest(path: Path, *, malformed: str | None = None) -> Path:
    """Write one formula with 34 candidates over one verified resource.

    Every edge is an atomic ``source -> target`` transform, so each candidate
    is a distinct one-step route. ``lexical-drop`` omits the preservation the
    formula requires; 33 others declare it. ``malformed`` names a transform
    that receives an unknown fidelity, which core reports as a planning error
    rather than ineligibility.
    """

    def edge(name: str, *, preserves: bool, modes: str = "") -> str:
        lines = [
            f"[transforms.{name}]",
            'revision = "1"',
            'input = "format/source@1"',
            'output = "format/target@1"',
            'provider = "provider/demo@1"',
            'capability = "convert"',
            'resources = { data = "resource/data@1" }',
        ]
        if name == malformed:
            lines.append('fidelity = "bogus"')
        if preserves:
            lines.append('preserves = ["lexical-values"]')
        if modes:
            lines.append(modes)
        return "\n".join(lines) + "\n\n"

    header = f"""\
catalog_version = 1
manifest_id = "release/demo"
namespace = "demo"
manifest_revision = "1"

[resources.data]
revision = "1"
url = "https://example.invalid/data.txt"
sha256 = "{_hash_bytes(DEMO_CONTENT)}"
byte_size = {len(DEMO_CONTENT)}
media_type = "text/plain"
license = "Apache-2.0"

[formats.source]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[formats.target]
revision = "1"
representation = "xdm-document"
media_type = "application/xml"

[providers.demo]
revision = "1"
kind = "python"
distribution = "demo"
entry_point = "demo"
capabilities = ["convert"]

[requirements.absent-engine]
revision = "1"
description = "Executable that no test environment installs."
layer = "non-python"
kind = "executable"
requires = {{ executable = "absent-demo-engine" }}
setup = {{ summary = "Install the synthetic engine; the blocked route stays eligible without it.", package = "absent-demo-engine", channels = {{ manual = "https://example.invalid/engine" }} }}

"""
    footer = """\
[formulas.output]
revision = "1"
input = "format/source@1"
output = "format/target@1"
preserves = ["lexical-values"]
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        header
        + edge("lexical-drop", preserves=False)
        + edge("eligible", preserves=True)
        + "".join(edge(f"alt-{index:02d}", preserves=True) for index in range(1, 32))
        + edge(
            "blocked",
            preserves=True,
            modes=(
                'modes = [{ transport = "cli", requirements = ["requirement/absent-engine@1"] }]'
            ),
        )
        + footer,
        encoding="utf-8",
    )
    return path


class DemoProvider:
    """An in-process synthetic provider that tells local readiness apart."""

    def probe(self, context):
        return ProviderProbe(
            context.provider_id, True, frozenset({"convert"}), None, None, {}, None
        )

    def supports_transport(self, transport, policy, context=None):
        return transport == "in-process"

    def transform(self, record, *, resources, context):
        pytest.fail("release selection must never execute a transform")


def _eligibility_catalog(tmp_path: Path, *, malformed: str | None = None):
    """Return the synthetic catalog, a store holding its resource, and the cache root."""
    manifest = _eligibility_manifest(tmp_path / "manifest.toml", malformed=malformed)
    catalog = Catalog.load([FileCatalogSource(manifest)])
    cache_root = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(cache_root), load_builder().STORE_LIMITS)
    record = catalog.get(DEMO_RESOURCE)
    store.put(record, ResourceData(record.url, DEMO_CONTENT), provenance=record.provenance)
    return catalog, store, cache_root


def _local_readiness(catalog, store):
    """A provider registry and offline policy that make local readiness observable."""
    registry = ProviderRegistry(catalog=catalog)
    registry.register(catalog.get(DEMO_PROVIDER), DemoProvider)
    policy = CatalogResourcePolicy(
        catalog, RemoteResourcePolicy(), store=store, fetch_mode=FetchMode.OFFLINE
    )
    return registry, policy


def _plan(catalog, registry, policy, preferences):
    """Plan the synthetic formula the way an interactive caller does."""
    resolved = resolve_formula(catalog, OUTPUT_FORMULA)
    source = FormatRef(
        "application/xml",
        catalog_id="catalog:demo/format/source@1",
        representation="xdm-document",
    )
    target = FormatRef(
        "application/xml",
        catalog_id="catalog:demo/format/target@1",
        representation="xdm-document",
    )
    document = PipelineDocument((), source, provenance=DocumentProvenance(SourceRef("release")))
    planner = RoutePlanner(catalog, providers=registry, resource_policy=policy)
    return planner.routes(
        document,
        target,
        source=source,
        formula=resolved,
        preferences=preferences,
        extension_policy="off",
        declared_only=True,
    )


def _transform(route):
    return str(route.steps[0].transform_id)


def _observe_core(monkeypatch):
    """Record every route core returns and every lock the builder requests."""
    observed: list[tuple[str, object]] = []
    locks: list[tuple[str, ...]] = []
    describe = FormulaPreflight.describe
    create = CatalogLock.create

    def describing(self, formula, **options):
        report = describe(self, formula, **options)
        observed.extend((report.formula, route) for route in report.routes)
        return report

    def locking(cls, subject, profile, **options):
        locks.append(tuple(str(item) for item in options.get("transforms", ())))
        return create(subject, profile, **options)

    monkeypatch.setattr(FormulaPreflight, "describe", describing)
    monkeypatch.setattr(CatalogLock, "create", classmethod(locking))
    return observed, locks


def test_core_returns_34_candidates_while_the_interactive_cap_hides_two(builder, tmp_path):
    catalog, store, _cache_root = _eligibility_catalog(tmp_path)
    registry, policy = _local_readiness(catalog, store)
    capped = _plan(catalog, registry, policy, RoutePreferences())
    assert (len(capped.available), len(capped.blocked)) == (32, 0)
    assert (capped.omitted_available, capped.omitted_blocked) == (1, 1)
    complete = _plan(catalog, registry, policy, RoutePreferences(max_routes=None))
    assert (len(complete.available), len(complete.blocked)) == (33, 1)
    assert (complete.omitted_available, complete.omitted_blocked) == (0, 0)
    candidates = {_transform(route): route for route in complete.available}
    candidates.update({_transform(route): route for route in complete.blocked})
    assert len(candidates) == 34
    dropped = candidates[LEXICAL_DROP]
    assert (dropped.eligibility, dropped.status) == ("ineligible", "blocked")
    assert [item.summary for item in dropped.structural_remediation] == [
        f"transform {LEXICAL_DROP} does not preserve lexical-values"
    ]
    for transform in PRESERVING_TRANSFORMS:
        assert candidates[transform].eligibility == "eligible"
        assert candidates[transform].structural_remediation == ()
    # Local readiness is a separate verdict. With the provider present, only
    # the route whose executable is absent is blocked, and it stays eligible.
    checked = FormulaPreflight(catalog, store, providers=registry, policy=policy).check(
        OUTPUT_FORMULA, extension_policy="off"
    )
    states = {_transform(route): route.state for route in checked.routes}
    assert len(states) == 34
    assert states[LEXICAL_DROP] == "ineligible"
    assert states[BLOCKED_TRANSFORM] == "blocked"
    assert all(
        states[transform] == "available"
        for transform in PRESERVING_TRANSFORMS
        if transform != BLOCKED_TRANSFORM
    )


def test_release_selection_filters_core_ineligible_candidates_after_complete_enumeration(
    builder, tmp_path, monkeypatch
):
    catalog, store, _cache_root = _eligibility_catalog(tmp_path)
    registry, policy = _local_readiness(catalog, store)
    observed, locks = _observe_core(monkeypatch)
    selections = builder._selected_bundles(catalog, store)
    routes = [route for formula, route in observed if formula == OUTPUT_FORMULA]
    assert len(observed) == len(routes) == 34
    assert _transform(routes[0]) == LEXICAL_DROP
    assert routes[0].state == "ineligible"
    assert [item.command for item in routes[0].instructions] == [
        f"transform {LEXICAL_DROP} does not preserve lexical-values"
    ]
    assert [route.id for route in routes] == sorted(route.id for route in routes)
    structurally_ineligible = [route for route in routes if route.state == "ineligible"]
    eligible = [route for route in routes if route.state != "ineligible"]
    assert [_transform(route) for route in structurally_ineligible] == [LEXICAL_DROP]
    assert {_transform(route) for route in eligible} == set(PRESERVING_TRANSFORMS)
    # Declared-only discovery: nothing was probed, so local readiness never
    # entered the selection and every eligible route is merely declared.
    assert all(route.state == "declared" for route in eligible)
    assert [(str(item.formula.id), item.route, item.transforms) for item in selections] == [
        (OUTPUT_FORMULA, route.id, (_transform(route),)) for route in eligible
    ]
    selected = next(item for item in selections if item.transforms == (ELIGIBLE_TRANSFORM,))
    assert str(selected.formula.id) == OUTPUT_FORMULA
    assert selected.transforms == (ELIGIBLE_TRANSFORM,)
    assert selected.resources == (DEMO_RESOURCE,)
    # The ineligible candidate never reached a lock; each eligible one did.
    assert len(locks) == 33
    assert all(LEXICAL_DROP not in lock for lock in locks)
    assert {lock[0] for lock in locks} == set(PRESERVING_TRANSFORMS)
    # The locally blocked eligible candidate is observed and selected.
    checked = FormulaPreflight(catalog, store, providers=registry, policy=policy).check(
        OUTPUT_FORMULA, extension_policy="off"
    )
    locally_blocked = next(
        route for route in checked.routes if _transform(route) == BLOCKED_TRANSFORM
    )
    assert locally_blocked.state == "blocked"
    assert any(
        "Install the synthetic engine" in item.command for item in locally_blocked.instructions
    )
    assert locally_blocked.id not in {route.id for route in structurally_ineligible}
    assert any(route.id == locally_blocked.id for route in eligible)


def _install_eligibility_builder(builder, monkeypatch, catalog):
    monkeypatch.setattr(builder.Catalog, "discover", lambda: catalog)
    monkeypatch.setattr(builder, "_verify_installed_snapshot", lambda root, version: None)
    monkeypatch.setattr(builder, "_build_wheel", _fake_release_wheel)
    monkeypatch.setattr(
        builder,
        "_snapshot",
        _synthetic_snapshot,
    )


def _synthetic_snapshot(discovered):
    # The synthetic routes still build a wheel from the actual checkout.
    installed = importlib.metadata.distribution("pyxsd-catalog")
    embedded = []
    for member in installed.files:
        if member.suffix != ".toml" or "manifests" not in member.parts:
            continue
        data = tomllib.loads(installed.locate_file(member).read_text(encoding="utf-8"))
        embedded.extend(
            f"catalog:{data['namespace']}/resource/{name}@{resource['revision']}"
            for name, resource in data.get("resources", {}).items()
            if "path" in resource
        )
    records = sorted([*map(str, discovered.records), *embedded])
    resources = [identity for identity in records if "/resource/" in identity]
    return records, resources


def _forbid_provider_access(monkeypatch):
    def forbidden(self, record, *args, **kwargs):
        pytest.fail(f"release build loaded or probed provider {record.id}")

    monkeypatch.setattr(ProviderRegistry, "_execution_snapshot", forbidden)
    monkeypatch.setattr(ProviderRegistry, "_load_adapter", forbidden)


def test_build_packages_every_eligible_route_including_a_locally_blocked_one(
    builder, tmp_path, monkeypatch, capsys
):
    catalog, _store, cache_root = _eligibility_catalog(tmp_path / "synthetic")
    _install_eligibility_builder(builder, monkeypatch, catalog)
    _forbid_provider_access(monkeypatch)
    observed, locks = _observe_core(monkeypatch)
    out = tmp_path / "release-out"
    document = builder.build_release_assets(out, cache_root=cache_root)
    bundles = document["assets"]["bundles"]
    assert len(observed) == 34 and len(locks) == 33
    assert len(bundles) == 33
    assert list(bundles) == sorted(bundles)
    assert {tuple(entry["transforms"]) for entry in bundles.values()} == {
        (transform,) for transform in PRESERVING_TRANSFORMS
    }
    assert all(entry["formula"] == OUTPUT_FORMULA for entry in bundles.values())
    assert all(entry["core_providers"] == [] for entry in bundles.values())
    ineligible_id = next(route.id for _formula, route in observed if route.state == "ineligible")
    assert ineligible_id not in bundles
    # The strict projection defaults to the first eligible route in sorted
    # order, not to the ineligible candidate core listed first.
    assert ineligible_id < min(bundles)
    core = release.core_release_index(document)
    assert list(core["assets"]) == [OUTPUT_FORMULA]
    assert core["assets"][OUTPUT_FORMULA] == {
        key: bundles[min(bundles)][key] for key in ("name", "sha256", "size")
    }
    blocked_route = next(
        route for route, entry in bundles.items() if entry["transforms"] == [BLOCKED_TRANSFORM]
    )
    blocked_entry = bundles[blocked_route]
    assert [item["resource_id"] for item in blocked_entry["resources"]] == [DEMO_RESOURCE]
    # The locally blocked route produced an importable bundle without any
    # provider probe or executable lookup.
    fresh = VerifiedResourceStore(ResourceCache(tmp_path / "import-cache"), builder.STORE_LIMITS)
    report = import_bundle(out / blocked_entry["name"], catalog=catalog, store=fresh)
    assert report.formula == OUTPUT_FORMULA
    assert report.imported == (DEMO_RESOURCE,)
    assert builder.main(["verify", "--directory", str(out), "--core-version", "1.6.0"]) == 0
    assert json.loads(capsys.readouterr().out)["bundles"] == sorted(bundles)
    repeat = tmp_path / "release-repeat"
    assert builder.build_release_assets(repeat, cache_root=cache_root) == document
    assert {path.name: path.read_bytes() for path in repeat.iterdir()} == {
        path.name: path.read_bytes() for path in out.iterdir()
    }


def test_release_selection_over_the_installed_catalog_is_complete_and_deterministic(
    builder, tmp_path, monkeypatch
):
    catalog = Catalog.discover()
    observed, locks = _observe_core(monkeypatch)
    store = VerifiedResourceStore(ResourceCache(tmp_path / "unused"), builder.STORE_LIMITS)

    def project(items):
        return [
            (str(item.formula.id), item.route, item.transforms, item.resources) for item in items
        ]

    first = builder._selected_bundles(catalog, store)
    assert [(item[0], item[2]) for item in project(first)] == OFFICIAL_SELECTIONS
    assert [route.id for _formula, route in observed] == [item.route for item in first]
    assert all(route.state == "declared" for _formula, route in observed)
    assert locks == [transforms for _formula, transforms in OFFICIAL_SELECTIONS]
    second = builder._selected_bundles(catalog, store)
    assert project(second) == project(first)
    assert [route.id for _formula, route in observed[len(first) :]] == [
        item.route for item in second
    ]
    # Catalog-owned records keep their provenance and the core provider stays
    # out of catalog ownership while a selected invoice edge references it.
    records, resources = builder._snapshot(catalog)
    assert isinstance(catalog.get(CORE_XSLT), ProviderRecord) and CORE_XSLT not in records
    assert not [record for record in records if record.startswith("catalog:pyxsd/")]
    assert set(records) == {
        str(record.id)
        for record in catalog.records.values()
        if record.provenance.distribution == release.DISTRIBUTION
    }
    assert all(
        catalog.get(record).provenance.entry_point == release.DISTRIBUTION for record in records
    )
    assert str(catalog.get(f"{NS}/transform/ubl-invoice-xhtml@1").provider.to_id()) == CORE_XSLT
    assert resources == sorted(
        str(record.id) for record in catalog.records.values() if record.id.kind.value == "resource"
    )


@pytest.mark.parametrize(
    "problem",
    ["malformed-record", "search-budget", "lock-integrity", "digest-failure"],
)
def test_release_build_aborts_on_core_errors_instead_of_selecting_another_route(
    builder, tmp_path, monkeypatch, capsys, problem
):
    if problem == "malformed-record":
        catalog, _store, cache_root = _eligibility_catalog(
            tmp_path / "malformed", malformed="alt-05"
        )
    else:
        catalog, _store, cache_root = _eligibility_catalog(tmp_path / "synthetic")
    _install_eligibility_builder(builder, monkeypatch, catalog)
    expected = {
        "malformed-record": (RoutePlanningError, "unknown fidelity 'bogus'"),
        "search-budget": (RoutePlanningError, "max_expansions=1"),
        "lock-integrity": (CatalogConflict, "verified against"),
        "digest-failure": (ResourceVerificationError, DEMO_RESOURCE),
    }[problem]
    if problem == "search-budget":

        def exhausted(self, formula, **options):
            raise RoutePlanningError("route-search-limit", "route search exceeded max_expansions=1")

        monkeypatch.setattr(FormulaPreflight, "describe", exhausted)
    elif problem == "lock-integrity":
        create = CatalogLock.create

        def tampered(cls, subject, profile, **options):
            if tuple(str(item) for item in options.get("transforms", ())) == (BLOCKED_TRANSFORM,):
                raise CatalogConflict(
                    f"the resolved resource {DEMO_RESOURCE} was verified against "
                    f"{'0' * 64}, the catalog records {'1' * 64}"
                )
            return create(subject, profile, **options)

        monkeypatch.setattr(CatalogLock, "create", classmethod(tampered))
    elif problem == "digest-failure":
        # The pinned resource's cached bytes no longer match their digest.
        for path in (cache_root / "objects").rglob("*"):
            if path.is_file():
                data = bytearray(path.read_bytes())
                data[0] ^= 0xFF
                path.write_bytes(bytes(data))
    out = tmp_path / "release-out"
    with pytest.raises(expected[0], match=re.escape(expected[1])):
        builder.build_release_assets(out, cache_root=cache_root)
    assert not any(out.iterdir()), "an aborted build must leave no bundle or index behind"
    with pytest.raises(SystemExit) as error:
        builder.main(
            ["build", "--out-dir", str(tmp_path / "cli-out"), "--cache-root", str(cache_root)]
        )
    assert error.value.code == 1
    assert expected[1] in capsys.readouterr().err
    assert not any((tmp_path / "cli-out").iterdir())


# ---------------------------------------------------------------------------
# the release guide documents the builder's directory contract
# ---------------------------------------------------------------------------

GUIDE = ROOT / "docs" / "releasing.md"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
LISTING_PLACEHOLDERS = {
    "<version>": r"\d+\.\d+\.\d+",
    "<formula>": r"[A-Za-z0-9][A-Za-z0-9._-]*",
    "<revision>": r"[A-Za-z0-9][A-Za-z0-9._-]*",
    "<route>": r"[0-9a-f]{12}",
}


def _guide_section(heading: str) -> str:
    return GUIDE.read_text(encoding="utf-8").split(heading, 1)[1].split("\n## ", 1)[0]


def _documented_directory() -> list[tuple[str, str]]:
    """Each listed release asset directory entry with its file-name pattern."""
    [listing] = re.findall(r"```text\n(.*?)```", _guide_section("## What a release contains"), re.S)
    entries = []
    for line in listing.splitlines():
        if not line.strip():
            continue
        pattern = "".join(
            LISTING_PLACEHOLDERS.get(part, re.escape(part))
            for part in re.split(r"(<[a-z]+>)", line.strip())
        )
        entries.append((line.strip(), pattern))
    return entries


def test_release_guide_lists_exactly_the_builder_directory(builder, tmp_path, monkeypatch):
    _catalog, cache_root = _install_synthetic_builder(builder, monkeypatch, tmp_path / "synthetic")
    out = tmp_path / "release-out"
    document = builder.build_release_assets(out, cache_root=cache_root)
    (bundle,) = document["assets"]["bundles"].values()
    names = {path.name for path in out.iterdir()}
    assert names == {
        WHEEL_NAME,
        release.RELEASE_INDEX_NAME,
        release.CORE_RELEASE_INDEX_NAME,
        release.CHECKSUMS_NAME,
        bundle["name"],
    }
    # Every listed entry matches at least one built file, no two entries share
    # a file, and no built file falls outside the listing.
    covered: set[str] = set()
    for entry, pattern in _documented_directory():
        matched = {name for name in names if re.fullmatch(pattern, name)}
        assert matched, (entry, sorted(names))
        assert not covered & matched, entry
        covered |= matched
    assert covered == names
    # The listed bundle entry is the route-suffixed builder asset: it matches
    # the deterministic route name and rejects the formula-only name the
    # manual staging commands produce.
    (bundle_pattern,) = [
        pattern for entry, pattern in _documented_directory() if "<route>" in entry
    ]
    assert re.fullmatch(bundle_pattern, bundle["name"])
    assert re.fullmatch(bundle_pattern, BUNDLE_NAME)
    assert not re.fullmatch(bundle_pattern, release.release_asset_name(FORMULA, VERSION))
    assert not re.fullmatch(bundle_pattern, WHEEL_NAME)


def test_release_guide_separates_the_asset_directory_from_other_release_material():
    text = " ".join(GUIDE.read_text(encoding="utf-8").split()).lower()
    for phrase in (
        "the two never share a directory, because the verifier checks an exact file list",
        "`sha256sums`, covering exactly the wheel, every bundle, and both indexes",
        "a source distribution, a lock file, "
        "or any other file inside the directory is rejected as unexpected",
        "that directory is not the release asset directory",
        "the builder never writes them",
        "release asset directory unchanged, then the separately built and",
    ):
        assert phrase in text, phrase
    # The retired contract merged a manual staging directory (sdist, locks,
    # formula-named bundles) into one checksum list; it must not return.
    for retired in (
        "covering the wheel, sdist, every bundle, and the locks",
        "*.lock.json > sha256sums",
        "selected bundles, locks, and sha256sums",
    ):
        assert retired not in text, retired


def test_release_guide_build_procedure_mirrors_the_release_workflow():
    procedure = "\n".join(
        re.findall(
            r"```console\n(.*?)```", _guide_section("## Build the release asset directory"), re.S
        )
    )
    workflow = WORKFLOW.read_text(encoding="utf-8")
    for step in (
        "scripts/build_release_assets.py build",
        "scripts/build_release_assets.py verify",
        "diff -r",
    ):
        assert step in procedure, step
        assert step in workflow, step
    assert procedure.count("scripts/build_release_assets.py build") == 2
    assert workflow.count("scripts/build_release_assets.py build") == 2
    assert "release.yml" in _guide_section("## What a release contains")
