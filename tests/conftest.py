"""Shared repository paths for family tests and their fixtures.

Family fixtures live beside the family's tests; this root module exposes only
the checkout paths genuinely shared across families.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT_ROOT = ROOT / "components"

__all__ = ["COMPONENT_ROOT", "ROOT"]
