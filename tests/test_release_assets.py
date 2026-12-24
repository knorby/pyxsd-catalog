"""Release assets, compatibility metadata, and verification contracts."""

from __future__ import annotations

import copy
import hashlib
import importlib.resources
import importlib.util
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from pandoc_fixtures import (
    PANDOC_COMPONENT_SIZE,
    PANDOC_COMPONENT_URL,
    PANDOC_GRAMMAR_ENTRY,
    PANDOC_GRAMMAR_SHA256,
    local_component_archive,
    seed_pandoc_component,
)
from pyxsd.catalog import (
    BundleError,
    Catalog,
    CatalogLock,
    CatalogResourcePolicy,
    FetchMode,
    FormulaRecord,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
    import_bundle,
    install_bundle,
    load_release_index,
    resolve_formula,
)
from pyxsd.resource_policy import ResourceData
from pyxsd_catalog import release
from pyxsd_catalog.release import ReleaseMetadataError

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_release_assets.py"
FORMULA_PANDOC = "catalog:pyxsd.official/formula/xhtml-docx@2"
IMPLEMENTATION_PANDOC = "catalog:pyxsd.official/implementation/xhtml-docx-pandoc@2"
FORMULA_INVOICE = "catalog:pyxsd.official/formula/xrechnung-invoice-pdf@1"
IMPLEMENTATION_INVOICE_REPORTLAB = "catalog:pyxsd.official/implementation/xrechnung-reportlab@1"
IMPLEMENTATION_INVOICE_REPORTLAB_V2 = "catalog:pyxsd.official/implementation/xrechnung-reportlab@2"
IMPLEMENTATION_INVOICE_XHTML_V1 = (
    "catalog:pyxsd.official/implementation/xrechnung-xhtml-weasyprint@1"
)
IMPLEMENTATION_INVOICE_XHTML_V2 = (
    "catalog:pyxsd.official/implementation/xrechnung-xhtml-weasyprint@2"
)
IMPLEMENTATION_INVOICE_NESTED = (
    "catalog:pyxsd.official/implementation/xhtml-pdf-weasyprint@adapter-1"
)
FORMULA_XHTML = "catalog:pyxsd.official/formula/xhtml-pdf@1"
PANDOC_RESOURCE = "catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2"
XSL_RESOURCE = "catalog:pyxsd.official/resource/ubl-invoice-xhtml-xsl@1"
CSS_RESOURCE = "catalog:pyxsd.official/resource/xrechnung-invoice-css@1"
INVOICE_SHARED_RESOURCES = {
    "catalog:pyxsd.official/resource/en16931-ubl-validation@validation-1.3.16",
    "catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15",
    "catalog:pyxsd.official/resource/ubl-oasis-catalog@1",
    "catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0",
}
INVOICE_XHTML_ONLY_RESOURCES = {XSL_RESOURCE, CSS_RESOURCE}
INVOICE_RESOURCES = INVOICE_SHARED_RESOURCES | INVOICE_XHTML_ONLY_RESOURCES
INVOICE_LISTED = {
    IMPLEMENTATION_INVOICE_XHTML_V1,
    IMPLEMENTATION_INVOICE_XHTML_V2,
    IMPLEMENTATION_INVOICE_NESTED,
    "catalog:pyxsd.official/transform/ubl-invoice-xhtml@1",
    "catalog:pyxsd.official/transform/xhtml-pdf@1",
    "catalog:pyxsd.official/transform/xhtml-pdf@2",
    "catalog:pyxsd.official/transform/xhtml-resources@1",
    "catalog:pyxsd.official/transform/xhtml-resources@2",
}
PANDOC_LISTED = {
    "catalog:pyxsd.official/format/docx@1",
    "catalog:pyxsd.official/format/pandoc-ast@2",
    "catalog:pyxsd.official/transform/xhtml-to-pandoc-ast@2",
    "catalog:pyxsd.official/transform/pandoc-ast-to-docx@2",
}
SMALL_LIMITS = ResourceLimits(
    source_bytes=256 * 1024 * 1024, member_bytes=256 * 1024 * 1024, total_bytes=512 * 1024 * 1024
)
SYNTH_VERSION = "0.1.0"
SYNTH_TAG = "v0.1.0"
SYNTH_FORMULA = "catalog:demo/formula/demo@1"
SYNTH_IMPLEMENTATION = "catalog:demo/implementation/demo@1"
SYNTH_RESOURCE = "catalog:demo/resource/data@1"
SYNTH_BUNDLE_NAME = "pyxsd_catalog-demo-1-0.1.0.tar.zst"
SYNTH_SELECTED_BUNDLE_NAME = "pyxsd_catalog-demo-1-demo-1-0.1.0.tar.zst"
SYNTH_WHEEL_NAME = "pyxsd_catalog-0.1.0-py3-none-any.whl"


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


@pytest.fixture(scope="session")
def release_assets(builder, pandoc_assets, tmp_path_factory):
    directory = tmp_path_factory.mktemp("catalog-release-assets")
    document = builder.build_release_assets(
        directory,
        cache_root=pandoc_assets.root,
        root=ROOT,
        allow_network=False,
    )
    raw = (directory / release.RELEASE_INDEX_NAME).read_bytes()
    assert release.load_release_document(raw) == document
    return SimpleNamespace(directory=directory, document=document)


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_info(path: Path, member: str) -> dict[str, object]:
    data = path.read_bytes()
    return {"member": member, "sha256": _hash_bytes(data), "size": len(data)}


def _create_synthetic_release(directory: Path) -> tuple[Path, dict]:
    """Create a tiny valid release directory for validation branch tests."""

    directory.mkdir(parents=True, exist_ok=True)
    legal_members = sorted(release.LEGAL_MEMBERS)
    legal_files = {member: f"legal {member}\n".encode() for member in legal_members}
    bundle_bytes = b"synthetic bundle payload\n"
    bundle_digest = _hash_bytes(bundle_bytes)
    resource_member = f"objects/{bundle_digest}"
    resource = {
        "resource_id": SYNTH_RESOURCE,
        "member": resource_member,
        "digest": bundle_digest,
        "size": len(bundle_bytes),
        "archive_entry": None,
        "entry_sha256": None,
        "license": "MIT",
        "source_url": "https://example.invalid/data",
    }
    license_digest = "b" * 64
    notice_digest = "c" * 64
    bundle_json_digest = "d" * 64
    bundle_doc = {
        "kind": "bundle",
        "formula": SYNTH_FORMULA,
        "implementation": SYNTH_IMPLEMENTATION,
        "name": SYNTH_SELECTED_BUNDLE_NAME,
        "sha256": bundle_digest,
        "size": len(bundle_bytes),
        "namespace": "demo",
        "manifest_revision": "2026-12-13",
        "records": sorted([SYNTH_FORMULA, SYNTH_IMPLEMENTATION, SYNTH_RESOURCE]),
        "resources": [resource],
        "licenses": [
            {
                "resource_id": SYNTH_RESOURCE,
                "member": "licenses/upstream",
                "license": "MIT",
                "sha256": license_digest,
                "size": 12,
            }
        ],
        "notice": {"member": "NOTICE", "sha256": notice_digest, "size": 40},
        "bundle_json": {"member": "bundle.json", "sha256": bundle_json_digest, "size": 80},
    }
    provisional = {
        "schema_version": release.RELEASE_SCHEMA_VERSION,
        "catalog": {"name": release.DISTRIBUTION, "version": SYNTH_VERSION, "tag": SYNTH_TAG},
        "origin": release.DEFAULT_ORIGIN,
        "compatibility": {
            "core": release.SUPPORTED_CORE_RANGE,
            "manifest_versions": list(release.MANIFEST_VERSIONS),
            "provider_protocols": list(release.PROVIDER_PROTOCOLS),
        },
        "legal": [
            {
                **_file_info_from_bytes(member, legal_files[member]),
            }
            for member in legal_members
        ],
        "catalog_records": sorted([SYNTH_RESOURCE, SYNTH_FORMULA, SYNTH_IMPLEMENTATION]),
        "catalog_resources": [SYNTH_RESOURCE],
        "assets": {
            "wheel": {
                "kind": "wheel",
                "name": SYNTH_WHEEL_NAME,
                "sha256": "0" * 64,
                "size": 0,
            },
            "bundles": {SYNTH_IMPLEMENTATION: bundle_doc},
        },
    }
    core_index_bytes = release.canonical_json(release.core_release_index(provisional))

    wheel_buffer = io.BytesIO()
    with zipfile.ZipFile(wheel_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("pyxsd_catalog/__init__.py", b"# synthetic package\n")
        for member, data in legal_files.items():
            archive.writestr(
                f"pyxsd_catalog-{SYNTH_VERSION}.dist-info/licenses/{member}",
                data,
            )
    wheel_bytes = wheel_buffer.getvalue()
    document = copy.deepcopy(provisional)
    document["assets"]["wheel"].update(
        {"sha256": _hash_bytes(wheel_bytes), "size": len(wheel_bytes)}
    )
    assert release.validate_release_index(document) is None
    (directory / release.RELEASE_INDEX_NAME).write_bytes(release.canonical_json(document))
    (directory / release.CORE_RELEASE_INDEX_NAME).write_bytes(core_index_bytes)
    (directory / SYNTH_WHEEL_NAME).write_bytes(wheel_bytes)
    (directory / SYNTH_SELECTED_BUNDLE_NAME).write_bytes(bundle_bytes)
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


def _file_info_from_bytes(member: str, data: bytes) -> dict[str, object]:
    return {"member": member, "sha256": _hash_bytes(data), "size": len(data)}


@pytest.fixture
def synthetic_release(tmp_path):
    return _create_synthetic_release(tmp_path / "release")


def _bundle_members(path: Path, wanted: set[str] | None = None) -> dict[str, bytes]:
    module_name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    codec = importlib.import_module(module_name)
    found: dict[str, bytes] = {}
    with path.open("rb") as raw:
        reader = codec.open(
            raw,
            "rb",
            options={codec.DecompressionParameter.window_log_max: 23},
        )
        try:
            with tarfile.open(fileobj=reader, mode="r|") as tar:
                for member in tar:
                    if wanted is None or member.name in wanted:
                        stream = tar.extractfile(member)
                        assert stream is not None
                        found[member.name] = stream.read()
        finally:
            reader.close()
    return found


# ---------------------------------------------------------------------------
# compatibility ranges and deterministic names


def test_compatibility_range_is_the_tested_next_minor_line():
    assert release.LEGAL_MEMBERS == ("LICENSE", "NOTICE")
    assert "BSD" not in " ".join(release.LEGAL_MEMBERS)
    assert "GPL" not in " ".join(release.LEGAL_MEMBERS)
    assert release.SUPPORTED_CORE_RANGE == ">=1.6.0,<1.7"
    assert release.core_version_compatible("1.6.0")
    assert release.core_version_compatible("1.6.9")
    assert not release.core_version_compatible("1.5.0")
    assert not release.core_version_compatible("1.7.0")
    assert not release.core_version_compatible("2.0.0")
    # Operator and partial-version parsing are exercised directly as well.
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
    assert release.wheel_asset_name("0.1.0") == SYNTH_WHEEL_NAME
    assert release.release_asset_name(SYNTH_FORMULA, "0.1.0") == SYNTH_BUNDLE_NAME
    assert (
        release.release_asset_name(SYNTH_FORMULA, "0.1.0", SYNTH_IMPLEMENTATION)
        == SYNTH_SELECTED_BUNDLE_NAME
    )
    assert (
        release.release_asset_name(
            "catalog:demo/formula/a.b@v2-rc",
            "1.2.3",
            "catalog:demo/implementation/impl.x@adapter-1",
        )
        == "pyxsd_catalog-a.b-v2-rc-impl.x-adapter-1-1.2.3.tar.zst"
    )
    for value in ("catalog:demo/resource/data@1", "catalog:demo/formula/demo", "not-an-id", 7):
        with pytest.raises(ReleaseMetadataError):
            release.release_asset_name(value, "0.1.0")
    for value in (
        SYNTH_FORMULA,
        "catalog:demo/implementation/demo",
        "catalog:demo/implementation/a@1/extra",
        "not-an-id",
        7,
    ):
        with pytest.raises(ReleaseMetadataError):
            release.release_asset_name(SYNTH_FORMULA, "0.1.0", value)
    with pytest.raises(ReleaseMetadataError, match="version"):
        release.wheel_asset_name("v0.1.0")
    with pytest.raises(ReleaseMetadataError, match="version"):
        release.release_asset_name(SYNTH_FORMULA, "0.1")


# ---------------------------------------------------------------------------
# builder CLI


@pytest.fixture
def cli_build(builder, tmp_path, monkeypatch):
    out = tmp_path / "release"
    cache = tmp_path / "cache"
    run = Mock(side_effect=AssertionError("unexpected subprocess"))
    fetch = Mock(side_effect=AssertionError("unexpected fetch"))
    monkeypatch.setattr(builder.subprocess, "run", run)
    monkeypatch.setattr(builder.ResourceFetcher, "fetch", fetch)
    return SimpleNamespace(
        out=out,
        cache=cache,
        argv=["build", "--out-dir", str(out), "--cache-root", str(cache)],
        run=run,
        fetch=fetch,
    )


def _assert_cli_error(builder, capsys, argv, message):
    with pytest.raises(SystemExit) as error:
        builder.main(argv)
    assert error.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"{argv[0]}: {message}\n"


def _tree_contents(root):
    return {
        path.relative_to(root): path.read_bytes() if path.is_file() else None
        for path in root.rglob("*")
    }


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        (
            "missing",
            "install the built pyxsd-catalog wheel in this environment before building assets",
        ),
        ("editable", "release assets require an installed catalog wheel, not an editable checkout"),
        ("version", "installed catalog version '9.9.9' does not match source '0.1.0'"),
        (
            "inventory",
            "installed catalog snapshot does not match source "
            "(missing=['pyxsd_catalog/__init__.py'], extra=['pyxsd_catalog/obsolete.py'])",
        ),
        ("bytes", "installed catalog file pyxsd_catalog/__init__.py does not match source"),
    ],
)
def test_cli_rejects_invalid_installed_snapshot(
    builder, cli_build, capsys, monkeypatch, tmp_path, problem, message
):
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
        version="9.9.9" if problem == "version" else SYNTH_VERSION,
        files=files,
        read_text=Mock(
            return_value='{"dir_info":{"editable":true}}' if problem == "editable" else None,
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

    _assert_cli_error(builder, capsys, [*cli_build.argv, "--allow-network"], message)
    get_distribution.assert_called_once_with(release.DISTRIBUTION)
    assert not _tree_contents(cli_build.out)
    assert not cli_build.cache.exists()
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_not_called()


@pytest.mark.parametrize(
    "provenance",
    [
        None,
        SimpleNamespace(distribution="private-catalog", entry_point="official"),
        SimpleNamespace(distribution=release.DISTRIBUTION, entry_point="other"),
    ],
    ids=["missing", "wrong-distribution", "wrong-entry-point"],
)
def test_cli_rejects_nonofficial_provenance(builder, cli_build, capsys, monkeypatch, provenance):
    catalog = SimpleNamespace(records={"record": SimpleNamespace(provenance=provenance)})
    monkeypatch.setattr(builder.Catalog, "discover", lambda: catalog)
    ResourceCache(cli_build.cache)
    before = _tree_contents(cli_build.cache)

    _assert_cli_error(
        builder,
        capsys,
        [*cli_build.argv, "--allow-network"],
        "release assets must be built against a clean environment containing only the "
        "installed official pyxsd-catalog entry point",
    )
    assert not _tree_contents(cli_build.out)
    assert _tree_contents(cli_build.cache) == before
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_not_called()


def test_cli_preserves_nonempty_output(builder, cli_build, capsys, monkeypatch):
    cli_build.out.mkdir()
    (cli_build.out / "keep").write_bytes(b"previous release")
    distribution = Mock(side_effect=AssertionError("unexpected distribution lookup"))
    monkeypatch.setattr(builder.importlib.metadata, "distribution", distribution)
    before = _tree_contents(cli_build.out)

    _assert_cli_error(
        builder, capsys, cli_build.argv, f"output directory {cli_build.out} must be absent or empty"
    )
    assert _tree_contents(cli_build.out) == before
    assert not cli_build.cache.exists()
    distribution.assert_not_called()
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_not_called()


def test_cli_requires_bundle_codec(builder, cli_build, capsys, monkeypatch):
    codec_name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    monkeypatch.setitem(sys.modules, codec_name, None)
    ResourceCache(cli_build.cache)
    before = _tree_contents(cli_build.cache)
    version = f"{sys.version_info.major}.{sys.version_info.minor}"

    _assert_cli_error(
        builder,
        capsys,
        cli_build.argv,
        f"Zstandard codec is not installed for Python {version}.\n"
        'Install it with: python -m pip install "pyxsd[bundles]"\n'
        "For an offline environment, provision the wheel for backports.zstd and install:\n"
        '  python -m pip install --no-index --find-links <wheel-dir> "pyxsd[bundles]"',
    )
    assert not _tree_contents(cli_build.out)
    assert _tree_contents(cli_build.cache) == before
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_not_called()


def test_cli_network_opt_in_requests_pinned_formula_resources(builder, cli_build, capsys):
    ResourceCache(cli_build.cache)
    before = _tree_contents(cli_build.cache)
    cli_build.fetch.side_effect = RuntimeError("offline test transport refused the request")

    _assert_cli_error(
        builder,
        capsys,
        [*cli_build.argv, "--allow-network"],
        "offline test transport refused the request",
    )
    cli_build.fetch.assert_called_once_with(sorted(INVOICE_RESOURCES | {PANDOC_RESOURCE}))
    assert not _tree_contents(cli_build.out)
    assert _tree_contents(cli_build.cache) == before
    cli_build.run.assert_not_called()


@pytest.fixture
def packaged_bundle_only(builder, monkeypatch):
    # Exercise the real bundle writer using a formula that needs no downloaded archives.
    select_bundles = builder._selected_bundles
    monkeypatch.setattr(
        builder,
        "_selected_bundles",
        lambda catalog: [
            selection
            for selection in select_bundles(catalog)
            if str(selection.formula.id) == FORMULA_PANDOC
        ],
    )
    return release.release_asset_name(FORMULA_PANDOC, SYNTH_VERSION, IMPLEMENTATION_PANDOC)


def _fake_wheel_build(command, *, cwd, env, capture_output, text, check, corrupt=None):
    out = Path(command[4])
    assert command == ["uv", "build", "--wheel", "--out-dir", str(out), str(cwd)]
    assert env["SOURCE_DATE_EPOCH"] == "0"
    assert capture_output and text and not check
    source = cwd / "src"
    with zipfile.ZipFile(out / SYNTH_WHEEL_NAME, "w") as archive:
        for path in sorted((source / "pyxsd_catalog").rglob("*")):
            if path.is_file():
                member = path.relative_to(source).as_posix()
                if member == corrupt:
                    archive.writestr(member, b"unexpected bytes")
                else:
                    archive.write(path, member)
        for member in sorted(release.LEGAL_MEMBERS):
            legal = f"pyxsd_catalog-{SYNTH_VERSION}.dist-info/licenses/{member}"
            if corrupt == "legal-missing" and member == "NOTICE":
                continue
            if corrupt == "legal-bytes" and member == "NOTICE":
                archive.writestr(legal, b"unexpected legal bytes\n")
            else:
                archive.write(cwd / member, legal)
        if corrupt == "inventory":
            archive.writestr("pyxsd_catalog/unexpected.py", b"")
        if corrupt == "embedded-release":
            archive.writestr("pyxsd_catalog/manifests/release.json", b"{}\n")
    return SimpleNamespace(returncode=0)


def test_cli_build_and_verify_offline(builder, cli_build, capsys, packaged_bundle_only):
    seed_pandoc_component(Catalog.discover(), VerifiedResourceStore(ResourceCache(cli_build.cache)))
    cli_build.run.side_effect = _fake_wheel_build
    origin = "https://example.invalid/releases"
    assert builder.main([*cli_build.argv, "--origin", origin]) == 0
    captured = capsys.readouterr()
    summary = {
        "tag": SYNTH_TAG,
        "version": SYNTH_VERSION,
        "assets": 2,
        "bundles": [IMPLEMENTATION_PANDOC],
    }
    assert json.loads(captured.out) == summary
    assert captured.err == ""
    assert {path.name for path in cli_build.out.iterdir()} == {
        SYNTH_WHEEL_NAME,
        packaged_bundle_only,
        release.RELEASE_INDEX_NAME,
        release.CORE_RELEASE_INDEX_NAME,
        release.CHECKSUMS_NAME,
    }
    rich = json.loads((cli_build.out / release.RELEASE_INDEX_NAME).read_bytes())
    assert rich["origin"] == origin
    (entry,) = rich["assets"]["bundles"].values()
    assert entry["implementation"] == IMPLEMENTATION_PANDOC
    assert entry["name"] == packaged_bundle_only
    strict = json.loads((cli_build.out / release.CORE_RELEASE_INDEX_NAME).read_bytes())
    assert strict["assets"][FORMULA_PANDOC] == {
        "name": packaged_bundle_only,
        "sha256": entry["sha256"],
        "size": entry["size"],
    }
    with zipfile.ZipFile(cli_build.out / SYNTH_WHEEL_NAME) as archive:
        assert "pyxsd_catalog/manifests/release.json" not in archive.namelist()
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_called_once()
    before = _tree_contents(cli_build.out)
    args = ["verify", "--directory", str(cli_build.out)]

    # The override validates metadata; it does not claim a 1.6.0 runtime is installed.
    assert builder.main([*args, "--core-version", "1.6.0"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {**summary, "core_range": ">=1.6.0,<1.7"}
    assert captured.err == ""
    assert _tree_contents(cli_build.out) == before


def test_cli_verify_rejects_incompatible_installed_core(
    builder, capsys, monkeypatch, synthetic_release
):
    directory, _ = synthetic_release
    installed_version = Mock(return_value="1.5.0")
    monkeypatch.setattr(builder.importlib.metadata, "version", installed_version)
    before = _tree_contents(directory)
    _assert_cli_error(
        builder,
        capsys,
        ["verify", "--directory", str(directory)],
        "core version '1.5.0' is outside supported range '>=1.6.0,<1.7'",
    )
    installed_version.assert_called_once_with("pyxsd")
    assert _tree_contents(directory) == before


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("uv", "building the release wheel failed:\nbuild stdout\nbuild stderr"),
        ("missing", f"wheel build did not create {SYNTH_WHEEL_NAME}"),
        ("inventory", "release wheel contents do not match the source snapshot"),
        (
            "pyxsd_catalog/__init__.py",
            "release wheel file pyxsd_catalog/__init__.py does not match source",
        ),
        (
            "embedded-release",
            "release wheel must not embed pyxsd_catalog/manifests/release.json",
        ),
        ("legal-missing", "release wheel is missing legal file NOTICE"),
        ("legal-bytes", "release wheel legal file NOTICE does not match source"),
    ],
)
def test_cli_does_not_publish_failed_wheel(
    builder, cli_build, capsys, packaged_bundle_only, problem, message
):
    seed_pandoc_component(Catalog.discover(), VerifiedResourceStore(ResourceCache(cli_build.cache)))
    before = _tree_contents(cli_build.cache)
    if problem == "uv":
        cli_build.run.side_effect = None
        cli_build.run.return_value = SimpleNamespace(
            returncode=17, stdout="build stdout\n", stderr="build stderr"
        )
    elif problem == "missing":
        cli_build.run.side_effect = None
        cli_build.run.return_value = SimpleNamespace(returncode=0)
    else:
        cli_build.run.side_effect = lambda *args, **kwargs: _fake_wheel_build(
            *args, **kwargs, corrupt=problem
        )

    _assert_cli_error(builder, capsys, cli_build.argv, message)
    # Bundles precede wheel staging. A failed wheel must never escape staging
    # or leave a release index or checksum file that claims a complete build.
    assert [path.name for path in cli_build.out.iterdir()] == [packaged_bundle_only]
    assert _tree_contents(cli_build.cache) == before
    cli_build.fetch.assert_not_called()
    cli_build.run.assert_called_once()


# ---------------------------------------------------------------------------
# installed-snapshot assets


def test_build_is_deterministic_and_matches_metadata(
    builder, release_assets, pandoc_assets, tmp_path
):
    second = tmp_path / "repeat"
    document = builder.build_release_assets(
        second,
        cache_root=pandoc_assets.root,
        root=ROOT,
        allow_network=False,
    )
    first_files = {
        path.name: _hash_bytes(path.read_bytes()) for path in release_assets.directory.iterdir()
    }
    second_files = {path.name: _hash_bytes(path.read_bytes()) for path in second.iterdir()}
    assert first_files == second_files
    assert document == release_assets.document
    bundles = document["assets"]["bundles"]
    assert set(bundles) == {
        IMPLEMENTATION_PANDOC,
        IMPLEMENTATION_INVOICE_REPORTLAB,
        IMPLEMENTATION_INVOICE_REPORTLAB_V2,
        IMPLEMENTATION_INVOICE_XHTML_V1,
        IMPLEMENTATION_INVOICE_XHTML_V2,
    }
    assert len({entry["name"] for entry in bundles.values()}) == len(bundles)
    assert {entry["name"] for entry in bundles.values()} <= set(first_files)
    assert release.RELEASE_INDEX_NAME in first_files
    assert release.CORE_RELEASE_INDEX_NAME in first_files
    assert release.CHECKSUMS_NAME in first_files


def test_build_sorts_selected_bundle_entries_globally(
    builder, release_assets, pandoc_assets, tmp_path, monkeypatch
):
    selected = builder._selected_bundles

    def out_of_order(catalog):
        by_id = {str(item.implementation.id): item for item in selected(catalog)}
        return [
            by_id[IMPLEMENTATION_INVOICE_REPORTLAB_V2],
            by_id[IMPLEMENTATION_INVOICE_REPORTLAB],
            by_id[IMPLEMENTATION_PANDOC],
            by_id[IMPLEMENTATION_INVOICE_XHTML_V1],
            by_id[IMPLEMENTATION_INVOICE_XHTML_V2],
        ]

    monkeypatch.setattr(builder, "_selected_bundles", out_of_order)
    directory = tmp_path / "reordered"
    document = builder.build_release_assets(
        directory,
        cache_root=pandoc_assets.root,
        root=ROOT,
        allow_network=False,
    )
    assert list(document["assets"]["bundles"]) == sorted(document["assets"]["bundles"])
    assert document == release_assets.document
    assert (directory / release.CORE_RELEASE_INDEX_NAME).read_bytes() == (
        release_assets.directory / release.CORE_RELEASE_INDEX_NAME
    ).read_bytes()


def test_release_metadata_matches_one_installed_catalog_snapshot(release_assets):
    document = release_assets.document
    directory = release_assets.directory
    catalog = Catalog.discover()
    record_ids = sorted(str(record_id) for record_id in catalog.records)
    resource_ids = sorted(
        str(record_id)
        for record_id, record in catalog.records.items()
        if record_id.kind.value == "resource"
    )
    assert document["schema_version"] == release.RELEASE_SCHEMA_VERSION == 2
    assert document["catalog"] == {
        "name": "pyxsd-catalog",
        "version": "0.1.0",
        "tag": "v0.1.0",
    }
    assert document["origin"] == release.DEFAULT_ORIGIN
    assert document["compatibility"] == {
        "core": ">=1.6.0,<1.7",
        "manifest_versions": [1, 2],
        "provider_protocols": ["1"],
    }
    assert document["catalog_records"] == record_ids
    assert document["catalog_resources"] == resource_ids
    assert [entry["member"] for entry in document["legal"]] == sorted(release.LEGAL_MEMBERS)
    for entry in document["legal"]:
        raw = (ROOT / entry["member"]).read_bytes()
        assert entry["sha256"] == _hash_bytes(raw)
        assert entry["size"] == len(raw)

    wheel = document["assets"]["wheel"]
    wheel_path = directory / wheel["name"]
    assert wheel["name"] == "pyxsd_catalog-0.1.0-py3-none-any.whl"
    assert wheel["sha256"] == _hash_bytes(wheel_path.read_bytes())
    assert wheel["size"] == wheel_path.stat().st_size
    with zipfile.ZipFile(wheel_path) as archive:
        names = set(archive.namelist())
        assert "pyxsd_catalog/manifests/release.json" not in names
        assert (directory / release.CORE_RELEASE_INDEX_NAME).is_file()
        package_members = {name for name in names if name.startswith("pyxsd_catalog/")}
        assert package_members
        assert all(name.endswith((".py", ".toml")) for name in package_members)
        for entry in document["legal"]:
            path = f"pyxsd_catalog-0.1.0.dist-info/licenses/{entry['member']}"
            data = archive.read(path)
            assert entry["sha256"] == _hash_bytes(data)
            assert entry["size"] == len(data)

    bundles = document["assets"]["bundles"]
    assert set(bundles) == {
        IMPLEMENTATION_PANDOC,
        IMPLEMENTATION_INVOICE_REPORTLAB,
        IMPLEMENTATION_INVOICE_REPORTLAB_V2,
        IMPLEMENTATION_INVOICE_XHTML_V1,
        IMPLEMENTATION_INVOICE_XHTML_V2,
    }
    assert len({entry["name"] for entry in bundles.values()}) == len(bundles)
    for implementation_id, entry in bundles.items():
        path = directory / entry["name"]
        formula = catalog.get(entry["formula"])
        assert isinstance(formula, FormulaRecord)
        assert entry["kind"] == "bundle"
        assert entry["implementation"] == implementation_id
        assert entry["name"] == release.release_asset_name(
            entry["formula"], "0.1.0", implementation_id
        )
        assert entry["sha256"] == _hash_bytes(path.read_bytes())
        assert entry["size"] == path.stat().st_size
        assert entry["records"] == sorted(entry["records"])
        assert entry["formula"] in entry["records"]
        assert entry["implementation"] in entry["records"]
        assert [item["resource_id"] for item in entry["resources"]] == sorted(
            item["resource_id"] for item in entry["resources"]
        )
        assert [item["member"] for item in entry["licenses"]] == sorted(
            item["member"] for item in entry["licenses"]
        )

    pandoc = bundles[IMPLEMENTATION_PANDOC]
    assert pandoc["formula"] == FORMULA_PANDOC
    assert pandoc["namespace"] == "pyxsd.official"
    assert pandoc["manifest_revision"] == "2026-12-13"
    assert set(pandoc["records"]) >= PANDOC_LISTED
    assert {item["resource_id"] for item in pandoc["resources"]} == {PANDOC_RESOURCE}
    (pandoc_resource,) = pandoc["resources"]
    assert pandoc_resource["source_url"] == PANDOC_COMPONENT_URL
    assert pandoc_resource["license"] == "GPL-2.0-or-later"
    assert pandoc_resource["archive_entry"] == PANDOC_GRAMMAR_ENTRY
    assert pandoc_resource["entry_sha256"] == PANDOC_GRAMMAR_SHA256
    assert pandoc_resource["size"] == PANDOC_COMPONENT_SIZE
    (pandoc_license,) = pandoc["licenses"]
    assert pandoc_license["resource_id"] == PANDOC_RESOURCE
    assert pandoc_license["license"] == "GPL-2.0-or-later"
    assert pandoc_license["member"].startswith("licenses/pandoc-xml-validation-rnc-")
    archive = local_component_archive()
    assert pandoc_resource["member"] == f"objects/{pandoc_resource['digest']}"
    wanted = {
        "bundle.json",
        "NOTICE",
        pandoc_license["member"],
        pandoc_resource["member"],
    }
    pandoc_members = _bundle_members(directory / pandoc["name"], wanted)
    assert set(pandoc_members) == wanted
    assert _hash_bytes(pandoc_members["NOTICE"]) == pandoc["notice"]["sha256"]
    assert len(pandoc_members["NOTICE"]) == pandoc["notice"]["size"]
    assert _hash_bytes(pandoc_members["bundle.json"]) == pandoc["bundle_json"]["sha256"]
    assert _hash_bytes(pandoc_members[pandoc_license["member"]]) == pandoc_license["sha256"]
    assert len(pandoc_members[pandoc_license["member"]]) == pandoc_license["size"]
    assert b"formula: catalog:pyxsd.official/formula/xhtml-docx@2" in pandoc_members["NOTICE"]
    assert b"GPL-2.0-or-later" in pandoc_members["NOTICE"]
    assert (
        b"catalog:pyxsd.official/resource/pandoc-xml-validation-rnc@2" in pandoc_members["NOTICE"]
    )
    assert PANDOC_COMPONENT_URL.encode() in pandoc_members["NOTICE"]
    assert b"GNU GENERAL PUBLIC LICENSE" in pandoc_members[pandoc_license["member"]]
    assert b"Version 2, June 1991" in pandoc_members[pandoc_license["member"]]
    assert pandoc_members[pandoc_resource["member"]] == archive
    with zipfile.ZipFile(io.BytesIO(pandoc_members[pandoc_resource["member"]])) as component:
        assert component.namelist() == ["COPYING", "NOTICE", "pandoc-xml-validation.rnc"]
        assert b"Modifications" in component.read("NOTICE")
        assert b"Massimiliano Farinella" in component.read("NOTICE")
        assert _hash_bytes(component.read(PANDOC_GRAMMAR_ENTRY)) == PANDOC_GRAMMAR_SHA256

    invoice_entries = {
        IMPLEMENTATION_INVOICE_REPORTLAB: INVOICE_SHARED_RESOURCES,
        IMPLEMENTATION_INVOICE_REPORTLAB_V2: INVOICE_SHARED_RESOURCES,
        IMPLEMENTATION_INVOICE_XHTML_V1: INVOICE_RESOURCES,
        IMPLEMENTATION_INVOICE_XHTML_V2: INVOICE_RESOURCES,
    }
    for implementation_id, expected_resources in invoice_entries.items():
        invoice = bundles[implementation_id]
        assert invoice["formula"] == FORMULA_INVOICE
        assert {item["resource_id"] for item in invoice["resources"]} == expected_resources
        for item in invoice["resources"]:
            record = catalog.get(item["resource_id"])
            assert record.url is not None and record.path is None
            assert item["source_url"] == record.url
        notice = _bundle_members(directory / invoice["name"], {"NOTICE"})["NOTICE"]
        assert b"catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15" in notice
        assert b"Apache-2.0" in notice
        assert b"OASIS copyright notice" in notice
        assert {item["resource_id"] for item in invoice["licenses"]} == {
            "catalog:pyxsd.official/resource/ubl-invoice-2.3-xsd@2021-06-15",
            "catalog:pyxsd.official/resource/xrechnung-ubl-validation@2.6.0",
        }
        wanted = {"bundle.json", "NOTICE", *(item["member"] for item in invoice["licenses"])}
        invoice_members = _bundle_members(directory / invoice["name"], wanted)
        assert set(invoice_members) == wanted
        for item in invoice["licenses"]:
            data = invoice_members[item["member"]]
            assert item["sha256"] == _hash_bytes(data)
            assert item["size"] == len(data)
            assert item["license"]
        assert _hash_bytes(invoice_members["NOTICE"]) == invoice["notice"]["sha256"]
        assert _hash_bytes(invoice_members["bundle.json"]) == invoice["bundle_json"]["sha256"]

    assert set(bundles[IMPLEMENTATION_INVOICE_XHTML_V1]["records"]) >= {
        IMPLEMENTATION_INVOICE_NESTED,
        "catalog:pyxsd.official/transform/ubl-invoice-xhtml@1",
        "catalog:pyxsd.official/transform/xhtml-resources@1",
        "catalog:pyxsd.official/transform/xhtml-pdf@1",
    }
    assert set(bundles[IMPLEMENTATION_INVOICE_XHTML_V2]["records"]) >= {
        "catalog:pyxsd.official/transform/ubl-invoice-xhtml@1",
        "catalog:pyxsd.official/transform/xhtml-resources@2",
        "catalog:pyxsd.official/transform/xhtml-pdf@2",
    }

    # Existing locks for the shipped formula resolve to the same exact closure.
    resolved = catalog.get(FORMULA_INVOICE)
    assert isinstance(resolved, FormulaRecord)
    for implementation_id in invoice_entries:
        entry = bundles[implementation_id]
        lock_document = json.loads(
            CatalogLock.create(
                catalog,
                resolved,
                implementation=implementation_id,
                extension_policy="off",
            ).to_json()
        )
        assert lock_document["implementation"] == implementation_id
        assert sorted(lock_document["resources"]) == [
            item["resource_id"] for item in entry["resources"]
        ]
        assert sorted(
            {lock_document["formula"], lock_document["implementation"], *lock_document["records"]}
        ) == sorted(entry["records"])
    assert resolved.provenance.distribution_version == "0.1.0"


def test_selected_implementation_bundles_match_locks_and_exclude_alternatives(
    release_assets, tmp_path
):
    directory = release_assets.directory
    document = release_assets.document
    catalog = Catalog.discover()
    bundles = document["assets"]["bundles"]
    invoice = catalog.get(FORMULA_INVOICE)
    assert isinstance(invoice, FormulaRecord)
    assert FORMULA_XHTML not in {entry["formula"] for entry in bundles.values()}

    reportlab_id = IMPLEMENTATION_INVOICE_REPORTLAB
    reportlab_entry = bundles[reportlab_id]
    assert reportlab_entry["resources"]
    assert {item["resource_id"] for item in reportlab_entry["resources"]} == (
        INVOICE_SHARED_RESOURCES
    )
    assert XSL_RESOURCE not in {item["resource_id"] for item in reportlab_entry["resources"]}
    assert CSS_RESOURCE not in {item["resource_id"] for item in reportlab_entry["resources"]}
    assert not (INVOICE_LISTED & set(reportlab_entry["records"]))
    reportlab_lock = CatalogLock.create(catalog, invoice, implementation=reportlab_id)
    assert reportlab_lock.verify(catalog) == ()
    reportlab_locked = json.loads(reportlab_lock.to_json())
    assert reportlab_locked["implementation"] == reportlab_id
    assert sorted(reportlab_locked["resources"]) == sorted(
        item["resource_id"] for item in reportlab_entry["resources"]
    )
    assert sorted(
        {
            reportlab_locked["formula"],
            reportlab_locked["implementation"],
            *reportlab_locked["records"],
        }
    ) == sorted(reportlab_entry["records"])

    excluded_members = {
        f"objects/{catalog.get(resource_id).sha256}" for resource_id in INVOICE_XHTML_ONLY_RESOURCES
    }
    reportlab_path = directory / reportlab_entry["name"]
    reportlab_members = set(_bundle_members(reportlab_path))
    assert excluded_members
    assert not (excluded_members & reportlab_members)
    assert reportlab_members == {
        "bundle.json",
        "NOTICE",
        *(item["member"] for item in reportlab_entry["licenses"]),
        *(item["member"] for item in reportlab_entry["resources"]),
    }

    for implementation_id in (
        IMPLEMENTATION_INVOICE_XHTML_V1,
        IMPLEMENTATION_INVOICE_XHTML_V2,
    ):
        entry = bundles[implementation_id]
        assert {item["resource_id"] for item in entry["resources"]} == INVOICE_RESOURCES
        assert {XSL_RESOURCE, CSS_RESOURCE, *INVOICE_SHARED_RESOURCES} <= {
            item["resource_id"] for item in entry["resources"]
        }
        lock = CatalogLock.create(catalog, invoice, implementation=implementation_id)
        assert lock.verify(catalog) == ()
        locked = json.loads(lock.to_json())
        assert locked["implementation"] == implementation_id
        assert sorted(locked["resources"]) == sorted(
            item["resource_id"] for item in entry["resources"]
        )
        assert sorted({locked["formula"], locked["implementation"], *locked["records"]}) == sorted(
            entry["records"]
        )
        members = set(_bundle_members(directory / entry["name"]))
        assert excluded_members <= members
        assert members == {
            "bundle.json",
            "NOTICE",
            *(item["member"] for item in entry["licenses"]),
            *(item["member"] for item in entry["resources"]),
        }

    expected_by_implementation = {
        reportlab_id: INVOICE_SHARED_RESOURCES,
        IMPLEMENTATION_INVOICE_REPORTLAB_V2: INVOICE_SHARED_RESOURCES,
        IMPLEMENTATION_INVOICE_XHTML_V1: INVOICE_RESOURCES,
        IMPLEMENTATION_INVOICE_XHTML_V2: INVOICE_RESOURCES,
    }
    for index, (implementation_id, expected_resources) in enumerate(
        expected_by_implementation.items()
    ):
        entry = bundles[implementation_id]
        store = VerifiedResourceStore(
            ResourceCache(tmp_path / f"fresh-{index}"),
            SMALL_LIMITS,
        )
        lock = CatalogLock.create(
            catalog, invoice, implementation=implementation_id, extension_policy="off"
        )
        report = import_bundle(directory / entry["name"], catalog=catalog, store=store, lock=lock)
        assert report.formula == FORMULA_INVOICE
        assert set(report.resources) == expected_resources
        assert set(report.imported) == expected_resources
        assert report.existing == ()
        for item in entry["resources"]:
            assert store.contains(catalog.get(item["resource_id"]))
        for resource_id in INVOICE_RESOURCES - expected_resources:
            assert not store.contains(catalog.get(resource_id))


def test_release_verification_and_strict_core_projection(release_assets, monkeypatch):
    directory = release_assets.directory
    document = release_assets.document
    result = release.verify_release_assets(directory, core_version="1.6.0")
    assert result["tag"] == "v0.1.0"
    assert result["core_range"] == ">=1.6.0,<1.7"
    assert result["bundles"] == sorted(document["assets"]["bundles"])
    assert result["assets"] == 1 + len(document["assets"]["bundles"])
    assert release.verify_release_assets(directory, core_version="1.6.8")["tag"] == "v0.1.0"
    for incompatible in ("1.5.0", "1.7.0"):
        with pytest.raises(ReleaseMetadataError, match=incompatible):
            release.verify_release_assets(directory, core_version=incompatible)

    core_index = json.loads(
        (directory / release.CORE_RELEASE_INDEX_NAME).read_bytes().decode("utf-8")
    )
    assert set(core_index) == {"version", "tag", "origin", "assets"}
    assert core_index["version"] == 1
    assert core_index["tag"] == "v0.1.0"
    assert core_index["origin"] == release.DEFAULT_ORIGIN
    assert release.core_release_index(document) == core_index
    assert (directory / release.CORE_RELEASE_INDEX_NAME).read_bytes() == release.canonical_json(
        core_index
    )
    assert set(core_index["assets"]) == {FORMULA_PANDOC, FORMULA_INVOICE}
    for entry in core_index["assets"].values():
        assert set(entry) == {"name", "sha256", "size"}
    default_invoice = core_index["assets"][FORMULA_INVOICE]
    reportlab = document["assets"]["bundles"][IMPLEMENTATION_INVOICE_REPORTLAB]
    assert default_invoice == {
        "name": reportlab["name"],
        "sha256": reportlab["sha256"],
        "size": reportlab["size"],
    }
    assert (
        default_invoice["name"]
        != document["assets"]["bundles"][IMPLEMENTATION_INVOICE_XHTML_V1]["name"]
    )
    assert (
        default_invoice["sha256"]
        != document["assets"]["bundles"][IMPLEMENTATION_INVOICE_XHTML_V1]["sha256"]
    )
    assert (
        default_invoice["name"]
        != document["assets"]["bundles"][IMPLEMENTATION_INVOICE_XHTML_V2]["name"]
    )
    default_pandoc = core_index["assets"][FORMULA_PANDOC]
    pandoc = document["assets"]["bundles"][IMPLEMENTATION_PANDOC]
    assert default_pandoc == {
        "name": pandoc["name"],
        "sha256": pandoc["sha256"],
        "size": pandoc["size"],
    }

    class FakeTree:
        def __init__(self, data: bytes):
            self.data = data

        def joinpath(self, name):
            return self

        def is_file(self):
            return True

        def open(self, mode):
            assert mode == "rb"
            return io.BytesIO(self.data)

    catalog = Catalog.discover()
    formula = catalog.get(FORMULA_PANDOC)
    assert isinstance(formula, FormulaRecord)
    raw_core_index = (directory / release.CORE_RELEASE_INDEX_NAME).read_bytes()
    monkeypatch.setattr(importlib.resources, "files", lambda anchor: FakeTree(raw_core_index))
    loaded = load_release_index(formula)
    assert loaded is not None
    assert loaded.tag == "v0.1.0"
    assert loaded.origin == release.DEFAULT_ORIGIN
    assert set(loaded.assets) == {FORMULA_PANDOC, FORMULA_INVOICE}


def test_offline_bundle_import_preserves_identities_notices_and_licenses(
    release_assets,
):
    directory = release_assets.directory
    document = release_assets.document
    catalog = Catalog.discover()
    fresh = VerifiedResourceStore(ResourceCache(directory.parent / "import-cache"), SMALL_LIMITS)
    pandoc_entry = document["assets"]["bundles"][IMPLEMENTATION_PANDOC]
    pandoc_report = import_bundle(directory / pandoc_entry["name"], catalog=catalog, store=fresh)
    assert pandoc_report.formula == FORMULA_PANDOC
    assert set(pandoc_report.resources) == {PANDOC_RESOURCE}
    assert pandoc_report.imported == (PANDOC_RESOURCE,)
    assert pandoc_report.existing == ()
    assert "GPL-2.0-or-later" in pandoc_report.notice
    imported = catalog.get(PANDOC_RESOURCE)
    imported_view = fresh.cached(
        imported, provenance=imported.provenance, authorize=lambda _record, _origins: None
    )
    assert imported_view is not None
    assert imported_view.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert imported_view.digest == PANDOC_GRAMMAR_SHA256
    assert imported_view.source == PANDOC_COMPONENT_URL
    assert _hash_bytes(imported_view.read_bytes()) == PANDOC_GRAMMAR_SHA256
    assert imported_view.archive is not None
    assert b"Modifications" in imported_view.archive.read_member("NOTICE").read_bytes()
    assert (
        b"GNU GENERAL PUBLIC LICENSE" in imported_view.archive.read_member("COPYING").read_bytes()
    )

    invoice_entry = document["assets"]["bundles"][IMPLEMENTATION_INVOICE_REPORTLAB]
    invoice = catalog.get(FORMULA_INVOICE)
    assert isinstance(invoice, FormulaRecord)
    lock = CatalogLock.create(catalog, invoice, implementation=IMPLEMENTATION_INVOICE_REPORTLAB)
    second_cache = VerifiedResourceStore(
        ResourceCache(directory.parent / "import-invoice-cache"), SMALL_LIMITS
    )
    report = import_bundle(
        directory / invoice_entry["name"],
        catalog=catalog,
        store=second_cache,
        lock=lock,
    )
    assert report.formula == FORMULA_INVOICE
    assert set(report.resources) == INVOICE_SHARED_RESOURCES
    assert set(report.imported) == INVOICE_SHARED_RESOURCES
    assert report.existing == ()
    assert "Apache-2.0" in report.notice
    assert "OASIS copyright notice" in report.notice
    for item in invoice_entry["resources"]:
        record = catalog.get(item["resource_id"])
        assert record.url is not None and record.path is None
        assert second_cache.contains(record)
        view = second_cache.cached(
            record, provenance=record.provenance, authorize=lambda _record, _origins: None
        )
        assert view is not None
        if record.entry_sha256 is not None:
            assert view.digest == record.entry_sha256
        elif record.archive_entry is None:
            assert view.digest == record.sha256
            assert _hash_bytes(view.read_bytes()) == item["digest"]
        else:
            assert len(view.digest) == 64


# ---------------------------------------------------------------------------
# metadata schema validation branches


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


def _replace(old, new):
    def mutate(value):
        assert isinstance(value, str)
        return value.replace(old, new, 1)

    return mutate


def _at(path, transform):
    def mutate(document):
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = transform(target[path[-1]])

    return mutate


SYNTH_INVALID = [
    ("root-not-object", lambda d: d.clear() or None, None, "release index"),
    ("missing-key", _delete(["origin"]), None, "keys"),
    ("extra-key", _set(["surprise"], 1), None, "keys"),
    ("schema-bool", _set(["schema_version"], True), None, "schema version"),
    ("schema-three", _set(["schema_version"], 3), None, "schema version"),
    ("catalog-type", _set(["catalog"], []), None, "catalog"),
    ("catalog-key", _set(["catalog", "extra"], 1), None, "keys"),
    ("catalog-name", _set(["catalog", "name"], "other"), None, "catalog name"),
    (
        "tag-mismatch",
        lambda d: d["catalog"].update({"tag": "v0.2.0"}),
        None,
        "tag",
    ),
    (
        "tag-unsafe",
        lambda d: d["catalog"].update({"tag": "latest"}),
        None,
        "tag",
    ),
    ("origin-http", _set(["origin"], "http://example.invalid/releases"), None, "origin"),
    ("origin-query", _set(["origin"], "https://example.invalid/r?x=1"), None, "origin"),
    ("origin-userinfo", _set(["origin"], "https://u@example.invalid/r"), None, "origin"),
    ("origin-float-port", _set(["origin"], "https://example.invalid:99999/r"), None, "origin"),
    ("origin-blank", _set(["origin"], "  "), None, "origin"),
    ("compat-type", _set(["compatibility"], []), None, "compatibility"),
    ("compat-key", _set(["compatibility", "extra"], 1), None, "keys"),
    (
        "compat-core-range",
        _set(["compatibility", "core"], ">=1.5.0,<1.7"),
        None,
        "compatibility.core",
    ),
    (
        "compat-manifest-bool",
        _set(["compatibility", "manifest_versions"], [True, 2]),
        None,
        "manifest_versions",
    ),
    (
        "compat-manifest-wrong",
        _set(["compatibility", "manifest_versions"], [1]),
        None,
        "manifest_versions",
    ),
    (
        "compat-provider-wrong",
        _set(["compatibility", "provider_protocols"], ["2"]),
        None,
        "provider_protocols",
    ),
    ("legal-type", _set(["legal"], {}), None, "legal"),
    ("legal-member", _set(["legal", 0, "member"], "other"), None, "legal member"),
    ("legal-order", lambda d: d["legal"].reverse(), None, "legal"),
    ("legal-digest", _set(["legal", 0, "sha256"], "ABC"), None, "sha256"),
    ("legal-size", _set(["legal", 0, "size"], True), None, "size"),
    ("records-type", _set(["catalog_records"], "x"), None, "catalog record"),
    ("records-non-id", _set(["catalog_records", 0], "bogus"), None, "catalog record"),
    ("records-order", lambda d: d["catalog_records"].reverse(), None, "catalog_records"),
    (
        "records-duplicate",
        lambda d: d["catalog_records"].append(d["catalog_records"][0]),
        None,
        "catalog_records",
    ),
    ("resources-kind", _set(["catalog_resources", 0], SYNTH_FORMULA), None, "catalog_resources"),
    (
        "resources-outside",
        _set(["catalog_resources"], ["catalog:demo/resource/missing@1"]),
        None,
        "catalog_resources",
    ),
    ("assets-type", _set(["assets"], []), None, "assets"),
    ("assets-key", _set(["assets", "extra"], 1), None, "keys"),
    ("wheel-type", _set(["assets", "wheel"], []), None, "wheel"),
    ("wheel-kind", _set(["assets", "wheel", "kind"], "bundle"), None, "wheel"),
    ("wheel-name", _set(["assets", "wheel", "name"], "wrong.whl"), None, "wheel"),
    ("bundles-type", _set(["assets", "bundles"], []), None, "bundles"),
    (
        "bundles-non-implementation",
        _set(["assets", "bundles"], {SYNTH_RESOURCE: {}}),
        None,
        "implementation",
    ),
    ("bundle-type", _set(["assets", "bundles", SYNTH_IMPLEMENTATION], []), None, "bundle"),
    ("bundle-missing", _delete(["assets", "bundles", SYNTH_IMPLEMENTATION, "kind"]), None, "keys"),
    (
        "bundle-kind",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "kind"], "wheel"),
        None,
        "bundle",
    ),
    (
        "bundle-missing-implementation",
        _delete(["assets", "bundles", SYNTH_IMPLEMENTATION, "implementation"]),
        None,
        "keys",
    ),
    (
        "bundle-implementation-mismatch",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "implementation"], SYNTH_FORMULA),
        None,
        "implementation",
    ),
    (
        "bundle-implementation-outside",
        lambda d: d["assets"].update(
            {
                "bundles": {
                    "catalog:demo/implementation/missing@1": {
                        **d["assets"]["bundles"][SYNTH_IMPLEMENTATION],
                        "implementation": "catalog:demo/implementation/missing@1",
                        "name": "pyxsd_catalog-demo-1-missing-1-0.1.0.tar.zst",
                    }
                }
            }
        ),
        None,
        "implementation",
    ),
    (
        "bundle-formula",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "formula"], "catalog:demo/formula/other@1"
        ),
        None,
        "formula",
    ),
    (
        "bundle-name",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "name"], "wrong.tar.zst"),
        None,
        "bundle",
    ),
    (
        "bundle-namespace",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "namespace"], "other"),
        None,
        "namespace",
    ),
    (
        "bundle-revision",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "manifest_revision"], ""),
        None,
        "manifest_revision",
    ),
    (
        "bundle-records-order",
        lambda d: d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["records"].append(SYNTH_FORMULA),
        None,
        "records",
    ),
    (
        "bundle-records-outside",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "records"],
            ["catalog:demo/resource/missing@1"],
        ),
        None,
        "records",
    ),
    (
        "bundle-records-omit-formula",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "records"],
            sorted([SYNTH_IMPLEMENTATION, SYNTH_RESOURCE]),
        ),
        None,
        "omit its formula",
    ),
    (
        "bundle-records-omit-implementation",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "records"],
            sorted([SYNTH_FORMULA, SYNTH_RESOURCE]),
        ),
        None,
        "omit its selected implementation",
    ),
    (
        "bundle-resources-type",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources"], {}),
        None,
        "resources",
    ),
    (
        "bundle-resource-type",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0], []),
        None,
        "resource",
    ),
    (
        "bundle-resource-key",
        _delete(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "digest"]),
        None,
        "keys",
    ),
    (
        "bundle-resource-kind",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "resource_id"],
            SYNTH_FORMULA,
        ),
        None,
        "resource",
    ),
    (
        "bundle-resource-outside",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "resource_id"],
            "catalog:demo/resource/missing@1",
        ),
        None,
        "resource",
    ),
    (
        "bundle-resource-member",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "member"], "objects/other"
        ),
        None,
        "member",
    ),
    (
        "bundle-resource-digest",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "digest"], "z" * 64),
        None,
        "digest",
    ),
    (
        "bundle-resource-size",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "size"], -1),
        None,
        "size",
    ),
    (
        "bundle-resource-archive",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "archive_entry"], 3),
        None,
        "archive_entry",
    ),
    (
        "bundle-resource-entry",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "entry_sha256"], "short"),
        None,
        "entry_sha256",
    ),
    (
        "bundle-resource-entry-no-archive",
        lambda d: d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["resources"][0].update(
            {"archive_entry": None, "entry_sha256": "a" * 64}
        ),
        None,
        "entry_sha256",
    ),
    (
        "bundle-resource-license",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "license"], ""),
        None,
        "license",
    ),
    (
        "bundle-resource-url",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "resources", 0, "source_url"],
            "http://example.invalid/x",
        ),
        None,
        "source_url",
    ),
    (
        "bundle-licenses-type",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses"], {}),
        None,
        "licenses",
    ),
    (
        "bundle-license-type",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0], []),
        None,
        "license",
    ),
    (
        "bundle-license-key",
        _delete(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0, "member"]),
        None,
        "keys",
    ),
    (
        "bundle-license-resource",
        _set(
            ["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0, "resource_id"],
            "catalog:demo/resource/missing@1",
        ),
        None,
        "license",
    ),
    (
        "bundle-license-member",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0, "member"], "other"),
        None,
        "license member",
    ),
    (
        "bundle-license-digest",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0, "sha256"], "="),
        None,
        "sha256",
    ),
    (
        "bundle-license-blank",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "licenses", 0, "license"], ""),
        None,
        "license expression",
    ),
    (
        "bundle-licenses-duplicate",
        lambda d: d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["licenses"].append(
            copy.deepcopy(d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["licenses"][0])
        ),
        None,
        "licenses",
    ),
    (
        "bundles-unsorted",
        lambda d: d["assets"]["bundles"].update(
            {
                "catalog:demo/implementation/aaa@1": copy.deepcopy(
                    d["assets"]["bundles"][SYNTH_IMPLEMENTATION]
                )
            }
        ),
        None,
        "bundles",
    ),
    (
        "bundle-notice-type",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "notice"], []),
        None,
        "NOTICE",
    ),
    (
        "bundle-notice-key",
        _delete(["assets", "bundles", SYNTH_IMPLEMENTATION, "notice", "size"]),
        None,
        "keys",
    ),
    (
        "bundle-notice-member",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "notice", "member"], "OTHER"),
        None,
        "NOTICE",
    ),
    (
        "bundle-json-member",
        _set(["assets", "bundles", SYNTH_IMPLEMENTATION, "bundle_json", "member"], "OTHER"),
        None,
        "bundle.json",
    ),
    (
        "bundle-resources-duplicate",
        lambda d: d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["resources"].append(
            copy.deepcopy(d["assets"]["bundles"][SYNTH_IMPLEMENTATION]["resources"][0])
        ),
        None,
        "resources",
    ),
]


@pytest.mark.parametrize(
    ("name", "mutator", "_unused", "message"),
    SYNTH_INVALID,
    ids=[case[0] for case in SYNTH_INVALID],
)
def test_release_index_rejects_malformed_metadata(
    synthetic_release, name, mutator, _unused, message
):
    _directory, document = _valid_synthetic(synthetic_release)
    mutator(document)
    with pytest.raises(ReleaseMetadataError, match=message):
        release.validate_release_index(document)


def test_rich_release_schema_is_version_two_and_core_projection_stays_version_one(
    synthetic_release,
):
    assert release.RELEASE_SCHEMA_VERSION == 2
    _directory, document = synthetic_release
    assert document["schema_version"] == 2
    core = release.core_release_index(document)
    assert core["version"] == 1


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
    directory, _document = synthetic_release
    result = release.verify_release_assets(directory, core_version="1.6.0")
    assert result["assets"] == 2


def test_verify_rejects_corrupted_asset_directory(synthetic_release):
    directory, _document = synthetic_release
    payload = directory / SYNTH_SELECTED_BUNDLE_NAME
    payload.write_bytes(b"tampered")
    with pytest.raises(ReleaseMetadataError, match="SHA-256"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_missing_and_extra_files(synthetic_release):
    directory, _document = synthetic_release
    (directory / SYNTH_SELECTED_BUNDLE_NAME).unlink()
    with pytest.raises(ReleaseMetadataError, match="missing"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_unlisted_extra_file(synthetic_release):
    directory, _document = synthetic_release
    (directory / "extra.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(ReleaseMetadataError, match="SHA256SUMS"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_malformed_checksum_manifest(synthetic_release):
    directory, _document = synthetic_release
    (directory / release.CHECKSUMS_NAME).write_text("bad\n", encoding="utf-8")
    with pytest.raises(ReleaseMetadataError, match="SHA256SUMS"):
        release.verify_release_assets(directory, core_version="1.6.0")


def test_verify_rejects_wheel_with_embedded_release_non_python_or_legal(
    synthetic_release, tmp_path
):
    def rewrite_wheel(directory, document, change):
        wheel_path = directory / SYNTH_WHEEL_NAME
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
        lambda members: members.update({"pyxsd_catalog/manifests/release.json": b"{}\n"}),
    )
    with pytest.raises(ReleaseMetadataError, match="embed"):
        release.verify_release_assets(directory, core_version="1.6.0")

    directory2, document2 = _create_synthetic_release(tmp_path / "release-package")
    rewrite_wheel(
        directory2,
        document2,
        lambda members: members.update({"pyxsd_catalog/payload.bin": b"not python or toml"}),
    )
    with pytest.raises(ReleaseMetadataError, match="Python or TOML"):
        release.verify_release_assets(directory2, core_version="1.6.0")

    directory3, document3 = _create_synthetic_release(tmp_path / "release-legal")
    rewrite_wheel(
        directory3,
        document3,
        lambda members: members.pop("pyxsd_catalog-0.1.0.dist-info/licenses/NOTICE"),
    )
    with pytest.raises(ReleaseMetadataError, match="legal"):
        release.verify_release_assets(directory3, core_version="1.6.0")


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
    with pytest.raises(ReleaseMetadataError, match=r"missing release-index\.json"):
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
    wheel_path = directory3 / SYNTH_WHEEL_NAME
    with zipfile.ZipFile(wheel_path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    notice = "pyxsd_catalog-0.1.0.dist-info/licenses/NOTICE"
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
# mismatches fail before cache publication


class FakeTree:
    def __init__(self, data: bytes):
        self.data = data

    def joinpath(self, name):
        return self

    def is_file(self):
        return True

    def open(self, mode):
        assert mode == "rb"
        return io.BytesIO(self.data)


class StaticPolicy:
    def __init__(self, final_url: str, content: bytes):
        self.final_url = final_url
        self.content = content
        self.reads: list[tuple[str, str | None, str]] = []

    def read(self, source, *, base, purpose):
        self.reads.append((source, base, purpose))
        return ResourceData(self.final_url, self.content)

    def parse(self, data, context):
        raise AssertionError("install must not parse")


def _cache_files(root: Path) -> set[str]:
    result = set()
    for path in root.rglob("*"):
        if path.is_file():
            result.add(str(path.relative_to(root)))
    return result


@pytest.mark.parametrize(
    ("case", "expected", "reads"),
    [
        ("tag", "does not match", 0),
        ("missing-asset", "has no asset", 0),
        ("digest", "SHA-256", 1),
        ("size", "expected", 1),
    ],
)
def test_core_install_rejects_mismatches_before_cache_publication(
    release_assets, monkeypatch, tmp_path, case, expected, reads
):
    directory = release_assets.directory
    document = release_assets.document
    formula_id = FORMULA_PANDOC
    asset = document["assets"]["bundles"][IMPLEMENTATION_PANDOC]
    bundle_bytes = (directory / asset["name"]).read_bytes()
    core_index = release.core_release_index(document)
    if case == "tag":
        core_index["tag"] = "v9.9.9"
    elif case == "missing-asset":
        core_index["assets"] = {}
    elif case == "digest":
        core_index["assets"][formula_id]["sha256"] = "0" * 64
    elif case == "size":
        core_index["assets"][formula_id]["size"] += 1
    raw = release.canonical_json(core_index)
    catalog = Catalog.discover()
    formula = catalog.get(formula_id)
    assert isinstance(formula, FormulaRecord)
    resolved = resolve_formula(catalog, formula)
    monkeypatch.setattr(importlib.resources, "files", lambda anchor: FakeTree(raw))
    cache_root = tmp_path / "cache"
    store = VerifiedResourceStore(ResourceCache(cache_root), SMALL_LIMITS)
    final_url = f"{document['origin'].rstrip('/')}/{core_index['tag']}/{asset['name']}"
    underlying = StaticPolicy(final_url, bundle_bytes)
    policy = CatalogResourcePolicy(catalog, underlying, store=store, fetch_mode=FetchMode.ON_DEMAND)
    before = _cache_files(cache_root)
    with pytest.raises(BundleError, match=expected):
        install_bundle(resolved, catalog=catalog, store=store, policy=policy)
    assert len(underlying.reads) == reads
    assert _cache_files(cache_root) == before
    assert not list((cache_root / "objects" / "sha256").iterdir())


# ---------------------------------------------------------------------------
# workflow, docs, and package integration


def test_release_workflow_is_manual_read_only_and_dry_run_default():
    path = ROOT / ".github" / "workflows" / "release.yml"
    assert path.is_file()
    workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean"
    assert inputs["dry_run"]["default"] == "true"
    assert inputs["core_wheel_url"]["required"] == "true"
    assert inputs["core_wheel_sha256"]["required"] == "true"
    assert workflow["permissions"] == {"contents": "read"}
    for job in workflow["jobs"].values():
        assert "continue-on-error" not in job
        run = "\n".join(step.get("run", "") for step in job["steps"])
        assert "build_release_assets.py build" in run
        assert run.count("build_release_assets.py build") >= 2
        assert "build_release_assets.py verify" in run
        for step in job["steps"]:
            assert "continue-on-error" not in step
            action = step.get("uses", "")
            step_run = step.get("run", "")
            assert not any(word in action for word in ("publish", "upload", "release", "deploy"))
            assert not any(
                command in step_run
                for command in (
                    "uv publish",
                    "twine upload",
                    "git tag",
                    "git push",
                    "gh release",
                    "../pyxsd",
                )
            )
            if action.startswith("actions/checkout@"):
                assert not {"repository", "path"} & step.get("with", {}).keys()
                assert step["with"]["persist-credentials"] == "false"


def test_release_docs_and_changelog_describe_compatibility_and_gate():
    docs = (ROOT / "docs" / "releasing.md").read_text(encoding="utf-8")
    for phrase in (
        ">=1.6.0,<1.7",
        "1.5.0",
        "release-index.json",
        "release.json",
        "SHA256SUMS",
        "dry-run",
        "authorization",
        "redirect",
        "build_release_assets.py build",
        "build_release_assets.py verify",
        "selected implementation",
        "standalone",
        "default",
        "alternative",
        "NOTICE",
    ):
        assert phrase.lower() in docs.lower(), phrase
    assert "wheel retains the package `NOTICE`, `LICENSE`, and `licenses/` files" not in docs
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "release" in changelog.lower()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/releasing.md" in readme
