"""Named SVG Tiny 1.2 additive rules and actionable diagnostic guidance.

``negative_dimensions_rule`` runs on lexical evidence so negative dimensions are
reported independently of grammar verdicts. ``circular_use`` checks document-wide
local ``use`` relationships on current typed evidence, never fetching external
references. Neither rule alters ``doc.report`` or the grammar verdict.
"""

from __future__ import annotations

import re
from typing import Any

from pyxsd import XmlView, lexical_attribute, validation_rule
from pyxsd.nodes import expanded_name
from pyxsd.validation import IssueSeverity, ValidationIssue
from pyxsd_catalog.svg.references import analyze_use_references

_SHAPES_SPEC_LINK = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/shapes.html"
_USE_SPEC_LINK = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/struct.html#UseElement"
_USE_GUIDANCE = "Change one reference so it no longer points back to its containing group."
_NEGATIVE_GUIDANCE = "Set non-negative unitless length values for shape dimensions and radii."

_SHAPE_DIMENSION_ATTRS: dict[str, tuple[str, ...]] = {
    "rect": ("width", "height", "rx", "ry"),
    "circle": ("r",),
    "ellipse": ("rx", "ry"),
}
_LEADING_NUMBER_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")

_UNRESOLVED_DIAGNOSTICS: dict[str, tuple[str, str, str]] = {
    "ambiguous": (
        "circular-use-ambiguous",
        "Local fragment reference resolves to multiple elements with the same id.",
        "Rename or remove duplicate id values so each fragment resolves to one element.",
    ),
    "unresolved": (
        "circular-use-unresolved",
        "Local fragment reference does not match any element id in the document.",
        "Point xlink:href at an existing local element id or remove the reference.",
    ),
    "malformed": (
        "circular-use-malformed",
        "Malformed local fragment reference in xlink:href.",
        "Use a well-formed #fragment identifier without whitespace or extra # characters.",
    ),
    "external": (
        "circular-use-external",
        "External reference is outside local use-cycle scope and was not followed.",
        "Inline referenced content locally to check use cycles offline without external fetches.",
    ),
}

__all__ = ["circular_use", "negative_dimensions_rule"]


@validation_rule("negative-dimensions", requires="lexical")
def negative_dimensions_rule(receiver: Any) -> list[ValidationIssue]:
    """Return a finding when a shape receiver has negative lexical dimensions.

    Accepts a direct XML element or an :class:`~pyxsd.XmlView` shape receiver.
    Recognizes ``rect`` (``width``, ``height``, ``rx``, ``ry``), ``circle``
    (``r``) and ``ellipse`` (``rx``, ``ry``) by local element name. Values with a
    negative leading numeric prefix are reported even with a trailing unit.
    """
    is_view = isinstance(receiver, XmlView)
    node = receiver.node if is_view else receiver
    expanded = receiver.name if is_view else expanded_name(node)
    local = expanded.rsplit("}", 1)[-1]
    observed: dict[str, str] = {}
    for attribute in _SHAPE_DIMENSION_ATTRS.get(local, ()):
        raw = lexical_attribute(node, attribute)
        if raw is None:
            continue
        match = _LEADING_NUMBER_RE.match(raw.strip())
        if match is None:
            continue
        if float(match.group(0)) < 0.0:
            observed[attribute] = raw
    if not observed:
        return []
    listed = ", ".join(f"{key}={value}" for key, value in sorted(observed.items()))
    return [
        ValidationIssue(
            IssueSeverity.ERROR,
            "negative-dimensions",
            f"Negative SVG {local} dimension values: {listed}.",
            location=None,
            location_precision="exact",
            details={
                "negative": sorted(observed),
                "observed": observed,
                "expected": "non-negative finite unitless dimensions and radii",
                "link": _SHAPES_SPEC_LINK,
                "section": "9.2-9.4",
                "guidance": _NEGATIVE_GUIDANCE,
                "remediation": _NEGATIVE_GUIDANCE,
            },
        )
    ]


@validation_rule("circular-use")
def circular_use(document: Any) -> list[ValidationIssue]:
    """Return local ``use`` cycle errors and non-proven reference warnings.

    Proven cycles produce ``"circular-use"`` errors located on the closing
    ``xlink:href`` attribute with the resolved ``#id`` chain, related referencing
    edges, the SVG Tiny 1.2 section 5.6 link and remediation guidance. Ambiguous,
    unresolved, malformed and external references produce warnings and never
    count as proven cycle violations. No external reference is fetched.
    """
    analysis = analyze_use_references(document)
    issues: list[ValidationIssue] = []
    for cycle in analysis.cycles:
        chain_text = " → ".join(cycle.chain)
        issues.append(
            ValidationIssue(
                IssueSeverity.ERROR,
                "circular-use",
                f"Circular local use reference chain {chain_text} (SVG Tiny 1.2 section 5.6).",
                location=cycle.primary_location,
                location_precision="exact",
                related_locations=cycle.related_locations,
                details={
                    "chain": list(cycle.chain),
                    "observed": chain_text,
                    "expected": "acyclic local use references",
                    "link": _USE_SPEC_LINK,
                    "section": "5.6",
                    "guidance": _USE_GUIDANCE,
                    "remediation": _USE_GUIDANCE,
                },
            )
        )
    for item in analysis.unresolved:
        code, summary, guidance = _UNRESOLVED_DIAGNOSTICS[item.kind]
        issues.append(
            ValidationIssue(
                IssueSeverity.WARNING,
                code,
                summary,
                location=item.location,
                location_precision="exact",
                related_locations=item.related_locations,
                details={
                    "resolution": item.kind,
                    "observed": item.fragment,
                    "expected": "unambiguous same-document #fragment reference",
                    "link": _USE_SPEC_LINK,
                    "section": "5.6",
                    "guidance": guidance,
                    "remediation": guidance,
                },
            )
        )
    return issues
