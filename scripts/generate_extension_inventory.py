"""Generate or verify delimited extension inventory sections in family manifests.

Run with the isolated catalog test interpreter that has the rebuilt
``pyxsd-catalog`` wheel and candidate ``pyxsd`` wheel installed. Without flags,
rewrites only the text between the selected family's delimited markers in
place. With ``--check``, performs no writes and exits nonzero when the
generated section has drifted. ``--family`` defaults to ``svg`` for backward
compatibility; pass ``--family ubl`` for the UBL collection in
``ubl/manifests/operations.toml`` or ``--family pandoc`` for the Pandoc XML
AST collection in ``pandoc/manifests/operations.toml``.
"""

from __future__ import annotations

import argparse
import difflib
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "svg" / "manifests" / "operations.toml"
UBL_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "ubl" / "manifests" / "operations.toml"
PANDOC_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "pandoc" / "manifests" / "operations.toml"
BEGIN_MARKER = "# BEGIN GENERATED SVG EXTENSION INVENTORY"
END_MARKER = "# END GENERATED SVG EXTENSION INVENTORY"
UBL_BEGIN_MARKER = "# BEGIN GENERATED UBL EXTENSION INVENTORY"
UBL_END_MARKER = "# END GENERATED UBL EXTENSION INVENTORY"
PANDOC_BEGIN_MARKER = "# BEGIN GENERATED PANDOC EXTENSION INVENTORY"
PANDOC_END_MARKER = "# END GENERATED PANDOC EXTENSION INVENTORY"
INVENTORY_HEADER = '[extensions."pyxsd.bindings.v1".collections.inventory]'

_FAMILIES = {
    "svg": (
        "pyxsd_catalog.svg.extensions",
        "svg_extensions",
        DEFAULT_MANIFEST,
        BEGIN_MARKER,
        END_MARKER,
    ),
    "ubl": (
        "pyxsd_catalog.ubl.extensions",
        "ubl_extensions",
        UBL_MANIFEST,
        UBL_BEGIN_MARKER,
        UBL_END_MARKER,
    ),
    "pandoc": (
        "pyxsd_catalog.pandoc.extensions",
        "pandoc_extensions",
        PANDOC_MANIFEST,
        PANDOC_BEGIN_MARKER,
        PANDOC_END_MARKER,
    ),
}


def render_generated_section(family: str = "svg") -> str:
    """Return the canonical delimited inventory TOML section (no outer newlines).

    :param family: ``"svg"``, ``"ubl"`` or ``"pandoc"``.
    :raises KeyError: Unknown family name.
    """
    module_name, factory_name, _manifest, begin, end = _FAMILIES[family]
    factory = getattr(importlib.import_module(module_name), factory_name)
    fragment = factory().describe().to_manifest()
    lines = [line for line in fragment.splitlines() if line.strip()]
    body = "\n".join([INVENTORY_HEADER, *lines])
    return f"{begin}\n{body}\n{end}"


def replace_generated_section(
    text: str,
    section: str,
    *,
    begin: str = BEGIN_MARKER,
    end: str = END_MARKER,
) -> str:
    """Replace only the delimited span from *begin* start to *end* end.

    Raises ``ValueError`` when markers are missing, duplicated or out of order.
    Characters before *begin* and after *end* are untouched.
    """
    first = text.find(begin)
    last = text.rfind(begin)
    if first == -1 or first != last:
        raise ValueError("expected exactly one BEGIN marker")
    end_first = text.find(end)
    end_last = text.rfind(end)
    if end_first == -1 or end_first != end_last:
        raise ValueError("expected exactly one END marker")
    if end_first < first:
        raise ValueError("END marker precedes BEGIN marker")
    return text[:first] + section + text[end_first + len(end) :]


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns a process exit status code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    parser.add_argument(
        "--family",
        choices=tuple(_FAMILIES),
        default="svg",
        help="extension family to update or check (default: svg)",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="manifest file to update or check (defaults to the family's manifest)",
    )
    args = parser.parse_args(argv)
    _module, _factory, default_manifest, begin, end = _FAMILIES[args.family]
    manifest_path = default_manifest if args.manifest is None else args.manifest

    try:
        current = manifest_path.read_text(encoding="utf-8")
        section = render_generated_section(args.family)
        updated = replace_generated_section(current, section, begin=begin, end=end)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"generate_extension_inventory: {exc}", file=sys.stderr)
        return 2

    if args.check:
        if current != updated:
            diff = "".join(
                difflib.unified_diff(
                    current.splitlines(keepends=True),
                    updated.splitlines(keepends=True),
                    fromfile=str(manifest_path),
                    tofile=f"{manifest_path} (expected)",
                )
            )
            print(f"{args.family.upper()} extension inventory is out of date", file=sys.stderr)
            print(diff, file=sys.stderr, end="")
            return 1
        return 0

    if current != updated:
        try:
            manifest_path.write_text(updated, encoding="utf-8")
        except OSError as exc:
            print(f"generate_extension_inventory: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
