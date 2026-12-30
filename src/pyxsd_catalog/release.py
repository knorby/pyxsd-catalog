"""Catalog-owned release metadata, compatibility ranges, and asset verification.

This module describes the catalog's rich release manifest schema without requiring
core APIs beyond the strict version-1 ``release.json`` projection that pyxsd
already reads. Only asset verification needs the Zstandard bundle codec;
metadata validation has no optional dependencies.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import operator
import re
import stat
import sys
import tarfile
import tomllib
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit

__all__ = [
    "CHECKSUMS_NAME",
    "CORE_RELEASE_INDEX_NAME",
    "CORE_XSLT_PROVIDER",
    "DEFAULT_ORIGIN",
    "DISTRIBUTION",
    "LEGAL_MEMBERS",
    "MANIFEST_VERSIONS",
    "PROVIDER_PROTOCOLS",
    "RELEASE_INDEX_NAME",
    "RELEASE_SCHEMA_VERSION",
    "SUPPORTED_CORE_RANGE",
    "ReleaseMetadataError",
    "canonical_json",
    "core_release_index",
    "core_version_compatible",
    "load_release_document",
    "release_asset_name",
    "validate_release_index",
    "verify_release_assets",
    "wheel_asset_name",
]

RELEASE_SCHEMA_VERSION = 3
DISTRIBUTION = "pyxsd-catalog"
SUPPORTED_CORE_RANGE = ">=1.6,<2"
MANIFEST_VERSIONS = (1,)
PROVIDER_PROTOCOLS = ("1",)
DEFAULT_ORIGIN = "https://github.com/knorby/pyxsd-catalog/releases/download"
RELEASE_INDEX_NAME = "release-manifest.json"
CORE_RELEASE_INDEX_NAME = "release.json"
CORE_XSLT_PROVIDER = "catalog:pyxsd/provider/xslt@1"
CHECKSUMS_NAME = "SHA256SUMS"
LEGAL_MEMBERS = (
    "LICENSE",
    "NOTICE",
)

_TOKEN = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_CATALOG_ID = re.compile(
    rf"^catalog:(?P<namespace>{_TOKEN})/"
    rf"(?P<kind>resource|schema|format|profile|transform|provider|formula|requirement)/"
    rf"(?P<name>{_TOKEN})@(?P<revision>{_TOKEN})$"
)
_ROUTE_ID = re.compile(r"^formula-route-(?P<digest>[0-9a-f]{64})$")
_TOKEN_PATTERN = re.compile(rf"^{_TOKEN}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TAG = re.compile(r"^[A-Za-z0-9._-]+$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_RANGE_VERSION = re.compile(r"^\d+(?:\.\d+){0,2}$")
_SPECIFIER = re.compile(r"^(?P<op>>=|<=|==|>|<)(?P<version>\d+(?:\.\d+){0,2})$")
_LICENSE_MEMBER = re.compile(r"^licenses/[A-Za-z0-9][A-Za-z0-9._-]*$")
_CHECKSUM_LINE = re.compile(r"^([0-9a-f]{64})  ([A-Za-z0-9._-]+)$")
_OPERATORS: dict[str, Callable[[tuple[int, ...], tuple[int, ...]], bool]] = {
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
    ">": operator.gt,
    "<": operator.lt,
}
_TOP_KEYS = frozenset(
    {
        "schema_version",
        "catalog",
        "origin",
        "compatibility",
        "legal",
        "catalog_records",
        "catalog_resources",
        "assets",
    }
)
_BUNDLE_KEYS = frozenset(
    {
        "kind",
        "formula",
        "route",
        "transforms",
        "name",
        "sha256",
        "size",
        "namespace",
        "manifest_revision",
        "records",
        "core_providers",
        "resources",
        "licenses",
        "notice",
        "bundle_json",
    }
)
_RESOURCE_KEYS = frozenset(
    {
        "resource_id",
        "member",
        "digest",
        "size",
        "archive_entry",
        "entry_sha256",
        "license",
        "source_url",
    }
)
_LICENSE_KEYS = frozenset({"resource_id", "member", "license", "sha256", "size"})
_MEMBER_KEYS = frozenset({"member", "sha256", "size"})
_PACKAGE_PREFIX = "pyxsd_catalog/"
_PATH_COMPONENT = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
_MEMBER_PATH = rf"{_PATH_COMPONENT}(?:/{_PATH_COMPONENT})*"
_WHEEL_PATH = re.compile(_MEMBER_PATH)
_PACKAGE_ASSET = re.compile(rf"pyxsd_catalog/{_TOKEN}/assets/{_MEMBER_PATH}")
_FAMILY_NOTICE = re.compile(rf"pyxsd_catalog/{_TOKEN}/SOURCES\.md")
_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*")
_PACKAGE_ASSET_KEYS = _MEMBER_KEYS | {"resource_id", "media_type", "license"}
_WHEEL_METADATA = ("METADATA", "WHEEL", "entry_points.txt", "RECORD")
_MAX_WHEEL_MEMBERS = 4096
_MAX_WHEEL_CONTENT_BYTES = 128 * 1024 * 1024
_MAX_WHEEL_METADATA_BYTES = 1024 * 1024
_MAX_BUNDLE_INDEX_BYTES = 1024 * 1024


class ReleaseMetadataError(ValueError):
    """Release metadata or a release asset directory violates the contract."""


def _fail(message: str) -> NoReturn:
    raise ReleaseMetadataError(message)


def _dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{label} must be a JSON object")
    return value


def _keys(value: dict[str, Any], expected: frozenset[str], label: str) -> None:
    if set(value) != expected:
        _fail(f"{label} keys {sorted(value)} do not match required keys {sorted(expected)}")


def _list(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        _fail(f"{label} must be an array")
    return value


def _version(value: object, label: str = "version") -> str:
    if not isinstance(value, str) or _VERSION.fullmatch(value) is None:
        _fail(f"{label} must be a three-part numeric version")
    return value


def _version_tuple(value: str) -> tuple[int, int, int]:
    parts = [int(part) for part in value.split(".")]
    parts.extend([0] * (3 - len(parts)))
    return (parts[0], parts[1], parts[2])


def _parse_specifier(specifier: object) -> list[tuple[str, tuple[int, int, int]]]:
    if not isinstance(specifier, str) or not specifier or " " in specifier:
        _fail("core compatibility range must be a comma-separated version range")
    clauses: list[tuple[str, tuple[int, int, int]]] = []
    for part in specifier.split(","):
        match = _SPECIFIER.fullmatch(part)
        if match is None:
            _fail("core compatibility range contains an invalid clause")
        clauses.append((match["op"], _version_tuple(match["version"])))
    return clauses


def core_version_compatible(version: str, specifier: str = SUPPORTED_CORE_RANGE) -> bool:
    """Return whether a three-part core version lies inside a comma-separated range.

    Supported clauses are ``>=``, ``>``, ``<=``, ``<``, and ``==`` against
    one- to three-part numeric versions. Malformed versions or ranges raise
    :class:`ReleaseMetadataError`.
    """

    target = _version_tuple(_version(version, "core version"))
    clauses = _parse_specifier(specifier)
    return all(_OPERATORS[op](target, bound) for op, bound in clauses)


def _catalog_id(value: object, label: str, *, kind: str | None = None) -> re.Match[str]:
    if not isinstance(value, str):
        _fail(f"{label} must be a canonical catalog ID")
    match = _CATALOG_ID.fullmatch(value)
    if match is None:
        _fail(f"{label} {value!r} is not a canonical catalog ID")
    if kind is not None and match["kind"] != kind:
        _fail(f"{label} {value!r} is not a canonical {kind}")
    return match


def _route_id(value: object, label: str) -> str:
    if not isinstance(value, str) or _ROUTE_ID.fullmatch(value) is None:
        _fail(f"{label} must be a canonical formula route ID")
    return value


def wheel_asset_name(version: str) -> str:
    """Return the deterministic wheel filename for one catalog version."""

    checked = _version(version)
    return f"pyxsd_catalog-{checked}-py3-none-any.whl"


def release_asset_name(formula_id: str, version: str, route_id: str | None = None) -> str:
    """Return the deterministic formula or selected-route bundle filename.

    Omitting ``route_id`` returns the formula-only default filename. Supplying
    one includes a short route digest so alternative discovered routes for one
    formula have distinct deterministic names.
    """

    checked = _version(version)
    match = _catalog_id(formula_id, "formula", kind="formula")
    suffix = ""
    if route_id is not None:
        route = _ROUTE_ID.fullmatch(_route_id(route_id, "route"))
        assert route is not None
        suffix = f"{route['digest'][:12]}-"
    return f"pyxsd_catalog-{match['name']}-{match['revision']}-{suffix}{checked}.tar.zst"


def _digest(value: object, label: str) -> str:
    if not isinstance(value, str) or _DIGEST.fullmatch(value) is None:
        _fail(f"{label} must be 64 lowercase hexadecimal digits")
    return value


def _size(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        _fail(f"{label} must be a non-negative integer")
    return value


def _origin(value: object, label: str = "release origin") -> str:
    message = f"{label} must be nonblank HTTPS URL without credentials, query, or fragment"
    if not isinstance(value, str) or not value.strip():
        _fail(message)
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        _fail(message)
    if (
        parts.scheme.lower() != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(character.isspace() for character in value)
    ):
        _fail(message)
    return value


def _tag(value: object) -> str:
    if (
        not isinstance(value, str)
        or _TAG.fullmatch(value) is None
        or ".." in value
        or value == "latest"
    ):
        _fail("catalog tag must be a safe token and must not be 'latest'")
    return value


def _id_list(
    value: object,
    label: str,
    *,
    sort_label: str,
    required_kind: str | None = None,
) -> list[str]:
    items = _list(value, label)
    result: list[str] = []
    for item in items:
        _catalog_id(item, label, kind=required_kind)
        result.append(item)
    if result != sorted(result) or len(set(result)) != len(result):
        _fail(f"{sort_label} must be sorted and unique canonical IDs")
    return result


def _ordered_ids(value: object, label: str, *, required_kind: str | None = None) -> list[str]:
    items = _list(value, label)
    if not items:
        _fail(f"{label} must not be empty")
    result: list[str] = []
    for item in items:
        _catalog_id(item, label, kind=required_kind)
        result.append(item)
    if len(set(result)) != len(result):
        _fail(f"{label} must be unique canonical IDs")
    return result


def _validate_legal(value: object) -> None:
    entries = _list(value, "legal")
    members: list[str] = []
    for entry in entries:
        item = _dict(entry, "legal entry")
        _keys(item, _MEMBER_KEYS, "legal entry")
        member = item["member"]
        if not isinstance(member, str) or member not in LEGAL_MEMBERS:
            _fail(f"legal member {member!r} is not an allowed release legal file")
        _digest(item["sha256"], "legal sha256")
        _size(item["size"], "legal size")
        members.append(member)
    if members != sorted(LEGAL_MEMBERS):
        _fail("legal entries must list every legal member once in sorted order")


def _package_asset(item: dict[str, Any]) -> str:
    _keys(item, _PACKAGE_ASSET_KEYS, "package asset")
    member = item["member"]
    if not isinstance(member, str) or _PACKAGE_ASSET.fullmatch(member) is None:
        _fail(f"invalid package asset path {member!r}: expected <family>/assets/<path>")
    _catalog_id(item["resource_id"], "package asset resource", kind="resource")
    _digest(item["sha256"], f"package asset {member} digest")
    if _size(item["size"], f"package asset {member} size") > _MAX_WHEEL_CONTENT_BYTES:
        _fail(f"package asset {member} exceeds the size limit")
    media_type = item["media_type"]
    if not isinstance(media_type, str) or _MEDIA_TYPE.fullmatch(media_type) is None:
        _fail(f"package asset {member} media_type must be a canonical MIME type")
    license_value = item["license"]
    if not isinstance(license_value, str) or not license_value.strip():
        _fail(f"package asset {member} requires a nonblank license")
    return member


def _validate_wheel_contents(wheel: dict[str, Any], resources: set[str]) -> None:
    assets = _list(wheel["package_assets"], "wheel package_assets")
    notices = _list(wheel["family_notices"], "wheel family_notices")
    if len(assets) + len(notices) > _MAX_WHEEL_MEMBERS:
        _fail("too many wheel package assets and family notices")
    paths = []
    identities = []
    for entry in assets:
        item = _dict(entry, "package asset")
        paths.append(_package_asset(item))
        identity = item["resource_id"]
        if identity not in resources:
            _fail(f"package asset resource {identity} is not in catalog_resources")
        identities.append(identity)
    if paths != sorted(set(paths)) or len(identities) != len(set(identities)):
        _fail("wheel package assets must have sorted unique paths and resource identities")
    paths = []
    for entry in notices:
        item = _dict(entry, "family notice")
        _keys(item, _MEMBER_KEYS, "family notice")
        member = item["member"]
        if not isinstance(member, str) or _FAMILY_NOTICE.fullmatch(member) is None:
            _fail(f"invalid family notice path {member!r}")
        paths.append(member)
        _digest(item["sha256"], "family notice digest")
        if _size(item["size"], "family notice size") > _MAX_WHEEL_METADATA_BYTES:
            _fail(f"family notice {member} exceeds the size limit")
    if paths != sorted(set(paths)):
        _fail("wheel family notices must have sorted unique paths")


def _read_package_assets(manifest: str, raw: bytes, assets: dict[str, dict[str, Any]]) -> None:
    try:
        document = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseMetadataError(f"invalid package manifest {manifest}") from exc
    resources = _dict(document.get("resources", {}), f"{manifest} resources")
    for name, value in resources.items():
        item = _dict(value, f"{manifest} resource {name}")
        if "path" not in item:
            continue
        path = item["path"]
        namespace, revision = document.get("namespace"), item.get("revision")
        if not isinstance(namespace, str) or not isinstance(revision, str):
            _fail(f"invalid package asset resource identity in {manifest}: {name!r}")
        entry = {
            "member": _PACKAGE_PREFIX + path if isinstance(path, str) else path,
            "resource_id": f"catalog:{namespace}/resource/{name}@{revision}",
            "sha256": item.get("sha256"),
            "size": item.get("byte_size"),
            "media_type": item.get("media_type"),
            "license": item.get("license"),
        }
        member = _package_asset(entry)
        if member in assets:
            _fail(f"duplicate package asset declaration for {member}")
        assets[member] = entry


def _package_contents(
    members: Mapping[str, int], read: Callable[[str], bytes]
) -> dict[str, list[dict[str, Any]]]:
    """Collect and verify the package's declarations and attributed members."""
    if len(members) > _MAX_WHEEL_MEMBERS or sum(members.values()) > _MAX_WHEEL_CONTENT_BYTES:
        _fail("wheel package exceeds the member or byte limit")
    assets: dict[str, dict[str, Any]] = {}
    notices = {}
    families = set()
    payloads = set()
    for member, size in sorted(members.items()):
        if _WHEEL_PATH.fullmatch(member) is None:
            _fail(f"invalid wheel member path {member!r}")
        parts = member.split("/")
        if member in ("pyxsd_catalog/release.json", "pyxsd_catalog/release-manifest.json"):
            _fail(f"wheel must not embed {member}")
        if _FAMILY_NOTICE.fullmatch(member):
            if size > _MAX_WHEEL_METADATA_BYTES:
                _fail(f"family notice {member} exceeds the size limit")
            data = read(member)
            if not data.strip():
                _fail(f"family notice {member} is empty")
            if len(data) != size:
                _fail(f"family notice {member} size does not match its member header")
            notices[member] = {
                "member": member,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": size,
            }
        elif "assets" not in parts[:-1] and member.endswith(".py"):
            continue
        elif "assets" not in parts[:-1] and "manifests" in parts[:-1] and member.endswith(".toml"):
            if size > _MAX_WHEEL_METADATA_BYTES:
                _fail(f"package manifest {member} exceeds the size limit")
            _read_package_assets(member, read(member), assets)
            families.add(parts[1])
        else:
            payloads.add(member)
    for member, entry in sorted(assets.items()):
        if member not in payloads:
            _fail(f"declared package asset {member} is missing")
        if members[member] != entry["size"]:
            _fail(f"package asset {member} size does not match its declaration")
        data = read(member)
        if len(data) != entry["size"]:
            _fail(f"package asset {member} size does not match its member header")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            _fail(f"package asset {member} digest does not match its declaration")
        family = member.split("/")[1]
        notice = f"{_PACKAGE_PREFIX}{family}/SOURCES.md"
        if notice not in notices:
            _fail(f"package asset {member} is missing its family notice {notice}")
    if undeclared := sorted(payloads - assets.keys()):
        _fail(f"undeclared wheel package payload(s): {', '.join(undeclared)}")
    if orphaned := sorted(name for name in notices if name.split("/")[1] not in families):
        _fail(f"family notices without owning manifests: {', '.join(orphaned)}")
    return {
        "package_assets": [assets[member] for member in sorted(assets)],
        "family_notices": list(notices.values()),
    }


def _wheel_contents(
    archive: zipfile.ZipFile, version: str, legal: list[dict[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    prefix = f"pyxsd_catalog-{version}.dist-info/"
    permitted = {prefix + name for name in _WHEEL_METADATA}
    permitted.update(prefix + "licenses/" + name for name in LEGAL_MEMBERS)
    members: dict[str, int] = {}
    for info in archive.infolist():
        name = info.orig_filename
        if _WHEEL_PATH.fullmatch(name) is None:
            _fail(f"invalid wheel member path {name!r}")
        if name in members:
            _fail(f"duplicate wheel member {name}")
        if stat.S_ISLNK(info.external_attr >> 16):
            _fail(f"wheel member {name} is a symlink")
        if not name.startswith(_PACKAGE_PREFIX) and name not in permitted:
            _fail(f"undeclared wheel member {name}")
        members[name] = info.file_size
    if len(members) > _MAX_WHEEL_MEMBERS or sum(members.values()) > _MAX_WHEEL_CONTENT_BYTES:
        _fail("wheel exceeds the member or byte limit")
    for entry in legal:
        member = prefix + "licenses/" + entry["member"]
        if member not in members:
            _fail(f"wheel is missing legal file {entry['member']}")
        if members[member] != entry["size"]:
            _fail(f"wheel legal file {entry['member']} size does not match release metadata")
        data = archive.read(member)
        if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            _fail(f"wheel legal file {entry['member']} does not match release metadata")
    return _package_contents(
        {name: size for name, size in members.items() if name.startswith(_PACKAGE_PREFIX)},
        archive.read,
    )


def _validate_bundle_resources(value: object, route: str, catalog_resources: set[str]) -> set[str]:
    entries = _list(value, f"bundle {route} resources")
    ids: list[str] = []
    for entry in entries:
        item = _dict(entry, f"bundle {route} resource")
        _keys(item, _RESOURCE_KEYS, f"bundle {route} resource")
        _catalog_id(item["resource_id"], "resource", kind="resource")
        if item["resource_id"] not in catalog_resources:
            _fail(f"bundle {route} resource {item['resource_id']} is not in catalog_resources")
        digest = _digest(item["digest"], "resource digest")
        if item["member"] != f"objects/{digest}":
            _fail(f"bundle {route} resource {item['resource_id']} member must be objects/<digest>")
        _size(item["size"], "resource size")
        archive_entry = item["archive_entry"]
        if archive_entry is not None and (
            not isinstance(archive_entry, str) or not archive_entry.strip()
        ):
            _fail(f"bundle {route} resource archive_entry must be a nonblank string or null")
        entry_sha256 = item["entry_sha256"]
        if entry_sha256 is not None:
            _digest(entry_sha256, "resource entry_sha256")
            if item["archive_entry"] is None:
                _fail(f"bundle {route} resource entry_sha256 requires archive_entry")
        license_value = item["license"]
        if license_value is not None and (
            not isinstance(license_value, str) or not license_value.strip()
        ):
            _fail(f"bundle {route} resource license must be a nonblank string or null")
        source_url = item["source_url"]
        if source_url is not None:
            _origin(source_url, "resource source_url")
        ids.append(item["resource_id"])
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        _fail(f"bundle {route} resources must be sorted and unique")
    return set(ids)


def _validate_bundle_licenses(value: object, route: str, resource_ids: set[str]) -> None:
    entries = _list(value, f"bundle {route} licenses")
    keys: list[tuple[str, str]] = []
    for entry in entries:
        item = _dict(entry, f"bundle {route} license")
        _keys(item, _LICENSE_KEYS, f"bundle {route} license")
        resource_id = item["resource_id"]
        if not isinstance(resource_id, str) or resource_id not in resource_ids:
            _fail(f"bundle {route} license names undeclared resource {resource_id!r}")
        member = item["member"]
        if not isinstance(member, str) or _LICENSE_MEMBER.fullmatch(member) is None:
            _fail(f"bundle {route} license member {member!r} is not licenses/<name>")
        license_value = item["license"]
        if not isinstance(license_value, str) or not license_value.strip():
            _fail(f"bundle {route} license expression must be a nonblank string")
        _digest(item["sha256"], "license sha256")
        _size(item["size"], "license size")
        keys.append((member, resource_id))
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        _fail(f"bundle {route} licenses must be sorted and unique")


def _validate_bundle_member(value: object, member: str, label: str) -> None:
    item = _dict(value, label)
    _keys(item, _MEMBER_KEYS, label)
    if item["member"] != member:
        _fail(f"{label} member must be {member!r}")
    _digest(item["sha256"], f"{label} sha256")
    _size(item["size"], f"{label} size")


def _validate_bundle_asset(
    route: str,
    value: object,
    *,
    version: str,
    catalog_records: set[str],
    catalog_resources: set[str],
) -> str:
    _route_id(route, "bundle route")
    item = _dict(value, f"bundle {route}")
    _keys(item, _BUNDLE_KEYS, f"bundle {route}")
    if item["kind"] != "bundle":
        _fail(f"bundle {route} kind must be 'bundle'")
    if item["route"] != route:
        _fail(f"bundle {route} route field {item['route']!r} does not match its key")
    formula = item["formula"]
    match = _catalog_id(formula, "bundle formula", kind="formula")
    if formula not in catalog_records:
        _fail(f"bundle {route} formula {formula!r} is not in catalog_records")
    transforms = _ordered_ids(item["transforms"], "bundle transform", required_kind="transform")
    for transform in transforms:
        if transform not in catalog_records:
            _fail(f"bundle {route} transform {transform} is not in catalog_records")
    if item["name"] != release_asset_name(formula, version, route):
        _fail(f"bundle {route} name is not the deterministic release asset name")
    _digest(item["sha256"], f"bundle {route} sha256")
    _size(item["size"], f"bundle {route} size")
    if item["namespace"] != match["namespace"]:
        _fail(f"bundle {route} namespace does not match its formula ID")
    revision = item["manifest_revision"]
    if not isinstance(revision, str) or _TOKEN_PATTERN.fullmatch(revision) is None:
        _fail(f"bundle {route} manifest_revision must be a nonblank identity token")
    records = _id_list(item["records"], "bundle record", sort_label="records")
    for record_id in records:
        if record_id not in catalog_records:
            _fail(f"bundle {route} record {record_id} is not in catalog_records")
    core_providers = _id_list(
        item["core_providers"],
        "core provider",
        sort_label="core_providers",
        required_kind="provider",
    )
    for provider in core_providers:
        if provider != CORE_XSLT_PROVIDER:
            _fail(f"bundle {route} references unsupported core provider {provider}")
    if formula not in records:
        _fail(f"bundle {route} records omit its formula {formula!r}")
    for transform in transforms:
        if transform not in records:
            _fail(f"bundle {route} records omit its transform {transform}")
    resource_ids = _validate_bundle_resources(item["resources"], route, catalog_resources)
    _validate_bundle_licenses(item["licenses"], route, resource_ids)
    _validate_bundle_member(item["notice"], "NOTICE", f"bundle {route} NOTICE")
    _validate_bundle_member(item["bundle_json"], "bundle.json", f"bundle {route} bundle.json")
    return item["name"]


def validate_release_index(document: object) -> None:
    """Validate one catalog release-index document.

    The schema is strict: exact key sets, a same-version tag, the tested core
    compatibility range, manifest/provider ranges, sorted canonical record and
    resource identities, deterministic asset names, and pinned digests and
    sizes. Every bundle names its formula and exact ordered discovered route
    transforms. Any violation raises :class:`ReleaseMetadataError`.
    """

    root = _dict(document, "release index")
    _keys(root, _TOP_KEYS, "release index")
    if type(root["schema_version"]) is not int or root["schema_version"] != RELEASE_SCHEMA_VERSION:
        _fail(f"unsupported schema version {root['schema_version']!r}")
    catalog = _dict(root["catalog"], "catalog")
    _keys(catalog, frozenset({"name", "version", "tag"}), "catalog")
    if catalog["name"] != DISTRIBUTION:
        _fail(f"catalog name must be {DISTRIBUTION!r}")
    version = _version(catalog["version"], "catalog version")
    tag = _tag(catalog["tag"])
    if tag != f"v{version}":
        _fail(f"catalog tag {tag!r} must match catalog version {version!r}")
    _origin(root["origin"])
    compatibility = _dict(root["compatibility"], "compatibility")
    _keys(
        compatibility,
        frozenset({"core", "manifest_versions", "provider_protocols"}),
        "compatibility",
    )
    if compatibility["core"] != SUPPORTED_CORE_RANGE:
        _fail(f"compatibility.core must declare the tested range {SUPPORTED_CORE_RANGE!r}")
    manifest_versions = compatibility["manifest_versions"]
    if (
        not isinstance(manifest_versions, list)
        or any(type(item) is not int for item in manifest_versions)
        or manifest_versions != list(MANIFEST_VERSIONS)
    ):
        _fail(f"compatibility.manifest_versions must be {list(MANIFEST_VERSIONS)}")
    provider_protocols = compatibility["provider_protocols"]
    if (
        not isinstance(provider_protocols, list)
        or any(not isinstance(item, str) for item in provider_protocols)
        or provider_protocols != list(PROVIDER_PROTOCOLS)
    ):
        _fail(f"compatibility.provider_protocols must be {list(PROVIDER_PROTOCOLS)}")
    _validate_legal(root["legal"])
    records = _id_list(root["catalog_records"], "catalog record", sort_label="catalog_records")
    for record in records:
        if record.startswith("catalog:pyxsd/"):
            _fail(f"core record {record} cannot appear in catalog_records")
    resources = _id_list(
        root["catalog_resources"],
        "catalog_resources",
        sort_label="catalog_resources",
        required_kind="resource",
    )
    if not set(resources) <= set(records):
        _fail("catalog_resources must name resources present in catalog_records")
    assets = _dict(root["assets"], "assets")
    _keys(assets, frozenset({"wheel", "bundles"}), "assets")
    wheel = _dict(assets["wheel"], "wheel")
    _keys(
        wheel,
        frozenset({"kind", "name", "sha256", "size", "package_assets", "family_notices"}),
        "wheel",
    )
    if wheel["kind"] != "wheel":
        _fail("wheel kind must be 'wheel'")
    if wheel["name"] != wheel_asset_name(version):
        _fail("wheel name is not the deterministic release asset name")
    _digest(wheel["sha256"], "wheel sha256")
    _size(wheel["size"], "wheel size")
    _validate_wheel_contents(wheel, set(resources))
    bundles = _dict(assets["bundles"], "bundles")
    if list(bundles) != sorted(bundles):
        _fail("bundles must be sorted by canonical route ID")
    record_set = set(records)
    resource_set = set(resources)
    names: set[str] = set()
    for route, entry in bundles.items():
        name = _validate_bundle_asset(
            route,
            entry,
            version=version,
            catalog_records=record_set,
            catalog_resources=resource_set,
        )
        if name in names:
            _fail(f"bundles repeat release asset name {name}")
        names.add(name)


def load_release_document(raw: str | bytes | bytearray) -> dict[str, Any]:
    """Parse one release JSON document strictly, rejecting duplicates and constants."""

    if isinstance(raw, (bytes, bytearray)):
        try:
            text = bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ReleaseMetadataError("release index is not valid UTF-8") from exc
    elif isinstance(raw, str):
        text = raw
    else:
        raise ReleaseMetadataError("release document must be text or bytes")

    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ReleaseMetadataError(f"release index repeats key {key!r}")
            result[key] = value
        return result

    def reject_constant(constant: str) -> object:
        raise ReleaseMetadataError(f"release index contains constant {constant}")

    try:
        document = json.loads(text, object_pairs_hook=no_duplicates, parse_constant=reject_constant)
    except ReleaseMetadataError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ReleaseMetadataError(f"release index is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ReleaseMetadataError("release index must be a JSON object")
    return document


def canonical_json(document: object) -> bytes:
    """Encode one release document as canonical UTF-8 JSON with a final newline."""

    try:
        text = json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ReleaseMetadataError(f"release metadata cannot be encoded as JSON: {exc}") from exc
    return (text + "\n").encode("utf-8")


def core_release_index(document: object) -> dict[str, Any]:
    """Project a validated rich release index to pyxsd's strict version-1 form.

    Each formula maps to its default selected-route bundle: the first entry in
    sorted canonical route-ID order. Alternative discovered routes remain in
    the rich index for explicit manual installation.
    """

    validate_release_index(document)
    root = document
    assert isinstance(root, dict)
    bundles = root["assets"]["bundles"]
    defaults: dict[str, dict[str, Any]] = {}
    for entry in bundles.values():
        defaults.setdefault(entry["formula"], entry)
    return {
        "version": 1,
        "tag": root["catalog"]["tag"],
        "origin": root["origin"],
        "assets": {
            formula: {
                "name": entry["name"],
                "sha256": entry["sha256"],
                "size": entry["size"],
            }
            for formula, entry in sorted(defaults.items())
        },
    }


def _verify_bundle_records(path: Path, entry: dict[str, Any]) -> None:
    codec_name = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    try:
        codec = importlib.import_module(codec_name)
    except ImportError as exc:
        raise ReleaseMetadataError("bundle verification requires the pyxsd[bundles] codec") from exc
    index = entry["bundle_json"]
    try:
        # Core writes a regular USTAR bundle.json first. Read just that bounded
        # member; tar extensions must not redirect or expand this read.
        with codec.open(
            path, "rb", options={codec.DecompressionParameter.window_log_max: 23}
        ) as stream:
            header = tarfile.TarInfo.frombuf(stream.read(tarfile.BLOCKSIZE), "utf-8", "strict")
            if (
                header.name != "bundle.json"
                or not header.isfile()
                or header.size != index["size"]
                or not 0 < header.size <= _MAX_BUNDLE_INDEX_BYTES
            ):
                _fail(
                    f"{path.name} must start with a bounded bundle.json file of the declared size"
                )
            raw = stream.read(header.size)
    except (OSError, EOFError, tarfile.HeaderError, UnicodeError, codec.ZstdError) as exc:
        raise ReleaseMetadataError(f"cannot read bundle.json from {path.name}") from exc
    if (len(raw), hashlib.sha256(raw).hexdigest()) != (index["size"], index["sha256"]):
        _fail(f"{path.name} bundle.json size or SHA-256 mismatch")
    records = _id_list(
        load_release_document(raw).get("records"), "bundle.json record", sort_label="records"
    )
    closure = {*records, entry["formula"], *entry["transforms"]}
    if closure != {*entry["records"], *entry["core_providers"]}:
        _fail(f"{path.name} bundle.json records do not match release metadata")


def verify_release_assets(directory: str | Path, *, core_version: str) -> dict[str, Any]:
    """Verify one release directory, its checksums, wheel, and core compatibility.

    The directory must contain exactly the wheel, selected-route bundles,
    standalone strict ``release.json``, rich ``release-manifest.json``, and
    ``SHA256SUMS`` named by the index. The wheel's package assets must match
    both the release metadata and the package declarations. The wheel must
    contain the matching legal files and family notices. ``core_version`` must satisfy the
    declared core range. Each bundle's first member, ``bundle.json``, must
    confirm its catalog records and core provider references. Verification
    requires the Zstandard codec supplied by ``pyxsd[bundles]``.
    """

    root = Path(directory)
    if not root.is_dir():
        _fail(f"release directory {root} does not exist")
    index_path = root / RELEASE_INDEX_NAME
    try:
        raw_index = index_path.read_bytes()
    except OSError as exc:
        raise ReleaseMetadataError(f"release directory is missing {RELEASE_INDEX_NAME}") from exc
    document = load_release_document(raw_index)
    validate_release_index(document)
    typed = document
    core_range = typed["compatibility"]["core"]
    if not core_version_compatible(core_version, core_range):
        raise ReleaseMetadataError(
            f"core version {core_version!r} is outside supported range {core_range!r}"
        )
    bundles = typed["assets"]["bundles"]
    version = typed["catalog"]["version"]
    wheel = typed["assets"]["wheel"]
    expected = {
        RELEASE_INDEX_NAME,
        CORE_RELEASE_INDEX_NAME,
        CHECKSUMS_NAME,
        wheel["name"],
        *(entry["name"] for entry in bundles.values()),
    }
    actual = {path.name: path for path in root.iterdir()}
    if any(not path.is_file() for path in actual.values()):
        _fail("release directory must contain only regular files")
    missing = sorted(expected - set(actual))
    if missing:
        raise ReleaseMetadataError(f"release directory is missing {', '.join(missing)}")
    extra = sorted(set(actual) - expected)
    if extra:
        raise ReleaseMetadataError(
            f"release directory contains unexpected files not listed in {CHECKSUMS_NAME}: "
            + ", ".join(extra)
        )
    try:
        sums_text = (root / CHECKSUMS_NAME).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReleaseMetadataError(f"{CHECKSUMS_NAME} cannot be read") from exc
    checksums: dict[str, str] = {}
    for line in sums_text.splitlines():
        match = _CHECKSUM_LINE.fullmatch(line)
        if match is None:
            _fail(f"{CHECKSUMS_NAME} lines must be '<sha256>  <name>'")
        digest, name = match.groups()
        if name in checksums:
            raise ReleaseMetadataError(f"{CHECKSUMS_NAME} repeats {name}")
        checksums[name] = digest
    if list(checksums) != sorted(checksums):
        _fail(f"{CHECKSUMS_NAME} names must be sorted")
    if set(checksums) != expected - {CHECKSUMS_NAME}:
        _fail(f"{CHECKSUMS_NAME} must cover exactly the release files")
    for name, digest in checksums.items():
        raw = actual[name].read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ReleaseMetadataError(f"release asset {name} SHA-256 mismatch")
    for entry in (wheel, *bundles.values()):
        if actual[entry["name"]].stat().st_size != entry["size"]:
            raise ReleaseMetadataError(f"release asset {entry['name']} size mismatch")
    core_index = core_release_index(typed)
    core_bytes = canonical_json(core_index)
    if (root / CORE_RELEASE_INDEX_NAME).read_bytes() != core_bytes:
        raise ReleaseMetadataError(
            f"{CORE_RELEASE_INDEX_NAME} does not match the strict version-1 projection"
        )
    for entry in bundles.values():
        _verify_bundle_records(actual[entry["name"]], entry)
    with zipfile.ZipFile(actual[wheel["name"]]) as archive:
        contents = _wheel_contents(archive, version, typed["legal"])
    if contents["package_assets"] != wheel["package_assets"]:
        _fail("wheel package asset declarations do not match release metadata")
    if contents["family_notices"] != wheel["family_notices"]:
        _fail("wheel family notices do not match release metadata")
    return {
        "version": version,
        "tag": typed["catalog"]["tag"],
        "core_range": core_range,
        "assets": 1 + len(bundles),
        "bundles": sorted(bundles),
    }
