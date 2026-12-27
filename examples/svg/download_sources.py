"""Fetch and verify the pinned SVG Tiny 1.2 archive into the verified cache.

This is the only example command that may use the network. It checks every
pin in ``sources.toml`` against the installed catalog record, then acquires
the schema's declared closure explicitly through the public
``Catalog.schema_source(...).fetch()`` interface. Re-running it with the same
cache root reuses already verified bytes without network access unless
``--refresh`` (or its ``--force`` alias) is requested.
"""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

from pyxsd.catalog import Catalog

__all__ = ["main"]


def main(argv: list[str] | None = None) -> int:
    """Fetch the pinned SVG schema closure and verify it against ``sources.toml``.

    :param argv: Optional CLI arguments (defaults to ``sys.argv[1:]``).
    :returns: ``0`` after every selected resource is verified and cached.
    :raises ValueError: A ``sources.toml`` pin disagrees with the installed record.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-root", default=".cache", help="verified resource cache root")
    parser.add_argument(
        "--refresh", action="store_true", help="re-fetch pinned bytes even when already cached"
    )
    parser.add_argument(
        "--force", action="store_true", help="alias for --refresh (re-fetch and re-verify)"
    )
    args = parser.parse_args(argv)

    sources_path = Path(__file__).resolve().with_name("sources.toml")
    entry = tomllib.loads(sources_path.read_text(encoding="utf-8"))["svg-schema"]

    catalog = Catalog.discover()
    record = catalog.get(entry["resource"])
    expected = {
        "url": entry["origin"],
        "sha256": entry["sha256"],
        "entry_sha256": entry["entry_sha256"],
        "byte_size": entry["byte_size"],
        "archive_entry": entry["entry"],
    }
    for field, value in expected.items():
        actual = getattr(record, field)
        if actual != value:
            raise ValueError(f"{entry['resource']} {field} mismatch: {actual!r} != {value!r}")
    if str(catalog.get(entry["schema"]).id) != entry["schema"]:
        raise ValueError(f"unexpected schema record identity: {entry['schema']}")

    source = catalog.schema_source(entry["schema"], cache_root=args.cache_root)
    views = source.fetch(refresh=bool(args.refresh or args.force))
    if [str(view.record_id) for view in views] != [entry["resource"]]:
        raise RuntimeError(
            f"unexpected fetched resource closure: {[str(v.record_id) for v in views]}"
        )
    for view in views:
        print(
            f"verified: {view.record_id} entry_sha256={view.digest} "
            f"source_sha256={view.source_digest} cache_root={args.cache_root}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
