"""Render a validated SVG drawing offline through the discovered PNG or PDF route.

Uses ``Pipeline.routes`` and ``Pipeline.run_route`` over the installed catalog.
The formula names only a goal (validated static SVG to PNG or PDF); the planner
discovers every atomic edge chain that satisfies it and the caller selects one
candidate by its returned route ID. Execution is always offline against the
verified store (``FetchMode.OFFLINE``): nothing is downloaded or installed, no
output file is written unless the selected route finishes with
``Validity.VALID``, and a blocked gate or a failed route never falls back to
another renderer or output format.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from pyxsd import ExtensionPolicy
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    ExtensionGrant,
    FetchMode,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
)
from pyxsd.pipeline import (
    AdapterContext,
    BinaryFileSink,
    DocumentProvenance,
    FileDestination,
    FormatRef,
    Pipeline,
    PipelineDocument,
    PipelineExecutionError,
    SourceRef,
    Validity,
)
from pyxsd.providers import ProviderRegistry
from pyxsd.remote import RemoteResourcePolicy
from pyxsd.xdm import XdmDocument

__all__ = ["main"]

NS = "catalog:pyxsd-catalog"
SVG_FORMAT = FormatRef(
    "image/svg+xml", catalog_id=f"{NS}/format/svg@1", representation="xdm-document"
)
COLLECTION_KEY = "pyxsd-catalog:svg@1"
ENTRY_VALUE = "pyxsd_catalog.svg.extensions:svg_extensions"
TRUST_VALUE = f"{COLLECTION_KEY}={ENTRY_VALUE}"

JOBS = {
    "png": {
        "target": FormatRef("image/png", catalog_id=f"{NS}/format/png@1", representation="binary"),
        "formula": f"{NS}/formula/svg-png@1",
    },
    "pdf": {
        "target": FormatRef(
            "application/pdf", catalog_id=f"{NS}/format/pdf@1", representation="binary"
        ),
        "formula": f"{NS}/formula/svg-pdf@1",
    },
}


def main(argv: list[str] | None = None) -> int:
    """Render one selected SVG job offline and write the output only on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True, choices=("png", "pdf"))
    parser.add_argument("--input", default=str(Path(__file__).resolve().with_name("drawing.svg")))
    parser.add_argument("--output", required=True, help="explicit output file path")
    parser.add_argument("--cache-root", default=".cache")
    parser.add_argument(
        "--extension-validation", choices=("off", "report", "enforce"), default="off"
    )
    parser.add_argument(
        "--trust-svg",
        action="store_true",
        help=f"grant {TRUST_VALUE} for report/enforce rule execution in this process",
    )
    parser.add_argument("--route-id", default=None, help="exact route ID from pipeline routes")
    parser.add_argument(
        "--overwrite", action="store_true", help="allow replacing an existing output"
    )
    args = parser.parse_args(argv)

    out_path = Path(args.output)
    if out_path.exists() and not args.overwrite:
        print(f"output already exists (pass --overwrite): {out_path}", file=sys.stderr)
        return 3
    if args.extension_validation != "off" and not args.trust_svg:
        print(
            "report/enforce needs --trust-svg: the host grant is never implied by a manifest",
            file=sys.stderr,
        )
        return 2

    base = Catalog.discover()
    if args.trust_svg:
        catalog = Catalog.discover(
            extension_grants=(ExtensionGrant(base, COLLECTION_KEY, entry_point_value=ENTRY_VALUE),)
        )
    else:
        catalog = base

    store = VerifiedResourceStore(
        ResourceCache(args.cache_root), ResourceLimits(source_bytes=80 * 1024 * 1024)
    )
    policy = CatalogResourcePolicy(
        catalog,
        RemoteResourcePolicy(allowed_origins=("https://www.w3.org",)),
        store=store,
        fetch_mode=FetchMode.OFFLINE,
    )
    pipeline = Pipeline(
        catalog=catalog, providers=ProviderRegistry(catalog=catalog), resource_policy=policy
    )

    job = JOBS[args.job]
    ep: ExtensionPolicy | str = (
        "off"
        if args.extension_validation == "off"
        else ExtensionPolicy(operations="auto", extension_validation=args.extension_validation)
    )
    data = Path(args.input).read_bytes()
    source_path = Path(args.input).resolve()
    document = PipelineDocument(
        (XdmDocument.parse(data),),
        SVG_FORMAT,
        provenance=DocumentProvenance(
            SourceRef(str(source_path), source_path.as_uri(), hashlib.sha256(data).hexdigest())
        ),
    )

    try:
        listed = pipeline.routes(
            document,
            job["target"],
            source=SVG_FORMAT,
            formula=job["formula"],
            extension_policy=ep,
        )
        available = [c for c in listed.available if args.route_id in (None, c.id)]
        if not available:
            summaries = [m.summary for b in listed.blocked for m in b.remediation]
            print(
                json.dumps(
                    {"error": "no available route", "remediation": summaries}, ensure_ascii=True
                ),
                file=sys.stderr,
            )
            return 2
        candidate = available[0]
        result = pipeline.run_route(candidate, document, extension_policy=ep)
    except PipelineExecutionError as exc:
        partial = exc.partial_result
        print(
            json.dumps(
                {
                    "error": "pipeline execution failed",
                    "message": str(exc),
                    "partial_validity": partial.validity.value if partial is not None else None,
                },
                ensure_ascii=True,
            ),
            file=sys.stderr,
        )
        return 3
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if result.validity is not Validity.VALID:
        print(
            json.dumps(
                {"error": "validation gate failed", "validity": result.validity.value},
                ensure_ascii=True,
            ),
            file=sys.stderr,
        )
        return 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    receipt = BinaryFileSink().write(
        result.final_document,
        FileDestination(out_path),
        AdapterContext("svg-example-render", destination_key=args.job),
    )
    raw = base64.b64decode(result.final_document.xdm[0].lexical)
    if out_path.read_bytes() != raw or receipt is None:
        raise RuntimeError("written output differs from validated binary result")

    summary: dict[str, Any] = {
        "output": str(out_path),
        "media_type": result.final_document.format.media_type,
        "format_catalog_id": str(result.final_document.format.catalog_id),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "route_id": candidate.id,
        "formula_id": str(result.provenance.formula_id),
        "transform_ids": [str(t) for t in result.provenance.transform_ids],
        "step_transports": list(result.provenance.step_transports),
        "validity": result.validity.value,
    }
    print(json.dumps(summary, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
