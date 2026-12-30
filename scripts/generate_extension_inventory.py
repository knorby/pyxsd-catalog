"""Generate or verify delimited extension inventory sections in catalog manifests.

Run this from the checkout with the isolated catalog test interpreter that has
the rebuilt ``pyxsd-catalog`` wheel and candidate ``pyxsd`` wheel installed
(see ``CONTRIBUTING.md``). Each named manifest is updated or checked; without a
manifest, every source manifest below a ``manifests`` directory that declares a
``pyxsd.bindings.v1`` collection with a registered supplier is selected. Any
other source manifest must still be valid TOML.

Each collection's existing ``supplier`` and ``entry_point`` declaration drives
resolution. The command loads the installed ``pyxsd.bindings`` entry point of
that name, requires it to belong to the declared supplying distribution, and
requires the returned builder to carry the declared collection identity before
rendering its inventory between the delimited markers. Ordinary catalog
discovery never loads a supplier; only this explicit command does.

Without ``--check``, only the text between the markers of each manifest is
rewritten, and only after every selected manifest has been validated. With
``--check``, nothing is written and the exit status is 1 when any generated
section has drifted. Malformed TOML, missing, duplicated or out-of-order
markers, an unknown or ambiguous supplier, a foreign collection identity, or a
manifest that core rejects exit with status 2 and write nothing.
"""

from __future__ import annotations

import argparse
import difflib
import importlib.metadata
import sys
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pyxsd import Extensions
from pyxsd.catalog import ManifestReader
from pyxsd.catalog.extensions import BINDINGS_NAMESPACE
from pyxsd.catalog.sources import BINDINGS_GROUP
from pyxsd.operations import ExtensionInventory

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PACKAGE = ROOT / "src" / "pyxsd_catalog"
BEGIN_MARKER = "# BEGIN GENERATED EXTENSION INVENTORY"
END_MARKER = "# END GENERATED EXTENSION INVENTORY"
INVENTORY_TABLE = f'[extensions."{BINDINGS_NAMESPACE}".collections.inventory]'
_DECLARED_FIELDS = ("name", "revision", "binding", "supplier")


class InventoryError(Exception):
    """A manifest, marker or supplier problem that blocks inventory generation."""


@dataclass(frozen=True)
class CollectionDeclaration:
    """The identity one manifest declares for one extension collection."""

    namespace: str
    name: str
    revision: str
    binding: str
    supplier: str
    entry_point: str

    @property
    def key(self) -> str:
        """Return the revision-qualified collection key ``namespace:name@revision``."""
        return f"{self.namespace}:{self.name}@{self.revision}"


@dataclass(frozen=True)
class ManifestUpdate:
    """The current and regenerated text of one manifest."""

    path: Path
    current: str
    updated: str


def _parse(text: str, source: str) -> dict[str, object]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InventoryError(f"{source}: malformed TOML: {exc}") from exc


def _collections(data: Mapping[str, object], source: str) -> list[object] | None:
    """Return the raw collection tables, or ``None`` when the manifest declares none."""
    extensions = data.get("extensions")
    table = extensions.get(BINDINGS_NAMESPACE) if isinstance(extensions, Mapping) else None
    collections = table.get("collections") if isinstance(table, Mapping) else None
    if collections is None or collections == []:
        return None
    if not isinstance(collections, list):
        raise InventoryError(
            f"{source}: '{BINDINGS_NAMESPACE}'.collections must be an array of tables"
        )
    return collections


def read_declarations(text: str, source: str) -> list[CollectionDeclaration]:
    """Return every collection declaration of *text* in declaration order.

    Each collection must name a registered supplier: a ``supplier``
    distribution and an ``entry_point`` in the ``pyxsd.bindings`` group.
    """
    data = _parse(text, source)
    collections = _collections(data, source)
    if collections is None:
        raise InventoryError(f"{source}: declares no '{BINDINGS_NAMESPACE}' extension collections")
    namespace = data.get("namespace")
    if not isinstance(namespace, str) or not namespace.strip():
        raise InventoryError(f"{source}: namespace must be a nonblank string")
    declarations = []
    for index, table in enumerate(collections):
        if not isinstance(table, Mapping):
            raise InventoryError(
                f"{source}: '{BINDINGS_NAMESPACE}'.collections[{index}] must be a table"
            )
        values = {}
        for field in _DECLARED_FIELDS:
            value = table.get(field)
            if not isinstance(value, str) or not value.strip():
                raise InventoryError(
                    f"{source}: '{BINDINGS_NAMESPACE}'.collections[{index}].{field} "
                    "must be a nonblank string"
                )
            values[field] = value
        entry_point = table.get("entry_point")
        if not isinstance(entry_point, str) or not entry_point.strip():
            raise InventoryError(
                f"{source}: '{BINDINGS_NAMESPACE}'.collections[{index}] declares no entry_point; "
                "its inventory has no registered supplier"
            )
        declarations.append(
            CollectionDeclaration(
                namespace=namespace,
                name=values["name"],
                revision=values["revision"],
                binding=values["binding"],
                supplier=values["supplier"],
                entry_point=entry_point,
            )
        )
    return declarations


def _registered(collections: Sequence[object]) -> bool:
    return any(
        isinstance(table, Mapping)
        and isinstance(table.get("entry_point"), str)
        and table["entry_point"].strip()
        for table in collections
    )


def _read(path: Path) -> str:
    source = str(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InventoryError(f"{source}: cannot read manifest: {exc}") from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InventoryError(f"{source}: manifest is not valid UTF-8: {exc}") from exc


def load_supplier(declaration: CollectionDeclaration, source: str) -> ExtensionInventory:
    """Return the inventory of the installed supplier *declaration* names.

    Exactly one installed ``pyxsd.bindings`` entry point must carry the
    declared name, its distribution must be the declared supplier, and the
    builder it returns must carry the declared collection identity.
    """
    key = declaration.key
    points = [
        point
        for point in importlib.metadata.entry_points(group=BINDINGS_GROUP)
        if point.name == declaration.entry_point
    ]
    if not points:
        raise InventoryError(
            f"{source}: collection {key}: no installed '{BINDINGS_GROUP}' entry point "
            f"named {declaration.entry_point!r}"
        )
    if len(points) > 1:
        suppliers = sorted(
            getattr(point.dist, "name", "<unknown distribution>") for point in points
        )
        raise InventoryError(
            f"{source}: collection {key}: ambiguous '{BINDINGS_GROUP}' entry point "
            f"{declaration.entry_point!r}: offered by distributions {', '.join(suppliers)}"
        )
    (point,) = points
    supplied_by = getattr(point.dist, "name", "<unknown distribution>")
    if supplied_by != declaration.supplier:
        raise InventoryError(
            f"{source}: collection {key}: entry point {declaration.entry_point!r} is supplied "
            f"by distribution {supplied_by!r}, not the declared supplier {declaration.supplier!r}"
        )
    try:
        factory = point.load()
        if not callable(factory):
            raise TypeError("the entry point is not a factory")
        builder = factory()
    except Exception as exc:
        raise InventoryError(
            f"{source}: collection {key}: cannot load entry point {point.value!r}: {exc}"
        ) from exc
    if type(builder) is not Extensions:
        raise InventoryError(
            f"{source}: collection {key}: entry point {point.value!r} returned "
            f"{type(builder).__name__}, not an Extensions builder"
        )
    try:
        inventory = builder.describe()
    except Exception as exc:
        raise InventoryError(
            f"{source}: collection {key}: entry point {point.value!r} cannot describe "
            f"its registrations: {exc}"
        ) from exc
    # Core exposes no public accessor for a builder's collection provenance.
    # These are the narrowest existing attributes: the builder's origin, the
    # public rule identities of its inventory, and the per-registration origins
    # of its snapshot, which core's own activation path also validates.
    _check_identity(
        {builder._origin, *((rule.collection, rule.revision) for rule in inventory.rules)},
        declaration,
        point.value,
        source,
    )
    try:
        origins = builder.snapshot(declaration.binding)._origins
    except Exception as exc:
        raise InventoryError(
            f"{source}: collection {key}: entry point {point.value!r} does not support "
            f"binding {declaration.binding!r}: {exc}"
        ) from exc
    _check_identity(origins, declaration, point.value, source)
    return inventory


def _check_identity(
    origins: Iterable[tuple[str, str]],
    declaration: CollectionDeclaration,
    value: str,
    source: str,
) -> None:
    expected = (f"{declaration.namespace}:{declaration.name}", declaration.revision)
    foreign = sorted(
        f"{collection}@{revision}"
        for collection, revision in origins
        if (collection, revision) != expected
    )
    if foreign:
        raise InventoryError(
            f"{source}: collection {declaration.key}: entry point {value!r} declares "
            f"collection {', '.join(foreign)}, not {declaration.key}"
        )


def render_section(inventory: ExtensionInventory) -> str:
    """Return the canonical delimited TOML section for *inventory* (no outer newlines)."""
    return "\n".join(
        [BEGIN_MARKER, INVENTORY_TABLE, *inventory.to_manifest().splitlines(), END_MARKER]
    )


def replace_sections(text: str, sections: Sequence[str], source: str = "<manifest>") -> str:
    """Replace each delimited span with its section, leaving other bytes untouched.

    The k-th span receives the k-th section. A span runs from a line holding
    only the BEGIN marker to a line holding only the END marker; the END
    line's own line ending and every byte outside the spans are kept.

    :raises InventoryError: Markers are missing, duplicated or out of order.
    """
    lines = text.splitlines(keepends=True)
    marks = [
        (number, line.strip())
        for number, line in enumerate(lines, 1)
        if line.strip() in (BEGIN_MARKER, END_MARKER)
    ]
    count = len(sections)
    begins = sum(1 for _, marker in marks if marker == BEGIN_MARKER)
    ends = len(marks) - begins
    if begins != count or ends != count:
        plural = "" if count == 1 else "s"
        raise InventoryError(
            f"{source}: expected {count} BEGIN marker{plural} and {count} END marker{plural} "
            f"for {count} collection{plural}; found {begins} BEGIN and {ends} END"
        )
    for position, (number, marker) in enumerate(marks):
        if position % 2 != (0 if marker == BEGIN_MARKER else 1):
            found = "BEGIN marker" if marker == BEGIN_MARKER else "END marker"
            raise InventoryError(
                f"{source}: line {number}: {found} where "
                f"{'END marker' if marker == BEGIN_MARKER else 'BEGIN marker'} was expected"
            )
    pieces: list[str] = []
    cursor = 0
    for index, section in enumerate(sections):
        begin = marks[2 * index][0] - 1
        end = marks[2 * index + 1][0] - 1
        pieces.append("".join(lines[cursor:begin]))
        pieces.append(section)
        pieces.append(lines[end][len(lines[end].rstrip("\r\n")) :])
        cursor = end + 1
    pieces.append("".join(lines[cursor:]))
    return "".join(pieces)


def _accepted(updated: str, source: str) -> None:
    """Require core's manifest reader to accept the regenerated manifest.

    TOML grammar alone forces the k-th inventory table under the k-th
    collection declaration, so a placement the reader accepts is nested
    correctly; everything else about the manifest is core's to validate.
    """
    try:
        ManifestReader.read(updated.encode("utf-8"), source_id=source)
    except Exception as exc:
        raise InventoryError(f"{source}: generated manifest is rejected: {exc}") from exc


def generate(path: Path) -> ManifestUpdate:
    """Return the current and regenerated text of the manifest at *path*.

    Every declared collection is resolved, validated and rendered before any
    text is replaced, and the regenerated manifest must be accepted by core's
    manifest reader.
    """
    source = str(path)
    current = _read(path)
    declarations = read_declarations(current, source)
    inventories = [load_supplier(declaration, source) for declaration in declarations]
    updated = replace_sections(
        current, [render_section(inventory) for inventory in inventories], source
    )
    _accepted(updated, source)
    return ManifestUpdate(path, current, updated)


def source_manifests() -> list[Path]:
    """Return every source manifest declaring a collection with a registered supplier.

    Candidates are the ``*.toml`` files below any ``manifests`` directory of
    the source package, in path order. A candidate that declares no
    ``pyxsd.bindings.v1`` collection, or none with an ``entry_point``, is not
    generated and is skipped; every collection of a selected manifest must
    name a supplier.
    """
    selected = []
    for path in sorted(SOURCE_PACKAGE.glob("**/manifests/**/*.toml")):
        source = str(path)
        collections = _collections(_parse(_read(path), source), source)
        if collections is not None and _registered(collections):
            selected.append(path)
    return selected


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns a process exit status code.

    ``0`` means every selected manifest is up to date or was rewritten, ``1``
    that ``--check`` found drift, and ``2`` that an input failed; a failure
    writes nothing.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "manifests",
        nargs="*",
        type=Path,
        metavar="MANIFEST",
        help="manifest to update or check (default: every source manifest that "
        "declares a collection with a registered supplier)",
    )
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args(argv)

    updates: list[ManifestUpdate] = []
    errors: list[str] = []
    paths = args.manifests
    try:
        if not paths:
            paths = source_manifests()
    except InventoryError as exc:
        errors.append(f"generate_extension_inventory: {exc}")
    for path in paths:
        try:
            updates.append(generate(path))
        except InventoryError as exc:
            errors.append(f"generate_extension_inventory: {exc}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 2

    status = 0
    for update in updates:
        if update.current == update.updated:
            continue
        if args.check:
            diff = "".join(
                difflib.unified_diff(
                    update.current.splitlines(keepends=True),
                    update.updated.splitlines(keepends=True),
                    fromfile=str(update.path),
                    tofile=f"{update.path} (expected)",
                )
            )
            print(f"{update.path}: generated extension inventory is out of date", file=sys.stderr)
            print(diff, file=sys.stderr, end="")
            status = 1
            continue
        try:
            update.path.write_bytes(update.updated.encode("utf-8"))
        except OSError as exc:
            print(f"generate_extension_inventory: {exc}", file=sys.stderr)
            status = 2
    return status


if __name__ == "__main__":
    raise SystemExit(main())
