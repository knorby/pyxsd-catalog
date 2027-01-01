"""SVG local geometry and trusted Tiny 1.2 and SVG 2 extensions."""

from .batch import map_points, points_at_lengths, sample
from .curves import (
    arc_cubics,
    bounds,
    curvature,
    derivative,
    elevate,
    flatten,
    normal,
    point,
    split,
    unit_tangent,
)
from .extensions import svg2_extensions, svg_extensions
from .geometry import area, contains_point, local_bounds, point_at_length, total_length
from .instances import instance_paths
from .measure import Measurement, reverse
from .paint import Paint, SpecifiedColor, parse_paint, resolve_paint
from .paths import (
    Arc,
    Command,
    Cubic,
    Line,
    Path,
    Quadratic,
    Segment,
    Subpath,
    normalize,
    parse_commands,
    parse_path,
    path_data,
)
from .primitives import Box, Point, Vector
from .references import (
    Gradient,
    Resources,
    Stop,
    Target,
    analyze_use_references,
    resources,
    rewrite_fragment,
)
from .regions import Hit, centroid, contains, intersections, signed_area
from .shapes import as_path
from .styles import SpecifiedStyle, StyleSnapshot, inspect_styles, styled_path
from .transforms import Affine, format_transform, parse_transform, transform_path
from .units import Length, LengthContext, format_length, parse_length, resolve_length
from .viewport import Coordinates, coordinates, viewport_map

__all__ = [
    "Affine",
    "Arc",
    "Box",
    "Command",
    "Coordinates",
    "Cubic",
    "Gradient",
    "Hit",
    "Length",
    "LengthContext",
    "Line",
    "Measurement",
    "Paint",
    "Path",
    "Point",
    "Quadratic",
    "Resources",
    "Segment",
    "SpecifiedColor",
    "SpecifiedStyle",
    "Stop",
    "StyleSnapshot",
    "Subpath",
    "Target",
    "Vector",
    "analyze_use_references",
    "arc_cubics",
    "area",
    "as_path",
    "bounds",
    "centroid",
    "contains",
    "contains_point",
    "coordinates",
    "curvature",
    "derivative",
    "elevate",
    "flatten",
    "format_length",
    "format_transform",
    "inspect_styles",
    "instance_paths",
    "intersections",
    "local_bounds",
    "map_points",
    "normal",
    "normalize",
    "parse_commands",
    "parse_length",
    "parse_paint",
    "parse_path",
    "parse_transform",
    "path_data",
    "point",
    "point_at_length",
    "points_at_lengths",
    "resolve_length",
    "resolve_paint",
    "resources",
    "reverse",
    "rewrite_fragment",
    "sample",
    "signed_area",
    "split",
    "styled_path",
    "svg2_extensions",
    "svg_extensions",
    "total_length",
    "transform_path",
    "unit_tangent",
    "viewport_map",
]
