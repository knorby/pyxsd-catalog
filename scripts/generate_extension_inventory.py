"""Generate or verify the delimited SVG extension inventory section in svg.toml.

Run with the isolated catalog test interpreter that has the rebuilt
``pyxsd-catalog`` wheel and candidate ``pyxsd`` wheel installed. Without flags,
rewrites only the text between the delimited markers in place. With ``--check``,
performs no writes and exits nonzero when the generated section has drifted.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

from pyxsd_catalog.svg.extensions import svg_extensions

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "src" / "pyxsd_catalog" / "manifests" / "svg.toml"
BEGIN_MARKER = "# BEGIN GENERATED SVG EXTENSION INVENTORY"
END_MARKER = "# END GENERATED SVG EXTENSION INVENTORY"
INVENTORY_HEADER = '[extensions."pyxsd.bindings.v1".collections.inventory]'


def render_generated_section() -> str:
    """Return the canonical delimited inventory TOML section (no outer newlines)."""
    fragment = svg_extensions().describe().to_manifest()
    lines = [line for line in fragment.splitlines() if line.strip()]
    body = "\n".join([INVENTORY_HEADER, *lines])
    return f"{BEGIN_MARKER}\n{body}\n{END_MARKER}"


def replace_generated_section(text: str, section: str) -> str:
    """Replace only the delimited span from BEGIN marker start to END marker end.

    Raises ``ValueError`` when markers are missing, duplicated or out of order.
    Characters before ``BEGIN_MARKER`` and after ``END_MARKER`` are untouched.
    """
    first = text.find(BEGIN_MARKER)
    last = text.rfind(BEGIN_MARKER)
    if first == -1 or first != last:
        raise ValueError("expected exactly one BEGIN marker")
    end_first = text.find(END_MARKER)
    end_last = text.rfind(END_MARKER)
    if end_first == -1 or end_first != end_last:
        raise ValueError("expected exactly one END marker")
    if end_first < first:
        raise ValueError("END marker precedes BEGIN marker")
    return text[:first] + section + text[end_first + len(END_MARKER) :]


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns a process exit status code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="manifest file to update or check",
    )
    args = parser.parse_args(argv)

    try:
        current = args.manifest.read_text(encoding="utf-8")
        updated = replace_generated_section(current, render_generated_section())
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"generate_extension_inventory: {exc}", file=sys.stderr)
        return 2

    if args.check:
        if current != updated:
            diff = "".join(
                difflib.unified_diff(
                    current.splitlines(keepends=True),
                    updated.splitlines(keepends=True),
                    fromfile=str(args.manifest),
                    tofile=f"{args.manifest} (expected)",
                )
            )
            print("SVG extension inventory is out of date", file=sys.stderr)
            print(diff, file=sys.stderr, end="")
            return 1
        return 0

    if current != updated:
        try:
            args.manifest.write_text(updated, encoding="utf-8")
        except OSError as exc:
            print(f"generate_extension_inventory: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
