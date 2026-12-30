"""Generate or verify the route matrix in ``docs/routes.md``.

Run this from the checkout with the isolated catalog test interpreter that has
the rebuilt ``pyxsd-catalog`` wheel and candidate ``pyxsd`` wheel installed
(see ``CONTRIBUTING.md``). The default mode writes ``docs/routes.md``;
``--check`` writes nothing, prints a unified diff to standard error, and exits
``1`` when the committed document has drifted. Any input or write failure
exits ``2`` and writes nothing.

The document is derived only from installed public declarations: the
discovered catalog's format, transform, provider, requirement, resource,
profile, and formula records, and core's declaration-only
``FormulaPreflight.describe`` for every formula, which enumerates each
formula's complete candidate set (no result-count cap) with structural
eligibility visible. Generation imports no provider or supplier, runs no
probe, reads no resource, and makes no network request, so a candidate that
is blocked in one environment still appears with its declared needs rather
than an environment-specific verdict. The output is deterministic: records
sort by canonical ID, routes by route ID, and the text carries no timestamp,
path, platform, or version detail. No family, provider, or registry is named
here; a new record is documented by being discovered.
"""

from __future__ import annotations

import argparse
import difflib
import sys
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pyxsd.catalog import (
    Catalog,
    CatalogError,
    FormatRecord,
    FormulaPreflight,
    FormulaRecord,
    ProfileRecord,
    ProviderRecord,
    RequirementRecord,
    ResourceCache,
    ResourceRecord,
    SetupRoute,
    TransformRecord,
    VerifiedResourceStore,
)
from pyxsd.pipeline import RoutePlanningError

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "docs" / "routes.md"
_EMPTY = "—"
_Record = TypeVar(
    "_Record",
    FormulaRecord,
    FormatRecord,
    ProfileRecord,
    ProviderRecord,
    RequirementRecord,
    ResourceRecord,
    TransformRecord,
)
_SETUP_EXTRAS = ("package", "extra", "project", "uvx")


@dataclass(frozen=True)
class _FormulaReport:
    """One formula and core's declaration-only routes for it."""

    formula: FormulaRecord
    routes: tuple[SetupRoute, ...]


def discover_catalog() -> Catalog:
    """Return the installed catalog the document is generated from."""
    return Catalog.discover()


def _cell(value: object) -> str:
    """Return *value* as one table cell: collapsed whitespace, escaped pipes."""
    text = "" if value is None else " ".join(str(value).split())
    return text.replace("|", "\\|") or _EMPTY


def _code(identity: object) -> str:
    return f"`{identity}`"


def _codes(identities: Iterable[object]) -> str:
    items = [_code(identity) for identity in identities]
    return ", ".join(items) if items else _EMPTY


def _records(catalog: Catalog, kind: type[_Record]) -> list[_Record]:
    return sorted(
        (record for record in catalog.records.values() if isinstance(record, kind)),
        key=lambda record: str(record.id),
    )


def _table(headers: tuple[str, ...], rows: Iterable[tuple[str, ...]]) -> Iterator[str]:
    yield "| " + " | ".join(headers) + " |"
    yield "| " + " | ".join("---" for _ in headers) + " |"
    for row in rows:
        yield "| " + " | ".join(row) + " |"


def _format_rows(catalog: Catalog, transforms: list[TransformRecord]) -> Iterator[tuple[str, ...]]:
    incoming = {str(record.id): 0 for record in _records(catalog, FormatRecord)}
    outgoing = dict(incoming)
    for transform in transforms:
        outgoing[str(transform.input.to_id())] += 1
        incoming[str(transform.output.to_id())] += 1
    for record in _records(catalog, FormatRecord):
        identity = str(record.id)
        recognized = [
            *(f"namespace {namespace}" for namespace in record.root_namespaces),
            *(f"root {local}" for local in record.root_local_names),
            *(f"member {member}" for member in record.package_members),
        ]
        yield (
            _code(identity),
            _cell(record.description),
            f"`{record.representation}`",
            _cell(record.media_type),
            _codes(record.extensions),
            _codes(recognized),
            _codes(record.suggested_schemas),
            str(incoming[identity]),
            str(outgoing[identity]),
        )


def _mode_cell(transform: TransformRecord) -> str:
    return "<br>".join(
        f"`{mode.transport}`" + (f": {_codes(mode.requirements)}" if mode.requirements else "")
        for mode in transform.modes
    )


def _transform_rows(transforms: list[TransformRecord]) -> Iterator[tuple[str, ...]]:
    for record in transforms:
        quality = [
            item
            for item in (
                f"fidelity `{record.fidelity}`" if record.fidelity else "",
                f"loss `{record.loss}`" if record.loss else "",
                f"cost {record.cost}" if record.cost is not None else "",
            )
            if item
        ]
        yield (
            _code(record.id),
            _cell(record.description),
            f"{_code(record.input.to_id())} → {_code(record.output.to_id())}",
            f"{_code(record.provider.to_id())} · `{record.capability}`",
            _mode_cell(record),
            _codes(record.resources.values()),
            _codes(record.required_bindings),
            _codes(record.guarantees),
            _codes(record.preserves),
            _cell("; ".join(quality)),
        )


def _provider_rows(catalog: Catalog) -> Iterator[tuple[str, ...]]:
    for record in _records(catalog, ProviderRecord):
        requirements = [
            ", ".join(f"{key} {value}" for key, value in sorted(item.items()))
            for item in record.requirements
        ]
        yield (
            _code(record.id),
            f"`{record.kind}`",
            f"`{record.distribution}`",
            f"`{record.entry_point}`",
            _codes(record.capabilities),
            _cell("; ".join(requirements)),
            _cell(record.description),
        )


def _requirement_rows(catalog: Catalog) -> Iterator[tuple[str, ...]]:
    for record in _records(catalog, RequirementRecord):
        requires = ", ".join(f"`{key}` {value}" for key, value in sorted(record.requires.items()))
        setup = [str(record.setup["summary"])]
        channels = record.setup.get("channels")
        if isinstance(channels, Mapping):
            setup.extend(f"{channel}: {command}" for channel, command in sorted(channels.items()))
        setup.extend(f"{key}: {record.setup[key]}" for key in _SETUP_EXTRAS if key in record.setup)
        yield (
            _code(record.id),
            f"`{record.layer}` / `{record.kind}`",
            _cell(requires),
            "<br>".join(_cell(item) for item in setup),
        )


def _profile_rows(catalog: Catalog) -> Iterator[tuple[str, ...]]:
    for record in _records(catalog, ProfileRecord):
        actions = [f"`{action.id}` ({action.kind})" for action in record.actions]
        yield (
            _code(record.id),
            _code(record.source_format.to_id()),
            _cell(", ".join(actions)),
            _codes(record.bindings),
            _codes(record.outputs),
            _cell(record.description),
        )


def _formula_property_rows(record: FormulaRecord) -> Iterator[tuple[str, ...]]:
    yield "Goal", f"{_code(record.input.to_id())} → {_code(record.output.to_id())}"
    yield "Profile", _code(record.profile.to_id()) if record.profile else _EMPTY
    yield "Required bindings", _codes(record.required_bindings)
    yield "Resources", _codes(record.resources.values())
    yield "Guarantees (at least one edge)", _codes(record.guarantees)
    yield "Preserves (every edge)", _codes(record.preserves)
    yield "Shared requirements", _codes(record.requirements)


def _route_rows(routes: tuple[SetupRoute, ...]) -> Iterator[tuple[str, ...]]:
    for route in routes:
        steps = " → ".join(
            f"{_code(step.transform_id)} (`{step.transport}`)" for step in route.steps
        )
        count = len(route.steps)
        eligible = route.state != "ineligible"
        yield (
            _code(route.id),
            f"{'direct' if count == 1 else 'indirect'} ({count} step{'s' if count != 1 else ''})",
            f"`{'eligible' if eligible else 'ineligible'}`",
            f"`{route.state}`",
            steps,
            " → ".join(_code(identity) for identity in route.intermediate_formats),
            _codes(route.resource_ids),
            _cell("; ".join(item.command for item in route.instructions)),
        )


def _resource_rows(catalog: Catalog, reached: dict[str, set[str]]) -> Iterator[tuple[str, ...]]:
    for record in _records(catalog, ResourceRecord):
        users = reached.get(str(record.id))
        if users is None:
            continue
        origin = record.url if record.url else f"package path `{record.path}`"
        yield (
            _code(record.id),
            _cell(record.role),
            _cell(origin),
            _cell(record.media_type),
            _cell(record.license),
            ", ".join(_code(user) for user in sorted(users)),
        )


def _formula_sections(reports: list[_FormulaReport]) -> Iterator[str]:
    for report in reports:
        record = report.formula
        yield f"### {_code(record.id)}"
        yield ""
        if record.description:
            yield _cell(record.description)
            yield ""
        yield from _table(("Property", "Value"), _formula_property_rows(record))
        yield ""
        if report.routes:
            yield from _table(
                (
                    "Route",
                    "Kind",
                    "Eligibility",
                    "Status",
                    "Steps (transport)",
                    "Format path",
                    "Resources",
                    "Structural remediation",
                ),
                _route_rows(report.routes),
            )
        else:
            yield "No route is discovered for this formula."
        yield ""


def render(catalog: Catalog, store: VerifiedResourceStore) -> str:
    """Return the route matrix Markdown for *catalog*.

    Nothing is read from *store*: core's declaration-only preflight needs a
    verified store for construction and never touches it while describing,
    so the result depends on the catalog's records alone.
    """
    transforms = _records(catalog, TransformRecord)
    formulas = _records(catalog, FormulaRecord)
    preflight = FormulaPreflight(catalog, store)
    reports = [_FormulaReport(record, preflight.describe(record).routes) for record in formulas]
    route_count = sum(len(report.routes) for report in reports)
    ineligible = sum(
        1 for report in reports for route in report.routes if route.state == "ineligible"
    )
    reached: dict[str, set[str]] = {}
    for report in reports:
        for route in report.routes:
            for identity in route.resource_ids:
                reached.setdefault(identity, set()).add(str(report.formula.id))
    lines = [
        "# Route matrix",
        "",
        "This document is generated from the installed catalog records by",
        "`python scripts/generate_route_matrix.py`; verify it with",
        "`python scripts/generate_route_matrix.py --check` and never edit it by hand.",
        "It is derived only from declarations: discovery imports no provider or",
        "supplier, runs no probe, reads no resource, and makes no network request.",
        "",
        "Every formula lists every route core discovers for it, with no result-count",
        "cap. **Eligibility** is structural: an `eligible` route satisfies the",
        "formula's ports, profile, bindings, resources, guarantees, and preservation",
        "in every environment; an `ineligible` route names the structural reason and",
        "can never be selected. **Status** is declaration-only: an eligible route is",
        "`declared` here whether or not this environment could run it. Run",
        "`pyxsd catalog check FORMULA --installed-catalogs` for the local `available`",
        "or `blocked` verdict; local readiness never changes eligibility.",
        "",
        "## Summary",
        "",
        *_table(
            ("Kind", "Count"),
            (
                ("Formats", str(len(_records(catalog, FormatRecord)))),
                ("Transform edges", str(len(transforms))),
                ("Providers", str(len(_records(catalog, ProviderRecord)))),
                ("Runtime requirements", str(len(_records(catalog, RequirementRecord)))),
                ("Profiles", str(len(_records(catalog, ProfileRecord)))),
                ("Formulas", str(len(formulas))),
                (
                    "Route candidates",
                    f"{route_count} ({route_count - ineligible} eligible, {ineligible} ineligible)",
                ),
                ("Resources reached by routes", str(len(reached))),
            ),
        ),
        "",
        "## Format nodes",
        "",
        "In and Out count the transform edges that name the format.",
        "",
        *_table(
            (
                "Format",
                "Description",
                "Representation",
                "Media type",
                "Extensions",
                "Recognized by",
                "Suggested schemas",
                "In",
                "Out",
            ),
            _format_rows(catalog, transforms),
        ),
        "",
        "## Transform edges",
        "",
        *_table(
            (
                "Transform",
                "Description",
                "Input → Output",
                "Provider · capability",
                "Modes",
                "Resources",
                "Bindings",
                "Guarantees",
                "Preserves",
                "Quality",
            ),
            _transform_rows(transforms),
        ),
        "",
        "## Providers",
        "",
        *_table(
            (
                "Provider",
                "Kind",
                "Distribution",
                "Entry point",
                "Capabilities",
                "Requirements",
                "Description",
            ),
            _provider_rows(catalog),
        ),
        "",
        "## Runtime requirements",
        "",
        "Setup text is display-only guidance for operators and agents; nothing evaluates it.",
        "",
        *_table(
            ("Requirement", "Layer / kind", "Requires", "Setup"),
            _requirement_rows(catalog),
        ),
        "",
        "## Profiles",
        "",
        *_table(
            ("Profile", "Source format", "Actions", "Bindings", "Outputs", "Description"),
            _profile_rows(catalog),
        ),
        "",
        "## Formulas and discovered routes",
        "",
        *_formula_sections(reports),
        "## Resources reached by routes",
        "",
        "Only content resources in a discovered route's closure appear here; each",
        "names the formulas whose routes reach it.",
        "",
        *_table(
            ("Resource", "Role", "Origin", "Media type", "License", "Reached by"),
            _resource_rows(catalog, reached),
        ),
    ]
    return "\n".join(lines) + "\n"


def _render_installed() -> str:
    catalog = discover_catalog()
    with tempfile.TemporaryDirectory(prefix="pyxsd-catalog-routes-") as temporary:
        return render(catalog, VerifiedResourceStore(ResourceCache(temporary)))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns a process exit status code.

    ``0`` means the document is up to date or was rewritten, ``1`` that
    ``--check`` found drift, and ``2`` that an input or the destination
    failed; a failure writes nothing.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args(argv)

    try:
        expected = _render_installed()
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else None
    except (CatalogError, RoutePlanningError, OSError) as error:
        print(f"generate_route_matrix: {error}", file=sys.stderr)
        return 2
    if current == expected:
        return 0
    if args.check:
        diff = "".join(
            difflib.unified_diff(
                (current or "").splitlines(keepends=True),
                expected.splitlines(keepends=True),
                fromfile=str(TARGET),
                tofile=f"{TARGET} (expected)",
            )
        )
        print(
            f"{TARGET}: generated route matrix is out of date; run "
            "'python scripts/generate_route_matrix.py'",
            file=sys.stderr,
        )
        print(diff, file=sys.stderr, end="")
        return 1
    try:
        TARGET.write_bytes(expected.encode("utf-8"))
    except OSError as error:
        print(f"generate_route_matrix: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
