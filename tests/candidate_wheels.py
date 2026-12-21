"""Locate the explicit wheel inputs for installed integration tests."""

import os
from pathlib import Path


def candidate_wheel(variable: str) -> Path:
    path = Path(os.environ[variable]).resolve()
    assert path.is_file() and path.suffix == ".whl", f"{variable} is not a wheel file: {path}"
    return path


def candidate_wheels() -> tuple[Path, Path]:
    return candidate_wheel("PYXSD_WHEEL"), candidate_wheel("PYXSD_CATALOG_WHEEL")
