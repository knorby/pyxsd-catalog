"""Generic extension inventory generation from manifest collection declarations.

The generator must work for any collection whose manifest declares a
``supplier`` and ``entry_point``. A synthetic fourth collection, installed as a
real ``pyxsd.bindings`` entry point and catalog source in a temporary
distribution, proves that without editing the script. Ordinary catalog
discovery imports no supplier; only an explicit generate or check command loads
the selected one.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from pyxsd import Extensions
from source_inventory import entry_points
from source_inventory import manifests as source_manifests

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "generate_extension_inventory.py"
PACKAGE = ROOT / "src" / "pyxsd_catalog"
BEGIN = "# BEGIN GENERATED EXTENSION INVENTORY"
END = "# END GENERATED EXTENSION INVENTORY"
NAMESPACE = "pyxsd.bindings.v1"
GROUP = "pyxsd.bindings"
DIST = "fourth-test-dist"
SUPPLIER = "fourth_supplier"
CATALOG_SUPPLIERS = tuple(
    target.partition(":")[0] for target in entry_points(ROOT)["pyxsd.bindings"].values()
)
KEY = "fourth-test:fourth@1"
TARGET = "catalog:fourth-test/format/widget@1"

# Two published operations, one lexical mixin rule and one typed document rule
# exercise every key the inventory renderer emits.
SUPPLIER_SOURCE = '''\
"""Synthetic fourth collection supplier for inventory generator proofs."""

from typing import Any

from pyxsd import Extensions, operation, validation_rule
from pyxsd.validation import ValidationIssue


class WidgetMixin:
    """Two published operations and one lexical rule over ``widget`` receivers."""

    __slots__ = ()

    @operation
    def label(self) -> str:
        """Return the lexical ``label`` attribute of this widget.

        :example: label()
        """
        return ""

    @operation
    def weight(self, scale: float = 1.0) -> float:
        """Return the scaled lexical ``weight`` attribute.

        :example: weight(scale=2)
        """
        return 0.0 * scale

    @validation_rule("odd-weight", requires="lexical")
    def odd_weight(self) -> list[ValidationIssue]:
        """Report a widget whose lexical weight is odd."""
        return []


@validation_rule("unique-ids")
def unique_ids(document: Any) -> list[ValidationIssue]:
    """Report duplicate ``id`` attributes across the document."""
    return []


def fourth_extensions() -> Extensions:
    """Return the fourth collection builder."""
    extensions = Extensions(collection="fourth-test:fourth", revision="1")
    extensions.for_element("widget", fallback="view", mixin=WidgetMixin)
    extensions.for_document(unique_ids)
    return extensions


def foreign_extensions() -> Extensions:
    """Return a builder carrying another collection's identity."""
    extensions = Extensions(collection="fourth-test:other", revision="1")
    extensions.for_element("widget", fallback="view", mixin=WidgetMixin)
    return extensions


def not_a_builder() -> object:
    """Return something that is not an Extensions builder."""
    return object()


class SerialMixin:
    """A rule-less operation that another collection registers."""

    __slots__ = ()

    @operation
    def serial(self) -> str:
        """Return the lexical ``serial`` attribute of this widget.

        :example: serial()
        """
        return ""


class OpaqueMixin:
    """An operation whose result annotation core cannot describe."""

    __slots__ = ()

    @operation
    def ratio(self) -> "set[int]":
        """Return something opaque.

        :example: ratio()
        """
        return set()


def merged_extensions() -> Extensions:
    """Return the fourth builder after including another collection's registrations."""
    extensions = Extensions(collection="fourth-test:fourth", revision="1")
    extensions.for_element("widget", fallback="view", mixin=WidgetMixin)
    foreign = Extensions(collection="fourth-test:other", revision="1")
    foreign.for_element("widget", fallback="view", mixin=SerialMixin)
    extensions.include(foreign)
    return extensions


def merged_document_extensions() -> Extensions:
    """Return the fourth builder after including another collection's document rule."""
    extensions = Extensions(collection="fourth-test:fourth", revision="1")
    extensions.for_element("widget", fallback="view", mixin=WidgetMixin)
    foreign = Extensions(collection="fourth-test:other", revision="1")
    foreign.for_document(unique_ids)
    extensions.include(foreign)
    return extensions


def vacant_extensions() -> Extensions:
    """Return a builder of another collection that registers nothing."""
    return Extensions(collection="fourth-test:other", revision="1")


def opaque_extensions() -> Extensions:
    """Return a fourth builder whose inventory core cannot describe."""
    extensions = Extensions(collection="fourth-test:fourth", revision="1")
    extensions.for_element("widget", fallback="view", mixin=OpaqueMixin)
    return extensions


def failing_extensions() -> Extensions:
    """Raise instead of returning a builder."""
    raise RuntimeError("supplier unavailable")


WIDGET_LIMIT = 4
'''
EXTRA_OPERATION = '''\
    @operation
    def colour(self) -> str:
        """Return the lexical ``colour`` attribute of this widget.

        :example: colour()
        """
        return ""

'''
ENTRIES = {
    "fourth": f"{SUPPLIER}.extensions:fourth_extensions",
    "foreign": f"{SUPPLIER}.extensions:foreign_extensions",
    "broken": f"{SUPPLIER}.extensions:not_a_builder",
    "merged": f"{SUPPLIER}.extensions:merged_extensions",
    "merged_document": f"{SUPPLIER}.extensions:merged_document_extensions",
    "vacant": f"{SUPPLIER}.extensions:vacant_extensions",
    "opaque": f"{SUPPLIER}.extensions:opaque_extensions",
    "failing": f"{SUPPLIER}.extensions:failing_extensions",
    "constant": f"{SUPPLIER}.extensions:WIDGET_LIMIT",
}
CATALOG_SOURCE = """\
from pyxsd.catalog import PackageCatalogSource


def source() -> PackageCatalogSource:
    return PackageCatalogSource("__PACKAGE__", recursive=True)
"""
FORMAT_MANIFEST = """\
catalog_version = 1
manifest_id = "fourth-test/format"
namespace = "fourth-test"
manifest_revision = "1"

[formats.widget]
revision = "1"
description = "Synthetic widget document as an XDM node tree."
representation = "xdm-document"
media_type = "application/vnd.example.widget+xml"
extensions = ["widget"]
"""
COLLECTION = {
    "name": "fourth",
    "revision": "1",
    "target": "format/widget@1",
    "binding": "xml",
    "supplier": DIST,
    "implementation_revision": "1",
    "entry_point": "fourth",
}


def _toml(value: object) -> str:
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml(item) for item in value) + "]"
    return repr(value)


def collection(**overrides: object) -> str:
    """Return one collection table; ``None`` values drop the key."""
    fields = {**COLLECTION, **overrides}
    lines = [f"{key} = {_toml(value)}" for key, value in fields.items() if value is not None]
    return "\n".join(lines) + "\n"


def manifest(*collections: str, namespace: object = "fourth-test") -> str:
    """Return a manifest whose delimited sections are still empty."""
    tables = [f'[[extensions."{NAMESPACE}".collections]]\n{table}' for table in collections]
    sections = [f"{BEGIN}\n{END}" for _ in collections]
    body = "\n".join(
        f"{table}\n{section}\n" for table, section in zip(tables, sections, strict=True)
    )
    keys = [
        f"{namespace}:{match['name']}@{match['revision']}"
        for match in (
            re.search(r'^name = "(?P<name>[^"]*)"\nrevision = "(?P<revision>[^"]*)"', table)
            for table in collections
        )
        if match is not None
    ]
    defaults = (
        f'[[extensions."{NAMESPACE}".defaults]]\ntarget = "format/widget@1"\n'
        f"keys = [{', '.join(json.dumps(key) for key in keys)}]\n"
        if keys
        else ""
    )
    return (
        "catalog_version = 1\n"
        'manifest_id = "fourth-test/operations"\n'
        f"namespace = {_toml(namespace)}\n"
        'manifest_revision = "1"\n'
        f"{body}\n{defaults}"
    )


def collections_of(text: str) -> list[dict]:
    """Return every parsed collection table of *text* in declaration order."""
    return tomllib.loads(text)["extensions"][NAMESPACE]["collections"]


def operation_names(text: str) -> set[str]:
    """Return the operation names of the first collection in *text*."""
    return {operation["name"] for operation in collections_of(text)[0]["inventory"]["operations"]}


def install_distribution(
    site: Path,
    dist: str,
    *,
    entries: Mapping[str, str],
    package: str = SUPPLIER,
    source: str = SUPPLIER_SOURCE,
    catalog_source: bool = True,
) -> None:
    """Write an importable supplier package and its dist-info under *site*."""
    root = site / package
    root.mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "extensions.py").write_text(source, encoding="utf-8")
    points = []
    if catalog_source:
        (root / "catalog.py").write_text(
            CATALOG_SOURCE.replace("__PACKAGE__", package), encoding="utf-8"
        )
        manifests = root / "manifests"
        manifests.mkdir()
        (manifests / "format.toml").write_text(FORMAT_MANIFEST, encoding="utf-8")
        (manifests / "operations.toml").write_text(manifest(collection()), encoding="utf-8")
        points.append(f"[pyxsd.catalog]\n{dist} = {package}.catalog:source\n")
    points.append(
        f"[{GROUP}]\n" + "".join(f"{name} = {value}\n" for name, value in entries.items())
    )
    info = site / f"{dist}-0.1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {dist}\nVersion: 0.1\n", encoding="utf-8"
    )
    (info / "WHEEL").write_text(
        "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        encoding="utf-8",
    )
    (info / "entry_points.txt").write_text("\n".join(points), encoding="utf-8")
    files = sorted(
        [
            *(path for path in root.rglob("*") if path.is_file()),
            *info.iterdir(),
        ]
    )
    record = "".join(f"{path.relative_to(site).as_posix()},,\n" for path in files)
    record += f"{(info / 'RECORD').relative_to(site).as_posix()},,\n"
    (info / "RECORD").write_text(record, encoding="utf-8")


def _env(site: Path | None = None) -> dict[str, str]:
    """Return a clean interpreter environment, optionally with *site* installed."""
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if site is not None:
        env["PYTHONPATH"] = str(site)
    return env


def _run(args: object, *, env: Mapping[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    argv = [str(arg) for arg in args] if isinstance(args, (list, tuple)) else [str(args)]
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv],
        cwd=cwd,
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@dataclass
class Fourth:
    """A temporary distribution whose supplier package is an installed catalog."""

    site: Path
    root: Path

    @property
    def env(self) -> dict[str, str]:
        return _env(self.site)

    @property
    def path(self) -> Path:
        return self.site / SUPPLIER / "manifests" / "operations.toml"

    @property
    def supplier_module(self) -> Path:
        return self.site / SUPPLIER / "extensions.py"

    def run(self, *args: object) -> subprocess.CompletedProcess[str]:
        return _run(args, env=self.env, cwd=self.root)

    def drive(self, *args: object, package: Path | None = None) -> tuple[int, list[str], str]:
        """Run ``main`` in a fresh interpreter and report which suppliers loaded."""
        code = textwrap.dedent(
            """
            import json, pathlib, runpy, sys
            from importlib.metadata import entry_points

            suppliers = {point.module for point in entry_points(group="pyxsd.bindings")}
            scope = runpy.run_path(sys.argv[1], run_name="inventory_generator")
            if sys.argv[3] != "-":
                scope["main"].__globals__["SOURCE_PACKAGE"] = pathlib.Path(sys.argv[3])
            status = scope["main"]([argument for argument in sys.argv[2].split("\\n") if argument])
            loaded = sorted(name for name in sys.modules if name in suppliers)
            print(json.dumps({"status": status, "loaded": loaded}))
            """
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(SCRIPT),
                "\n".join(str(arg) for arg in args),
                "-" if package is None else str(package),
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        return payload["status"], payload["loaded"], result.stderr


@pytest.fixture
def fourth(tmp_path: Path) -> Fourth:
    site = tmp_path / "site"
    install_distribution(site, DIST, entries=ENTRIES)
    return Fourth(site=site, root=tmp_path)


def script_module():
    """Import the checkout generator as a module without running its CLI."""
    spec = importlib.util.spec_from_file_location("generate_extension_inventory", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve string annotations through the module registry.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_fourth_collection_generates_and_checks_without_script_changes(fourth: Fourth):
    path = fourth.path
    before = path.read_text(encoding="utf-8")
    prefix = before[: before.index(BEGIN)]
    suffix = before[before.index(END) + len(END) :]

    generated = fourth.run(path)
    assert generated.returncode == 0, generated.stderr + generated.stdout
    text = path.read_text(encoding="utf-8")
    assert text.count(BEGIN) == 1 and text.count(END) == 1
    assert text[: text.index(BEGIN)] == prefix
    assert text[text.index(END) + len(END) :] == suffix
    (inventory,) = collections_of(text)
    assert inventory["name"] == "fourth"
    assert operation_names(text) == {"label", "weight"}
    assert {rule["local_id"] for rule in inventory["inventory"]["rules"]} == {
        "odd-weight",
        "unique-ids",
    }
    assert {rule["collection"] for rule in inventory["inventory"]["rules"]} == {
        "fourth-test:fourth"
    }
    assert len(inventory["inventory"]["members"]) == 3
    assert inventory["inventory"]["prerequisites"] == ["lexical", "typed"]
    # The generated text is deterministic and a second generate writes nothing.
    stat_before = path.stat().st_mtime_ns
    assert fourth.run(path).returncode == 0
    assert path.read_text(encoding="utf-8") == text
    assert path.stat().st_mtime_ns == stat_before
    check = fourth.run("--check", path)
    assert check.returncode == 0, check.stderr + check.stdout


def test_generated_manifest_is_discovered_and_granted_without_importing_suppliers(
    fourth: Fourth,
):
    assert fourth.run(fourth.path).returncode == 0
    code = textwrap.dedent(
        f"""
        import json, socket, sys
        from importlib.metadata import entry_points
        from pyxsd import HttpClientTransport
        from pyxsd.catalog import Catalog, ExtensionGrant

        suppliers = sorted({{point.module for point in entry_points(group="{GROUP}")}})
        assert set(suppliers) == set({CATALOG_SUPPLIERS!r}) | {{"{SUPPLIER}.extensions"}}

        class Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == s or fullname.startswith(s + ".") for s in suppliers):
                    raise AssertionError(f"supplier imported during discovery: {{fullname}}")
                return None

        sys.meta_path.insert(0, blocker := Blocker())

        def deny(*args, **kwargs):
            raise AssertionError("network access attempted during discovery")

        HttpClientTransport.fetch = deny
        socket.getaddrinfo = deny
        socket.socket.connect = deny

        catalog = Catalog.discover()
        methods = catalog.methods_for("{TARGET}")
        loaded = sorted(s for s in suppliers if s in sys.modules)
        sys.meta_path.remove(blocker)
        # Core's own grant path now loads the supplier and validates identity.
        grant = ExtensionGrant(
            catalog, "{KEY}", entry_point_value="{ENTRIES["fourth"]}"
        )
        builder = Catalog.discover(extension_grants=(grant,)).extensions_for(
            "{TARGET}", binding="xml"
        )
        print(json.dumps({{
            "ops": sorted(spec.name for spec in methods.operations),
            "rules": sorted(rule.local_id for rule in methods.rules),
            "loaded": loaded,
            "accepted": sorted(spec.name for spec in builder.describe().operations),
        }}))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=fourth.root,
        env=fourth.env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["ops"] == ["label", "weight"]
    assert payload["rules"] == ["odd-weight", "unique-ids"]
    assert payload["loaded"] == []
    assert payload["accepted"] == ["label", "weight"]


def test_explicit_generate_and_check_load_only_the_selected_supplier(fourth: Fourth):
    shipped = {
        point.module
        for point in importlib.metadata.entry_points(group=GROUP)
        if point.dist is not None and point.dist.name == "pyxsd-catalog"
    }
    assert shipped == set(CATALOG_SUPPLIERS)
    status, loaded, stderr = fourth.drive(fourth.path)
    assert (status, stderr) == (0, "")
    assert loaded == [f"{SUPPLIER}.extensions"]
    status, loaded, stderr = fourth.drive("--check", fourth.path)
    assert (status, stderr) == (0, "")
    assert loaded == [f"{SUPPLIER}.extensions"]

    svg = fourth.root / "svg.toml"
    svg.write_bytes((PACKAGE / "svg" / "manifests" / "operations.toml").read_bytes())
    status, loaded, stderr = fourth.drive(svg)
    assert (status, stderr) == (0, "")
    assert loaded == ["pyxsd_catalog.svg.extensions"]
    status, loaded, stderr = fourth.drive("--check", svg)
    assert (status, stderr) == (0, "")
    assert loaded == ["pyxsd_catalog.svg.extensions"]


@pytest.mark.parametrize(
    ("manifest_namespace", "override", "diagnostic"),
    [
        ("fourth-test", {"supplier": "someone-else"}, "'someone-else'"),
        ("fourth-test", {"entry_point": "missing"}, "no installed 'pyxsd.bindings' entry point"),
        (
            "fourth-test",
            {"entry_point": "foreign"},
            "fourth-test:other@1, not fourth-test:fourth@1",
        ),
        ("fourth-test", {"entry_point": "broken"}, "not an Extensions builder"),
        ("fourth-test", {"entry_point": "failing"}, "cannot load entry point"),
        ("fourth-test", {"entry_point": "constant"}, "is not a factory"),
        ("fourth-test", {"entry_point": "opaque"}, "cannot describe"),
        ("fourth-test", {"entry_point": "merged"}, "fourth-test:other@1, not fourth-test:fourth@1"),
        (
            "fourth-test",
            {"entry_point": "merged_document"},
            "fourth-test:other@1, not fourth-test:fourth@1",
        ),
        ("fourth-test", {"entry_point": "vacant"}, "fourth-test:other@1, not fourth-test:fourth@1"),
        ("fourth-test", {"entry_point": ""}, "declares no entry_point"),
        ("fourth-test", {"binding": "xsd"}, "does not support binding 'xsd'"),
        ("fourth-test", {"entry_point": "svg", "supplier": "pyxsd-catalog"}, "pyxsd-catalog:svg@1"),
        (
            "fourth-test",
            {"entry_point": "svg", "supplier": "pyxsd-catalog", "name": "svg"},
            "pyxsd-catalog:svg@1, not fourth-test:svg@1",
        ),
        ("other", {}, "fourth-test:fourth@1, not other:fourth@1"),
        ("fourth-test", {"revision": "2"}, "not fourth-test:fourth@2"),
        ("fourth-test", {"entry_point": None}, "declares no entry_point"),
        ("pyxsd-catalog", {"entry_point": "svg", "supplier": "pyxsd-catalog", "name": "svg"}, None),
    ],
)
def test_supplier_entry_point_and_collection_identity_must_match_the_declaration(
    fourth: Fourth, manifest_namespace: str, override: dict[str, object], diagnostic: str | None
):
    path = fourth.path
    path.write_text(
        manifest(collection(**override), namespace=manifest_namespace), encoding="utf-8"
    )
    if diagnostic is None:
        # Every declared identity component matches the real catalog supplier.
        assert fourth.run(path).returncode == 0, path.read_text(encoding="utf-8")
        assert path.read_text(encoding="utf-8").count(BEGIN) == 1
        assert fourth.run("--check", path).returncode == 0
        return
    before = path.read_bytes()
    for args in ((path,), ("--check", path)):
        result = fourth.run(*args)
        assert result.returncode == 2, result.stderr + result.stdout
        assert diagnostic in result.stderr, result.stderr
        assert path.read_bytes() == before


def test_ambiguous_entry_point_names_fail_closed(fourth: Fourth):
    # importlib.metadata drops distributions whose dist-info stems share their
    # first hyphen-separated segment, so the clone needs a distinct stem.
    install_distribution(
        fourth.site,
        "clone-dist",
        entries={"fourth": "clone.extensions:fourth_extensions"},
        package="clone",
        catalog_source=False,
    )
    path = fourth.path
    before = path.read_bytes()
    result = fourth.run(path)
    assert result.returncode == 2, result.stderr + result.stdout
    assert "ambiguous" in result.stderr
    assert "offered by distributions clone-dist, fourth-test-dist" in result.stderr
    assert path.read_bytes() == before


def test_changed_supplier_output_fails_check_until_regenerated(fourth: Fourth):
    path = fourth.path
    assert fourth.run(path).returncode == 0
    generated = path.read_text(encoding="utf-8")
    assert "colour" not in generated

    module = fourth.supplier_module
    module.write_text(
        module.read_text(encoding="utf-8").replace(
            '    @validation_rule("odd-weight"',
            EXTRA_OPERATION + '    @validation_rule("odd-weight"',
            1,
        ),
        encoding="utf-8",
    )
    check = fourth.run("--check", path)
    assert check.returncode == 1, check.stderr + check.stdout
    assert str(path) in check.stderr and "out of date" in check.stderr
    assert "+operations" in check.stderr and "colour" in check.stderr
    assert path.read_text(encoding="utf-8") == generated

    assert fourth.run(path).returncode == 0
    regenerated = path.read_text(encoding="utf-8")
    assert operation_names(regenerated) == {"label", "weight", "colour"}
    assert regenerated[: regenerated.index(BEGIN)] == generated[: generated.index(BEGIN)]
    assert (
        regenerated[regenerated.index(END) + len(END) :]
        == generated[generated.index(END) + len(END) :]
    )
    assert fourth.run("--check", path).returncode == 0


@pytest.mark.parametrize(
    "break_markers",
    [
        lambda text: text.replace(BEGIN, "# gone"),
        lambda text: text.replace(END, "# gone"),
        lambda text: text.replace(BEGIN, BEGIN + "\n" + BEGIN),
        lambda text: text.replace(END, END + "\n" + END),
        lambda text: text.replace(BEGIN, "SWAP").replace(END, BEGIN).replace("SWAP", END),
        lambda text: text.replace(BEGIN, BEGIN + " trailing text"),
    ],
    ids=["missing-begin", "missing-end", "duplicate-begin", "duplicate-end", "swapped", "edited"],
)
def test_marker_failures_leave_the_file_unchanged(fourth: Fourth, break_markers):
    path = fourth.path
    assert fourth.run(path).returncode == 0
    broken = break_markers(path.read_text(encoding="utf-8"))
    assert broken != path.read_text(encoding="utf-8")
    path.write_text(broken, encoding="utf-8")
    for args in ((path,), ("--check", path)):
        result = fourth.run(*args)
        assert result.returncode == 2, result.stderr + result.stdout
        assert "marker" in result.stderr, result.stderr
        assert path.read_text(encoding="utf-8") == broken


def test_two_collections_generate_in_declaration_order_and_must_stay_nested(fourth: Fourth):
    path = fourth.path
    path.write_text(
        manifest(collection(), collection(name="other", entry_point="foreign")),
        encoding="utf-8",
    )
    assert fourth.run(path).returncode == 0
    text = path.read_text(encoding="utf-8")
    assert [item["name"] for item in collections_of(text)] == ["fourth", "other"]
    assert [item["inventory"]["rules"][0]["collection"] for item in collections_of(text)] == [
        "fourth-test:fourth",
        "fourth-test:other",
    ]
    assert text.count(BEGIN) == 2 and text.count(END) == 2
    assert fourth.run("--check", path).returncode == 0

    # Exchanging the two section bodies is drift that only --check reports;
    # regeneration places each inventory back under its own declaration.
    spans = []
    for start in (text.index(BEGIN), text.rindex(BEGIN)):
        end = text.index(END, start) + len(END)
        spans.append(text[start:end])
    swapped = text.replace(spans[0], "SWAP", 1).replace(spans[1], spans[0], 1)
    swapped = swapped.replace("SWAP", spans[1], 1)
    assert swapped != text
    assert [item["inventory"]["rules"][0]["collection"] for item in collections_of(swapped)] == [
        "fourth-test:other",
        "fourth-test:fourth",
    ]
    path.write_text(swapped, encoding="utf-8")
    check = fourth.run("--check", path)
    assert check.returncode == 1 and str(path) in check.stderr
    assert path.read_text(encoding="utf-8") == swapped
    assert fourth.run(path).returncode == 0
    assert path.read_text(encoding="utf-8") == text

    # Both sections below the second table cannot parse: the second would
    # redefine the same inventory key.
    first = text[text.index(BEGIN) : text.index(END) + len(END) + 1]
    stacked = text.replace(first, "", 1).replace(BEGIN, first + BEGIN, 1)
    path.write_text(stacked, encoding="utf-8")
    result = fourth.run(path)
    assert result.returncode == 2 and "malformed TOML" in result.stderr
    assert path.read_text(encoding="utf-8") == stacked

    # One section for two collections is a marker count failure.
    path.write_text(text.replace(spans[1], "", 1), encoding="utf-8")
    result = fourth.run(path)
    assert result.returncode == 2
    assert "expected 2 BEGIN markers and 2 END markers for 2 collections" in result.stderr
    assert "found 1 BEGIN and 1 END" in result.stderr
    assert fourth.run("--check", path).returncode == 2


@pytest.mark.parametrize(
    ("text", "diagnostic"),
    [
        ("catalog_version = 1\nname = \n", "malformed TOML"),
        ('catalog_version = 1\n[formats.x]\nrevision = "1"\n', "declares no 'pyxsd.bindings.v1'"),
        (f'[extensions."{NAMESPACE}"]\ncollections = "x"\n', "collections must be an array"),
        (
            f'namespace = "fourth-test"\n[extensions."{NAMESPACE}"]\ncollections = ["x"]\n',
            "collections[0] must be a table",
        ),
        (f'[extensions."{NAMESPACE}"]\ncollections = []\n', "declares no 'pyxsd.bindings.v1'"),
        (manifest(collection(), namespace=5), "namespace must be a nonblank string"),
        (manifest(collection(name="")), "name must be a nonblank string"),
        (
            manifest(collection()).replace("catalog_version = 1", "catalog_version = 2", 1),
            "generated manifest is rejected",
        ),
    ],
    ids=[
        "malformed",
        "no-collections",
        "not-a-list",
        "not-a-table",
        "empty-collections",
        "namespace",
        "blank-field",
        "not-a-catalog-manifest",
    ],
)
def test_malformed_manifests_leave_the_file_unchanged(fourth: Fourth, text: str, diagnostic: str):
    path = fourth.root / "broken.toml"
    path.write_text(text, encoding="utf-8")
    before = path.read_bytes()
    for args in ((path,), ("--check", path)):
        result = fourth.run(*args)
        assert result.returncode == 2, result.stderr + result.stdout
        assert diagnostic in result.stderr, result.stderr
        assert path.read_bytes() == before


def test_unreadable_or_explicitly_unselected_manifests_fail_closed(fourth: Fourth):
    absent = fourth.run(fourth.root / "absent.toml")
    assert absent.returncode == 2 and "absent.toml" in absent.stderr

    foreign_bytes = fourth.root / "latin1.toml"
    foreign_bytes.write_bytes(manifest(collection()).encode("latin-1") + b"# \xe9\n")
    result = fourth.run(foreign_bytes)
    assert result.returncode == 2 and "utf-8" in result.stderr.lower()
    assert foreign_bytes.read_bytes().endswith(b"# \xe9\n")

    hand_written = fourth.root / "hand-written.toml"
    hand_written.write_text(manifest(collection(entry_point=None)), encoding="utf-8")
    for args in ((hand_written,), ("--check", hand_written)):
        result = fourth.run(*args)
        assert result.returncode == 2 and "declares no entry_point" in result.stderr
    assert hand_written.read_text(encoding="utf-8").count(BEGIN) == 1


def test_nothing_is_written_when_any_selected_manifest_fails(fourth: Fourth):
    stale = fourth.root / "stale.toml"
    stale.write_text(manifest(collection()), encoding="utf-8")
    before = stale.read_bytes()
    broken = fourth.root / "broken.toml"
    broken.write_text(manifest(collection(supplier="someone-else")), encoding="utf-8")

    # An error anywhere, before or after a stale manifest, writes nothing.
    for args in ((stale, broken), (broken, stale), ("--check", stale, broken)):
        result = fourth.run(*args)
        assert result.returncode == 2 and "someone-else" in result.stderr
        assert stale.read_bytes() == before
    assert fourth.run(stale).returncode == 0
    assert stale.read_bytes() != before
    assert operation_names(stale.read_text(encoding="utf-8")) == {"label", "weight"}


def test_check_reports_every_drifted_manifest_and_writes_nothing(fourth: Fourth):
    first = fourth.root / "first.toml"
    second = fourth.root / "second.toml"
    for path in (first, second):
        path.write_text(manifest(collection()), encoding="utf-8")
    before = {path: path.read_bytes() for path in (first, second)}
    result = fourth.run("--check", first, second)
    assert result.returncode == 1, result.stderr
    assert str(first) in result.stderr and str(second) in result.stderr
    assert result.stderr.count("out of date") == 2
    assert "+operations" in result.stderr
    assert {path: path.read_bytes() for path in (first, second)} == before

    assert fourth.run(first).returncode == 0
    result = fourth.run("--check", first, second)
    assert result.returncode == 1
    assert str(first) not in result.stderr and str(second) in result.stderr
    assert result.stderr.count("out of date") == 1


def test_scan_selects_every_source_manifest_with_a_registered_supplier(fourth: Fourth):
    manifests = fourth.root / "pkg" / "manifests"
    nested = manifests / "nested"
    nested.mkdir(parents=True)
    generated = manifests / "operations.toml"
    generated.write_text(manifest(collection()), encoding="utf-8")
    (manifests / "schema.toml").write_text(
        'catalog_version = 1\n[formats.x]\nrevision = "1"\n', encoding="utf-8"
    )
    hand_written = nested / "hand-written.toml"
    hand_written.write_text(manifest(collection(entry_point=None)), encoding="utf-8")
    (nested / "blank.toml").write_text(manifest(collection(entry_point="")), encoding="utf-8")

    status, loaded, stderr = fourth.drive("--check", package=fourth.root / "pkg")
    assert (status, loaded) == (1, [f"{SUPPLIER}.extensions"])
    assert str(generated) in stderr and "out of date" in stderr
    assert "schema.toml" not in stderr and "hand-written" not in stderr
    assert "blank.toml" not in stderr
    status, loaded, stderr = fourth.drive(package=fourth.root / "pkg")
    assert (status, loaded, stderr) == (0, [f"{SUPPLIER}.extensions"], "")
    assert operation_names(generated.read_text(encoding="utf-8")) == {"label", "weight"}
    assert hand_written.read_text(encoding="utf-8") == manifest(collection(entry_point=None))
    status, loaded, stderr = fourth.drive("--check", package=fourth.root / "pkg")
    assert (status, loaded, stderr) == (0, [f"{SUPPLIER}.extensions"], "")

    # Any malformed candidate blocks the scan: it cannot be classified.
    (manifests / "broken.toml").write_text("catalog_version = 1\nname = \n", encoding="utf-8")
    status, loaded, stderr = fourth.drive(package=fourth.root / "pkg")
    assert (status, loaded) == (2, [])
    assert str(manifests / "broken.toml") in stderr and "malformed TOML" in stderr


def test_unwritable_manifest_fails_without_partial_output(fourth: Fourth):
    path = fourth.root / "readonly.toml"
    path.write_text(manifest(collection()), encoding="utf-8")
    path.chmod(0o444)
    try:
        result = fourth.run(path)
        assert result.returncode == 2 and str(path) in result.stderr
        assert path.read_text(encoding="utf-8") == manifest(collection())
        assert fourth.run("--check", path).returncode == 1
    finally:
        path.chmod(0o644)


def test_shipped_manifests_check_clean_and_regenerate_reproducibly(tmp_path: Path):
    module = script_module()
    selected = module.source_manifests()
    assert selected and selected == sorted(selected)
    # Independent view: a shipped manifest is generated when it carries a marker.
    marked = {
        path
        for path in sorted(PACKAGE.glob("**/manifests/**/*.toml"))
        if BEGIN in path.read_text(encoding="utf-8").splitlines()
    }
    assert set(selected) == marked
    declared = {
        PACKAGE / path
        for path, data in source_manifests(PACKAGE).items()
        if any(
            "entry_point" in collection
            for collection in data.get("extensions", {})
            .get("pyxsd.bindings.v1", {})
            .get("collections", [])
        )
    }
    assert set(selected) == declared
    env = _env()

    def run(*args: object) -> subprocess.CompletedProcess[str]:
        return _run(args, env=env, cwd=ROOT)

    for path in selected:
        before = path.read_bytes()
        mtime = path.stat().st_mtime_ns
        result = run("--check", path)
        assert result.returncode == 0, f"{path}: {result.stderr}{result.stdout}"
        assert path.read_bytes() == before and path.stat().st_mtime_ns == mtime

        text = before.decode("utf-8")
        prefix = text[: text.index(BEGIN)]
        suffix = text[text.index(END) + len(END) :]
        header = text[text.index(BEGIN) : text.index(END)].splitlines()[1]
        assert header == f'[extensions."{NAMESPACE}".collections.inventory]'
        copy = tmp_path / "__".join(path.relative_to(PACKAGE).parts)
        # Custom outside text stays byte-for-byte and does not count as drift.
        custom_prefix = prefix.replace('manifest_revision = "', 'manifest_revision = "keep-', 1)
        assert custom_prefix != prefix
        custom_suffix = "\n# keep = 1\n" + suffix
        copy.write_text(
            custom_prefix + text[text.index(BEGIN) : text.index(END) + len(END)] + custom_suffix,
            encoding="utf-8",
        )
        outside_only = run("--check", copy)
        assert outside_only.returncode == 0, outside_only.stderr
        tampered = copy.read_text(encoding="utf-8").replace(
            header + "\n", header + '\nbroken = "yes"\n', 1
        )
        copy.write_text(tampered, encoding="utf-8")
        check = run("--check", copy)
        assert check.returncode == 1 and str(copy) in check.stderr
        assert '-broken = "yes"' in check.stderr
        assert copy.read_text(encoding="utf-8") == tampered

        write = run(copy)
        assert write.returncode == 0, write.stderr + write.stdout
        repaired = copy.read_text(encoding="utf-8")
        assert repaired[: repaired.index(BEGIN)] == custom_prefix
        assert repaired[repaired.index(END) + len(END) :] == custom_suffix
        assert "broken" not in repaired
        mtime = copy.stat().st_mtime_ns
        assert run(copy).returncode == 0 and copy.stat().st_mtime_ns == mtime


def test_replacement_helpers_preserve_outside_bytes_and_reject_bad_markers():
    module = script_module()
    assert module.BEGIN_MARKER == BEGIN and module.END_MARKER == END
    section = f"{BEGIN}\nbody = 1\n{END}"
    text = f"a = 1\r\n  {BEGIN}\r\nold = 2\r\n\t{END}  \r\nb = 3\r\n"
    assert module.replace_sections(text, [section]) == f"a = 1\r\n{section}\r\nb = 3\r\n"
    at_eof = f"a = 1\n{BEGIN}\nold\n{END}"
    assert module.replace_sections(at_eof, [section]) == f"a = 1\n{section}"
    assert module.replace_sections(f"{BEGIN}\r\n{END}\r\n", [section]) == f"{section}\r\n"
    two = f"{BEGIN}\n{END}\nmiddle\n{BEGIN}\n{END}\ntail\n"
    assert module.replace_sections(two, [section, section]) == (
        f"{section}\nmiddle\n{section}\ntail\n"
    )
    for broken, count, message in [
        ("nothing here", 1, "expected 1 BEGIN marker and 1 END marker for 1 collection"),
        (f"{BEGIN}\n{BEGIN}\n{END}", 1, "found 2 BEGIN and 1 END"),
        (f"{BEGIN}\n{END}\n{END}", 1, "found 1 BEGIN and 2 END"),
        (f"{BEGIN}\n{END}", 2, "expected 2 BEGIN markers and 2 END markers for 2 collections"),
        (f"{END}\n{BEGIN}", 1, "line 1: END marker where BEGIN marker was expected"),
        (
            f"{BEGIN}\n{BEGIN}\n{END}\n{END}",
            2,
            "line 2: BEGIN marker where END marker was expected",
        ),
        (
            f"{BEGIN}\n{END}\n{END}\n{BEGIN}\n{END}\n{BEGIN}\n{END}\n{BEGIN}\n",
            4,
            "line 3: END marker where BEGIN marker was expected",
        ),
    ]:
        with pytest.raises(module.InventoryError, match=message):
            module.replace_sections(broken, [section] * count)
    empty = module.render_section(Extensions().describe())
    assert empty == f'{BEGIN}\n[extensions."{NAMESPACE}".collections.inventory]\n{END}'
