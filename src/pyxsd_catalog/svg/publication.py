"""Shared validated SVG Tiny 1.2 drawing boundary for publication adapters.

The family profile ``profile/svg-tiny-1.2@1`` validates ``format/svg@1`` with
``schema/svg-tiny-1.2@1`` (action ``svg-rng``), binds the checked native
:class:`~pyxsd.relaxng.RelaxNGDocument` as ``svg`` from ``svg-rng`` and gates on
``svg-valid``. Bare profile or formula runs select no Python collection and
require no renderer. Callers select T13 policy behavior on ``svg-rng`` through
``extension_policy`` (``off``, ``report`` or ``enforce``) with a host grant for
the SVG collection when checks or methods are enabled.

``static_drawing`` serializes only the authoritative validated lexical tree of
such a document. It never reopens ``document.source`` or parses replacement
input. Beyond grammar validity and enforced-rule verdicts, it accepts a positive
static subset: self-contained SVG shapes, groups, gradients, titles/descriptions
and local ``use`` fragments in the SVG namespace with a bounded finite viewport.
It refuses scripts, event handlers, animation, links, images, foreign or
unsupported elements, CSS ``style`` attributes, external, malformed, unresolved
or ambiguous resource references, non-local paint servers and oversized
viewports before rendering. Unsupported content is rejected, never stripped.
"""

from __future__ import annotations

import hashlib
import math
import re
from io import BytesIO
from typing import TYPE_CHECKING, Literal
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from pyxsd import ExtensionValidationIncompleteError
from pyxsd.catalog import CatalogResourcePolicy
from pyxsd.pipeline import (
    AdapterExecutionError,
    PlanDefinitionError,
    TransformInput,
    Validity,
)
from pyxsd.pipeline.native import RelaxNgValidator
from pyxsd.relaxng import RelaxNGDocument, RelaxNGElement, RelaxNGSchema
from pyxsd.resource_policy import ResourceData

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pyxsd import ExtensionPolicy, Extensions

PROFILE_ID = "catalog:pyxsd.official/profile/svg-tiny-1.2@1"
REQUIREMENT_ID = "catalog:pyxsd.official/requirement/svg-tiny-1.2@1"

__all__ = [
    "PROFILE_ID",
    "REQUIREMENT_ID",
    "drawing_from_input",
    "drawing_viewport",
    "static_drawing",
    "svg_rng_factory",
]

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_XML_NS = "http://www.w3.org/XML/1998/namespace"

_ARCHIVE_ID = "catalog:pyxsd.official/resource/svg-tiny-1.2@2008-12-22"
_ARCHIVE_URL = "https://www.w3.org/TR/2008/REC-SVGTiny12-20081222/REC-SVGTiny12-20081222.zip"
_ENTRY = "REC-SVGTiny12-20081222/relaxng/Tiny-1.2.rng"
_DRIVER_SHA256 = "e9048dbaa193573d3244a3c652a9a13c2be551990577d28c08d53448115d10e7"
_MEMBER_IDENTITY = f"{urljoin(_ARCHIVE_URL, _ENTRY)}#{_ARCHIVE_ID}"
_MEMBER_PREFIX = urljoin(_ARCHIVE_URL, ".")

# Documented resource bounds for the positive static subset.
_MAX_VIEWPORT = 16_384.0
_MAX_COORD = 10_000_000.0
_MAX_ELEMENTS = 20_000
_MAX_EXPANSIONS = 50_000
_MAX_ATTR_TEXT = 262_144
_MAX_OUTPUT_BYTES = 16 * 1024 * 1024

_ALLOWED_ELEMENTS = frozenset(
    (
        "svg",
        "g",
        "defs",
        "title",
        "desc",
        "use",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "path",
        "linearGradient",
        "radialGradient",
        "stop",
    )
)
_ALLOWED_ATTRS = frozenset(
    (
        "id",
        "width",
        "height",
        "viewBox",
        "preserveAspectRatio",
        "x",
        "y",
        "x1",
        "x2",
        "y1",
        "y2",
        "cx",
        "cy",
        "r",
        "rx",
        "ry",
        "points",
        "d",
        "transform",
        "gradientUnits",
        "spreadMethod",
        "offset",
        "stop-color",
        "stop-opacity",
        "fill",
        "fill-opacity",
        "fill-rule",
        "stroke",
        "stroke-width",
        "stroke-opacity",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "stroke-dasharray",
        "stroke-dashoffset",
        "color",
        "display",
        "visibility",
        "color-rendering",
        "shape-rendering",
    )
)
_URL_PAINT_ATTRS = frozenset(("fill", "stroke"))
_COLOR_ATTRS = frozenset(("stop-color", "color"))
_SHAPE_LENGTH_ATTRS = frozenset(
    ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2")
)
_TEXT_LIST_ATTRS = frozenset(("d", "points"))
_PAINT_SERVER_TAGS = frozenset(("linearGradient", "radialGradient"))

_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_PX_LENGTH_RE = re.compile(f"({_NUMBER})(px)?")
_SHAPE_LENGTH_RE = re.compile(f"({_NUMBER})(?:px|%)?")
_URL_FUNC_RE = re.compile(r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^()'\"]*))\s*\)", re.IGNORECASE)
_HEX_OR_RGB_RE = re.compile(
    r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})|"
    r"rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)|"
    r"rgb\(\s*\d+%\s*,\s*\d+%\s*,\s*\d+%\s*\)"
)
# Basic and common CSS named colors (no scripts, URLs or functional notation).
_NAMED_COLORS = frozenset(
    (
        "aliceblue",
        "black",
        "blue",
        "brown",
        "cyan",
        "darkblue",
        "darkgray",
        "darkgreen",
        "darkgrey",
        "darkred",
        "dimgray",
        "dimgrey",
        "gold",
        "gray",
        "green",
        "grey",
        "indigo",
        "ivory",
        "khaki",
        "lavender",
        "lightgray",
        "lightgreen",
        "lightgrey",
        "lime",
        "magenta",
        "maroon",
        "navy",
        "olive",
        "orange",
        "pink",
        "plum",
        "purple",
        "red",
        "silver",
        "teal",
        "transparent",
        "violet",
        "white",
        "yellow",
    )
)


class _SchemaStream(BytesIO):
    """Named binary stream retaining the verified schema resource identity."""

    def __init__(self, content: bytes, name: str) -> None:
        super().__init__(content)
        self.name = name


class _ArchiveMemberPolicy(CatalogResourcePolicy):
    """Delegate catalog reads while anchoring base-less archive member URLs.

    Core's RELAX NG loader resolves some archive-relative includes to absolute
    member URLs and calls ``read(url, base=None)``. The pinned SVG archive URL
    space belongs to one catalog archive record; supplying that member's base
    identity binds the lookup to the same verified archive bytes offline.
    """

    __slots__ = ()

    def __init__(self, policy: CatalogResourcePolicy) -> None:
        super().__init__(
            policy.catalog,
            policy.policy,
            store=policy.store,
            fetch_mode=policy.fetch_mode,
            location_resolver=policy.location_resolver,
        )

    def read(self, source: str, *, base: str | None, purpose: object):
        if base is None and source.startswith(_MEMBER_PREFIX):
            return super().read(source, base=_MEMBER_IDENTITY, purpose=purpose)
        return super().read(source, base=base, purpose=purpose)


def svg_rng_factory(
    *,
    resource: ResourceData,
    options: Mapping[str, object],
    resource_policy: object,
    document: object,
    extensions: Extensions | None = None,
    extension_policy: ExtensionPolicy | Literal["off"] | None = None,
) -> RelaxNgValidator:
    """Compile the pinned SVG Tiny 1.2 grammar for a pipeline ``rng`` action.

    This is a public ``SchemaFactory`` implementation for ``ActionAdapterRegistry``
    ``schemas={"rng": svg_rng_factory}`` so profile or formula routes compile the
    W3C archive entry against the pipeline's verified store and offline resource
    policy, including all 36 relative includes. Requested catalog ``extensions``
    and ``extension_policy`` from T13 selection are passed directly to
    :meth:`~pyxsd.relaxng.RelaxNGSchema.compile`; bare runs pass neither. It performs
    no downloads and no renderer imports.

    :param resource: Verified schema resource bytes supplied by the pipeline.
    :param options: Action schema options; must be empty.
    :param resource_policy: Pipeline ``CatalogResourcePolicy`` (or offline wrapper).
    :param document: Pipeline document retained by the ``SchemaFactory`` protocol;
        unused because compilation depends only on verified schema bytes.
    :param extensions: Optional resolved ``Extensions`` registry from T13 selection.
    :param extension_policy: Optional ``ExtensionPolicy`` or ``"off"`` from T13.
    :returns: A ``RelaxNgValidator`` over the compiled pinned grammar.
    :raises TypeError: ``resource_policy`` is not a ``CatalogResourcePolicy``.
    :raises PlanDefinitionError: ``options`` is non-empty or ``resource.content``
        is not the pinned SVG Tiny 1.2 RELAX NG driver member.
    """
    if not isinstance(resource_policy, CatalogResourcePolicy):
        raise TypeError("svg_rng_factory requires a CatalogResourcePolicy resource_policy")
    if options:
        raise PlanDefinitionError("svg_rng: unsupported schema options")
    if hashlib.sha256(resource.content).hexdigest() != _DRIVER_SHA256:
        raise PlanDefinitionError("svg_rng: resource is not the pinned SVG Tiny 1.2 driver")
    policy = _ArchiveMemberPolicy(resource_policy)
    with _SchemaStream(resource.content, resource.source_id) as stream:
        schema = RelaxNGSchema.compile(
            stream,
            syntax="xml",
            resource_policy=policy,
            extensions=extensions,
            extension_policy=extension_policy,
        )
    return RelaxNgValidator(schema)


def _split_clark(name: str) -> tuple[str, str]:
    if name.startswith("{"):
        namespace, _, local = name[1:].partition("}")
        return namespace, local
    return "", name


def _local_fragment(value: str) -> str:
    parts = urlsplit(value)
    if (parts.scheme, parts.netloc, parts.path, parts.query) != ("", "", "", ""):
        raise ValueError(f"resource reference is not a local fragment: {value!r}")
    fragment = parts.fragment
    if value != f"#{fragment}":
        raise ValueError(f"malformed local fragment reference: {value!r}")
    if _ID_RE.fullmatch(fragment) is None:
        raise ValueError(f"malformed local fragment reference: {value!r}")
    return fragment


def _is_color_value(value: str) -> bool:
    if value in ("none", "currentColor"):
        return True
    if value.lower() in _NAMED_COLORS:
        return True
    return _HEX_OR_RGB_RE.fullmatch(value) is not None


def _check_paint(value: str, id_index: dict[str, list[RelaxNGElement]]) -> None:
    match = _URL_FUNC_RE.fullmatch(value.strip())
    if match is None:
        if not _is_color_value(value.strip()):
            raise ValueError(f"unsupported static paint value: {value!r}")
        return
    inner = match.group(1)
    if inner is None:
        inner = match.group(2)
    if inner is None:
        inner = match.group(3)
    fragment = _local_fragment(inner)
    candidates = id_index.get(fragment, ())
    if len(candidates) != 1:
        raise ValueError(f"paint server fragment is unresolved or ambiguous: #{fragment}")
    _, target_local = _split_clark(candidates[0]._name_)
    if target_local not in _PAINT_SERVER_TAGS:
        raise ValueError(f"paint server fragment does not target a gradient: #{fragment}")


def _viewport_length(raw: str | None, label: str) -> float:
    if raw is None:
        raise ValueError(f"root svg viewport requires {label}")
    match = _PX_LENGTH_RE.fullmatch(raw.strip())
    if match is None:
        raise ValueError(f"root viewport {label} must be a unitless or px number: {raw!r}")
    value = float(match.group(1))
    if not math.isfinite(value):
        raise ValueError(f"root viewport {label} must be finite: {raw!r}")
    if value <= 0:
        raise ValueError(f"root viewport {label} must be positive: {raw!r}")
    if value > _MAX_VIEWPORT:
        raise ValueError(f"root viewport {label} exceeds the static limit: {raw!r}")
    return value


def _check_shape_number(raw: str) -> None:
    match = _SHAPE_LENGTH_RE.fullmatch(raw.strip())
    if match is None:
        raise ValueError(f"unsupported shape length syntax: {raw!r}")
    value = float(match.group(1))
    if not math.isfinite(value):
        raise ValueError(f"shape length must be finite: {raw!r}")
    if abs(value) > _MAX_COORD:
        raise ValueError(f"shape length exceeds the coordinate bound: {raw!r}")


def _check_viewport(root: RelaxNGElement) -> None:
    _viewport_length(root.attributes.get("width"), "width")
    _viewport_length(root.attributes.get("height"), "height")
    view_box = root.attributes.get("viewBox")
    if view_box is None:
        return
    tokens = re.split(r"[,\s]+", view_box.strip())
    if len(tokens) != 4:
        raise ValueError("viewBox must have exactly four numbers")
    values = tuple(float(token) for token in tokens)
    for number in values:
        if not math.isfinite(number):
            raise ValueError("viewBox numbers must be finite")
    if min(values[2], values[3]) <= 0:
        raise ValueError("viewBox width and height must be positive")
    if max(abs(values[0]), abs(values[1])) > _MAX_COORD:
        raise ValueError("viewBox origin exceeds the coordinate bound")
    if max(values[2], values[3]) > _MAX_VIEWPORT:
        raise ValueError("viewBox extent exceeds the static viewport limit")


def _bounded_expansion(root: RelaxNGElement, use_targets: dict[int, RelaxNGElement]) -> None:
    budget = _MAX_EXPANSIONS
    stack = [root]
    while stack:
        node = stack.pop()
        budget -= 1
        if budget < 0:
            raise ValueError("local use reference expansion exceeds the static limit")
        target = use_targets.get(id(node))
        if target is not None:
            stack.append(target)
        stack.extend(node.children)


def _check_tree(root: RelaxNGElement) -> None:
    elements: list[RelaxNGElement] = []
    id_index: dict[str, list[RelaxNGElement]] = {}
    stack = [root]
    while stack:
        node = stack.pop()
        elements.append(node)
        if len(elements) > _MAX_ELEMENTS:
            raise ValueError("drawing exceeds the static element count limit")
        namespace, local = _split_clark(node._name_)
        if namespace != _SVG_NS:
            raise ValueError(f"only SVG namespace elements are supported, got {namespace!r}")
        if local not in _ALLOWED_ELEMENTS:
            raise ValueError(f"SVG element {local!r} is outside the static drawing subset")
        node_id = node.attributes.get("id")
        if node_id is not None:
            id_index.setdefault(node_id, []).append(node)
        children = node.children
        if children:
            stack.extend(reversed(children))

    use_targets: dict[int, RelaxNGElement] = {}
    for node in elements:
        _, local = _split_clark(node._name_)
        for attr_name, value in node.attributes.items():
            attr_ns, attr_local = _split_clark(attr_name)
            if attr_ns == _XLINK_NS:
                if (local, attr_local) != ("use", "href"):
                    raise ValueError(f"unsupported xlink attribute {attr_local!r} on {local}")
                fragment = _local_fragment(value)
                candidates = id_index.get(fragment, ())
                if len(candidates) != 1:
                    raise ValueError(f"local use fragment is unresolved or ambiguous: {value!r}")
                use_targets[id(node)] = candidates[0]
                continue
            if attr_ns == _XML_NS:
                if attr_local != "space":
                    raise ValueError(f"unsupported xml attribute {attr_local!r}")
                continue
            if attr_ns != "":
                raise ValueError(f"unsupported attribute namespace {attr_ns!r}")
            if attr_local not in _ALLOWED_ATTRS:
                raise ValueError(f"attribute {attr_local!r} is outside the static subset")
            if attr_local in _URL_PAINT_ATTRS:
                _check_paint(value, id_index)
            if attr_local in _COLOR_ATTRS and not _is_color_value(value.strip()):
                raise ValueError(f"unsupported color value: {value!r}")
            if attr_local in _SHAPE_LENGTH_ATTRS:
                _check_shape_number(value)
            if attr_local in _TEXT_LIST_ATTRS and len(value) > _MAX_ATTR_TEXT:
                raise ValueError(f"{attr_local} attribute exceeds the static size limit")

    _bounded_expansion(root, use_targets)


def static_drawing(document: RelaxNGDocument) -> bytes:
    """Serialize the checked static SVG tree of a validated document to UTF-8.

    The document must be a current, valid :class:`~pyxsd.relaxng.RelaxNGDocument`
    parsed by the pinned ``schema/svg-tiny-1.2@1`` closure. Grammar errors and
    enforced additive-rule violations raise before serialization; ``report``
    findings never change the grammar verdict. Serialization reads
    ``document.root`` directly (never ``document.source``) and preserves SVG
    namespaces, ``viewBox``, paint, transforms, local fragments and aspect ratio,
    with no generator comments, branding or schema-added metadata. The positive
    static subset and resource bounds are documented at module level.

    :param document: Checked RELAX NG document from ``svg-rng`` binding (or a
        direct parse of the pinned SVG Tiny 1.2 schema).
    :returns: UTF-8 encoded ``<svg ...>...</svg>`` XML bytes for PNG or PDF adapters.
    :raises TypeError: ``document`` is not a ``RelaxNGDocument``.
    :raises ValidationError: Base grammar validation or enforced rules failed.
    :raises ExtensionValidationIncompleteError: Document or rule evidence is stale
        or a mandatory rule evaluation did not complete.
    :raises ValueError: The grammar is not the pinned SVG Tiny 1.2 closure or the
        drawing is outside the supported static subset or resource bounds.
    """
    if not isinstance(document, RelaxNGDocument):
        raise TypeError("document must be a RelaxNGDocument")
    if not document.interpretations_current:
        raise ExtensionValidationIncompleteError(
            "document interpretations are stale; revalidate before rendering"
        )
    document.validation.require_valid()
    digests = tuple(item.content_sha256 for item in document.schema.dependencies)
    if _DRIVER_SHA256 not in digests:
        raise ValueError("document was not validated by the pinned SVG Tiny 1.2 grammar")
    root = document.root
    _check_viewport(root)
    _check_tree(root)
    data = document.to_string().encode("utf-8")
    if len(data) > _MAX_OUTPUT_BYTES:
        raise ValueError("serialized static drawing exceeds the byte size limit")
    return data


def drawing_viewport(svg_bytes: bytes) -> tuple[float, float]:
    """Return the positive finite root viewport ``(width, height)`` in CSS pixels.

    Reads ``width`` and ``height`` from serialized SVG bytes (such as
    :func:`static_drawing` output) under the static subset's unitless-or-px
    viewport rules so callers can size a print page with matching aspect ratio.

    :param svg_bytes: UTF-8 SVG XML bytes.
    :returns: Root viewport width and height as positive floats.
    :raises ValueError: Either dimension is missing, non-unitless/px, nonfinite,
        nonpositive, or above the static viewport bound.
    :raises xml.etree.ElementTree.ParseError: ``svg_bytes`` is not well-formed XML.
    """
    root = ElementTree.fromstring(svg_bytes)
    return (
        _viewport_length(root.attrib.get("width"), "width"),
        _viewport_length(root.attrib.get("height"), "height"),
    )


def _binding_view_error(message: str) -> AdapterExecutionError:
    return AdapterExecutionError(message, adapter_id="svg-publication", reason="view")


def drawing_from_input(input: TransformInput) -> bytes:
    """Verify the T14 ``svg`` binding on ``input`` and serialize its checked tree.

    Ownership is verified through the T14 binding contract before calling
    :func:`static_drawing`: ``input.bindings['svg']`` must be a valid
    ``BindingView`` from ``svg-rng`` whose ``bound_document`` is the exact checked
    native document in its ``validated_view`` (same ``checked_document``,
    ``schema_pool`` and captured XDM snapshot), produced from ``input.document``
    provenance, with current interpretations. The serialized bytes always come
    from ``bound_document.root``, never from ``input.document`` or a path.

    :param input: Transform adapter input carrying the profile's ``svg`` binding.
    :returns: Checked UTF-8 SVG bytes from :func:`static_drawing`.
    :raises TypeError: ``input`` is not a ``TransformInput``.
    :raises AdapterExecutionError: The ``svg`` binding is missing, invalid,
        foreign, mismatched, unverified or stale for ``input.document``.
    :raises ValidationError: The bound document failed grammar or enforced checks.
    :raises ValueError: The bound drawing is outside the supported static subset.
    """
    if not isinstance(input, TransformInput):
        raise TypeError("input must be a TransformInput")
    binding = input.bindings.get("svg")
    if binding is None:
        raise _binding_view_error("TransformInput lacks the required svg binding")
    if binding.source_action != "svg-rng":
        raise _binding_view_error("svg binding did not originate from svg-rng")
    if binding.validity is not Validity.VALID:
        raise _binding_view_error("svg binding is not valid")
    document = binding.bound_document
    if not isinstance(document, RelaxNGDocument):
        raise _binding_view_error("svg binding lacks a RelaxNGDocument bound_document")
    if not document.interpretations_current:
        raise _binding_view_error("svg bound_document interpretations are stale")
    view = binding.validated_view
    if view is None:
        raise _binding_view_error("svg binding lacks its T14 validated_view")
    if view.action_id != "svg-rng":
        raise _binding_view_error("svg binding validated_view is not svg-rng")
    if view.checked_document is not document:
        raise _binding_view_error("svg binding bound_document differs from checked_document")
    if view.schema_pool is not document.schema:
        raise _binding_view_error("svg binding schema differs from validated_view schema")
    if view.source is not input.document.provenance:
        raise _binding_view_error("svg binding was validated from another input document")
    if document.to_xdm() is not view.xdm:
        raise _binding_view_error("svg bound_document does not match the validated XDM view")
    return static_drawing(document)
