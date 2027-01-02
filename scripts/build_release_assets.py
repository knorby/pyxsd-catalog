"""Build and verify deterministic catalog release assets.

Run ``build`` inside an environment that has a candidate pyxsd wheel and the
built base pyxsd-catalog wheel installed (never an editable checkout). The
build discovers the installed catalog snapshot, enumerates every formula route
core reports, builds one selected-route content bundle for each structurally
eligible route whose closure declares content, writes the standalone strict
version-1 ``release.json`` and rich ``release-manifest.json``, and writes
``SHA256SUMS`` beside the Python/TOML/asset wheel and bundles. Structurally
ineligible candidates stay out of the release; a malformed record, an
exhausted search budget, or a lock failure aborts the build. ``verify`` checks
the resulting directory and its core compatibility separately.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyxsd.catalog import (
    Catalog,
    CatalogError,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FormulaPreflight,
    FormulaRecord,
    ProviderRecord,
    ResolvedFormula,
    ResourceCache,
    ResourceFetcher,
    ResourceLimits,
    VerifiedResourceStore,
    build_bundle,
    resolve_formula,
)
from pyxsd.pipeline import RoutePlanningError
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy


def _load_release_metadata():
    """Load the verifier beside this script, including under isolated Python."""
    name = "_pyxsd_catalog_release_metadata"
    path = Path(__file__).resolve().with_name("release_metadata.py")
    existing = sys.modules.get(name)
    if existing is not None:
        if Path(existing.__file__).resolve() != path:
            raise ImportError(f"release metadata already loaded from {existing.__file__}")
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load release metadata from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


release = _load_release_metadata()

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALLOWED_REDIRECT_ORIGINS = ("https://release-assets.githubusercontent.com",)
STORE_LIMITS = ResourceLimits(
    source_bytes=256 * 1024 * 1024,
    member_bytes=256 * 1024 * 1024,
    total_bytes=512 * 1024 * 1024,
    fetch_timeout=120.0,
)
REMOTE_LIMITS = RemoteLimits(
    response_bytes=128 * 1024 * 1024,
    closure_bytes=512 * 1024 * 1024,
    resources=64,
    depth=16,
    redirects=10,
    connect_timeout=30.0,
    read_timeout=120.0,
    request_seconds=300.0,
)


@dataclass(frozen=True, slots=True)
class _SelectedBundle:
    formula: FormulaRecord
    resolved: ResolvedFormula
    route: str
    transforms: tuple[str, ...]
    resources: tuple[str, ...]


def _digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _project_version(root: Path) -> str:
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = metadata["project"]
    if project["name"] != release.DISTRIBUTION:
        raise RuntimeError(f"project name {project['name']!r} is not {release.DISTRIBUTION!r}")
    version = project["version"]
    release.wheel_asset_name(version)
    return version


def _source_package_files(root: Path) -> dict[str, Path]:
    source = root / "src"
    package = source / "pyxsd_catalog"
    if source.is_symlink() or package.is_symlink():
        raise RuntimeError(f"catalog package {package} is a symlink")
    files = {}
    for path in package.rglob("*"):
        if path.is_symlink():
            raise RuntimeError(f"catalog package member {path} is a symlink")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            files[path.relative_to(source).as_posix()] = path
    return files


def _verify_installed_snapshot(root: Path, version: str) -> None:
    """Require the installed catalog wheel to match this checkout's source."""

    try:
        distribution = importlib.metadata.distribution(release.DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError as error:
        raise RuntimeError(
            "install the built pyxsd-catalog wheel in this environment before building assets"
        ) from error
    if distribution.version != version:
        raise RuntimeError(
            f"installed catalog version {distribution.version!r} does not match source {version!r}"
        )
    direct = distribution.read_text("direct_url.json")
    if direct is not None:
        info = json.loads(direct)
        if info.get("dir_info", {}).get("editable"):
            raise RuntimeError(
                "release assets require an installed catalog wheel, not an editable checkout"
            )
    expected = _source_package_files(root)
    installed = {
        str(file).replace("\\", "/")
        for file in (distribution.files or ())
        if str(file).startswith("pyxsd_catalog/")
    }
    if installed != set(expected):
        missing = sorted(set(expected) - installed)
        extra = sorted(installed - set(expected))
        raise RuntimeError(
            f"installed catalog snapshot does not match source (missing={missing}, extra={extra})"
        )
    for relative, path in expected.items():
        located = distribution.locate_file(relative)
        if located.read_bytes() != path.read_bytes():
            raise RuntimeError(f"installed catalog file {relative} does not match source")


def _snapshot(catalog: Catalog) -> tuple[list[str], list[str]]:
    record_ids = []
    for record in catalog.records.values():
        provenance = record.provenance
        if (
            isinstance(record, ProviderRecord)
            and str(record.id) == release.CORE_XSLT_PROVIDER
            and record.distribution == "pyxsd"
            and record.entry_point == "pyxsd.pipeline.xslt:XsltProvider"
            and provenance is not None
            and provenance.distribution == "pyxsd"
            and provenance.entry_point == "pyxsd"
            and provenance.source_id == "installed:pyxsd:pyxsd:providers"
        ):
            # Core's provider is available to route selection, not catalog-owned.
            continue
        if (
            provenance is None
            or provenance.distribution != release.DISTRIBUTION
            or provenance.entry_point != "pyxsd-catalog"
        ):
            raise RuntimeError(
                "release assets must be built against a clean environment containing only the "
                "installed pyxsd-catalog entry point and core XSLT provider"
            )
        record_ids.append(str(record.id))
    resource_ids = sorted(
        str(record.id) for record in catalog.records.values() if record.id.kind.value == "resource"
    )
    return sorted(record_ids), resource_ids


def _selected_bundles(catalog: Catalog, store: VerifiedResourceStore) -> list[_SelectedBundle]:
    """Select every structurally eligible formula route whose closure declares content.

    Core's preflight enumerates each formula's complete candidate set in
    declared-only mode, so local readiness never enters the selection. A route
    core reports ``ineligible`` cannot be selected in any environment and is
    skipped before any lock is attempted; every other candidate, direct or
    indirect, is locked for its exact resource closure. Definition, planning,
    and lock errors propagate and abort the build rather than narrowing the
    selection.
    """
    preflight = FormulaPreflight(catalog, store)
    entries: list[_SelectedBundle] = []
    formulas = sorted(
        (record for record in catalog.records.values() if isinstance(record, FormulaRecord)),
        key=lambda record: str(record.id),
    )
    for record in formulas:
        resolved = resolve_formula(catalog, record)
        report = preflight.describe(record, extension_policy="off")
        for route in report.routes:
            if route.state == "ineligible":
                continue
            transforms = tuple(step.transform_id for step in route.steps)
            lock = json.loads(
                CatalogLock.create(
                    catalog,
                    record,
                    transforms=transforms,
                    extension_policy="off",
                ).to_json()
            )
            resources = tuple(sorted(lock.get("resources", ())))
            if not resources:
                continue
            entries.append(_SelectedBundle(record, resolved, route.id, transforms, resources))
    return entries


def _fetch_resources(catalog: Catalog, store: VerifiedResourceStore, ids: list[str]) -> None:
    remote = RemoteResourcePolicy(
        allowed_origins=ALLOWED_REDIRECT_ORIGINS,
        limits=REMOTE_LIMITS,
    )
    policy = CatalogResourcePolicy(
        catalog,
        remote,
        store=store,
        fetch_mode=FetchMode.ON_DEMAND,
    )
    ResourceFetcher(policy).fetch(sorted(set(ids)))


def _read_bundle_members(path: Path, wanted: set[str]) -> dict[str, tuple[str, int]]:
    codec_name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    # build_bundle already required and loaded this codec before writing the archive.
    codec = importlib.import_module(codec_name)
    found: dict[str, tuple[str, int]] = {}
    with path.open("rb") as raw:
        reader = codec.open(
            raw,
            "rb",
            options={codec.DecompressionParameter.window_log_max: 23},
        )
        try:
            with tarfile.open(fileobj=reader, mode="r|") as archive:
                for member in archive:
                    if member.name not in wanted:
                        continue
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise RuntimeError(f"bundle member {member.name} is not readable")
                    data = stream.read()
                    found[member.name] = (_digest_bytes(data), len(data))
        finally:
            reader.close()
    missing = sorted(wanted - set(found))
    if missing:
        raise RuntimeError(f"bundle {path.name} is missing members {missing}")
    return found


def _build_bundle_asset(
    catalog: Catalog,
    store: VerifiedResourceStore,
    out_dir: Path,
    selection: _SelectedBundle,
    version: str,
) -> dict[str, Any]:
    formula = str(selection.formula.id)
    route = selection.route
    name = release.release_asset_name(formula, version, route)
    path = out_dir / name
    index = build_bundle(
        selection.resolved,
        store,
        path,
        catalog=catalog,
        transforms=selection.transforms,
        extension_policy="off",
    )
    members = _read_bundle_members(
        path,
        {"bundle.json", "NOTICE", *(item.member for item in index.licenses)},
    )
    resources = [
        {
            "resource_id": item.resource_id,
            "member": item.member,
            "digest": item.digest,
            "size": item.size,
            "archive_entry": item.archive_entry,
            "entry_sha256": item.entry_sha256,
            "license": item.license,
            "source_url": item.source_url,
        }
        for item in index.resources
    ]
    licenses = [
        {
            "resource_id": item.resource_id,
            "member": item.member,
            "license": item.license,
            "sha256": members[item.member][0],
            "size": members[item.member][1],
        }
        for item in index.licenses
    ]
    raw = path.read_bytes()
    return {
        "kind": "bundle",
        "formula": formula,
        "route": route,
        "transforms": list(selection.transforms),
        "name": name,
        "sha256": _digest_bytes(raw),
        "size": len(raw),
        "namespace": index.namespace,
        "manifest_revision": index.manifest_revision,
        "records": sorted(
            {*index.records, formula, *selection.transforms} - {release.CORE_XSLT_PROVIDER}
        ),
        "core_providers": [
            record for record in index.records if record == release.CORE_XSLT_PROVIDER
        ],
        "resources": resources,
        "licenses": licenses,
        "notice": {
            "member": "NOTICE",
            "sha256": members["NOTICE"][0],
            "size": members["NOTICE"][1],
        },
        "bundle_json": {
            "member": "bundle.json",
            "sha256": members["bundle.json"][0],
            "size": members["bundle.json"][1],
        },
    }


def _copy_for_wheel(root: Path, stage: Path) -> None:
    stage.mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(root / name, stage / name)
    shutil.copytree(
        root / "src",
        stage / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )


def _build_wheel(root: Path, version: str, out_dir: Path) -> Path:
    with tempfile.TemporaryDirectory(prefix="pyxsd-catalog-wheel-stage-") as temporary:
        stage = Path(temporary) / "project"
        _copy_for_wheel(root, stage)
        env = dict(os.environ)
        env["SOURCE_DATE_EPOCH"] = "0"
        completed = subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(out_dir), str(stage)],
            cwd=stage,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"building the release wheel failed:\n{completed.stdout}{completed.stderr}"
            )
    wheel = out_dir / release.wheel_asset_name(version)
    if not wheel.is_file():
        raise RuntimeError(f"wheel build did not create {wheel.name}")
    return wheel


def _root_legal_files(root: Path) -> list[dict[str, Any]]:
    legal = []
    for member in sorted(release.LEGAL_MEMBERS):
        raw = (root / member).read_bytes()
        legal.append({"member": member, "sha256": _digest_bytes(raw), "size": len(raw)})
    return legal


def _verify_wheel_snapshot(
    wheel: Path, root: Path, version: str
) -> dict[str, list[dict[str, Any]]]:
    expected = _source_package_files(root)
    try:
        contents = release._package_contents(
            {member: path.stat().st_size for member, path in expected.items()},
            lambda member: expected[member].read_bytes(),
        )
        _verify_built_wheel(wheel, expected, version, _root_legal_files(root))
    except release.ReleaseMetadataError as exc:
        raise RuntimeError(str(exc)) from exc
    return contents


def _verify_built_wheel(
    wheel: Path, expected: dict[str, Path], version: str, legal: list[dict[str, Any]]
) -> None:
    with zipfile.ZipFile(wheel) as archive:
        release._wheel_contents(archive, version, legal)
        names = {name for name in archive.namelist() if name.startswith("pyxsd_catalog/")}
        if names != set(expected):
            raise RuntimeError("release wheel contents do not match the source snapshot")
        for name, path in expected.items():
            if archive.read(name) != path.read_bytes():
                raise RuntimeError(f"release wheel file {name} does not match source")


def build_release_assets(
    out_dir: str | Path,
    *,
    cache_root: str | Path,
    root: str | Path = PROJECT_ROOT,
    origin: str = release.DEFAULT_ORIGIN,
    allow_network: bool = False,
) -> dict[str, Any]:
    """Build one coherent wheel, bundle, checksum, and index set from installed catalog."""

    root_path = Path(root)
    out = Path(out_dir)
    if out.exists():
        if not out.is_dir() or any(out.iterdir()):
            raise RuntimeError(f"output directory {out} must be absent or empty")
    else:
        out.mkdir(parents=True)
    version = _project_version(root_path)
    _verify_installed_snapshot(root_path, version)
    store = VerifiedResourceStore(ResourceCache(cache_root), STORE_LIMITS)
    catalog = Catalog.discover()
    record_ids, resource_ids = _snapshot(catalog)
    selections = _selected_bundles(catalog, store)
    with tempfile.TemporaryDirectory(prefix="pyxsd-catalog-wheel-out-") as temporary:
        built = _build_wheel(root_path, version, Path(temporary))
        contents = _verify_wheel_snapshot(built, root_path, version)
        wheel_bytes = built.read_bytes()
    if allow_network:
        _fetch_resources(
            catalog,
            store,
            [resource for selection in selections for resource in selection.resources],
        )
    bundles: dict[str, dict[str, Any]] = {}
    for selection in selections:
        asset = _build_bundle_asset(catalog, store, out, selection, version)
        bundles[selection.route] = asset
    bundles = dict(sorted(bundles.items()))

    def document(wheel_entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema_version": release.RELEASE_SCHEMA_VERSION,
            "catalog": {
                "name": release.DISTRIBUTION,
                "version": version,
                "tag": f"v{version}",
            },
            "origin": origin,
            "compatibility": {
                "core": release.SUPPORTED_CORE_RANGE,
                "manifest_versions": list(release.MANIFEST_VERSIONS),
                "provider_protocols": list(release.PROVIDER_PROTOCOLS),
            },
            "legal": _root_legal_files(root_path),
            "catalog_records": record_ids,
            "catalog_resources": resource_ids,
            "assets": {"wheel": wheel_entry, "bundles": bundles},
        }

    wheel_name = release.wheel_asset_name(version)
    (out / wheel_name).write_bytes(wheel_bytes)
    final_document = document(
        {
            "kind": "wheel",
            "name": wheel_name,
            "sha256": _digest_bytes(wheel_bytes),
            "size": len(wheel_bytes),
            **contents,
        }
    )
    release.validate_release_index(final_document)
    core_bytes = release.canonical_json(release.core_release_index(final_document))
    (out / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(final_document))
    (out / release.CORE_RELEASE_INDEX_NAME).write_bytes(core_bytes)
    files = sorted(
        path.name
        for path in out.iterdir()
        if path.is_file() and path.name != release.CHECKSUMS_NAME
    )
    (out / release.CHECKSUMS_NAME).write_text(
        "".join(f"{_digest_bytes((out / name).read_bytes())}  {name}\n" for name in files),
        encoding="utf-8",
    )
    return final_document


def _check_release_lock(path: Path) -> None:
    lock = tomllib.loads(path.read_text(encoding="utf-8"))
    core = [package for package in lock.get("package", []) if package["name"] == "pyxsd"]
    if not core or any(not (package.get("sdist") or package.get("wheels")) for package in core):
        raise RuntimeError(
            "uv.lock has no core release artifact; after core publication run "
            "'uv lock --refresh-package pyxsd --upgrade-package pyxsd' and commit the lock"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    build = subcommands.add_parser("build", help="build the release asset directory")
    build.add_argument("--out-dir", required=True, type=Path)
    build.add_argument("--cache-root", required=True, type=Path)
    build.add_argument("--origin", default=release.DEFAULT_ORIGIN)
    build.add_argument(
        "--allow-network",
        action="store_true",
        help="fetch missing pinned catalog resources before building bundles",
    )
    verify = subcommands.add_parser("verify", help="verify a built release asset directory")
    verify.add_argument("--directory", required=True, type=Path)
    verify.add_argument("--core-version", default=None)
    check_lock = subcommands.add_parser(
        "check-lock", help="check the publication lock has core artifacts"
    )
    check_lock.add_argument("--lock", type=Path, default=PROJECT_ROOT / "uv.lock")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            document = build_release_assets(
                args.out_dir,
                cache_root=args.cache_root,
                origin=args.origin,
                allow_network=args.allow_network,
            )
            print(
                json.dumps(
                    {
                        "tag": document["catalog"]["tag"],
                        "version": document["catalog"]["version"],
                        "assets": 1 + len(document["assets"]["bundles"]),
                        "bundles": sorted(document["assets"]["bundles"]),
                    },
                    sort_keys=True,
                )
            )
        elif args.command == "verify":
            core_version = args.core_version or importlib.metadata.version("pyxsd")
            summary = release.verify_release_assets(args.directory, core_version=core_version)
            print(json.dumps(summary, sort_keys=True))
        else:
            _check_release_lock(args.lock)
    except (
        CatalogError,
        RoutePlanningError,
        OSError,
        RuntimeError,
        release.ReleaseMetadataError,
        ValueError,
    ) as error:
        parser.exit(1, f"{args.command}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
