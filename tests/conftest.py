"""Shared repository paths for family tests and their fixtures.

Family fixtures live beside the family's tests; this root module exposes only
the checkout paths genuinely shared across families.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT_ROOT = ROOT / "components"

# Family tests import their source-tree example modules; the installed suite
# launches pytest from a scratch working directory with isolated Python.
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

__all__ = ["COMPONENT_ROOT", "ROOT"]
