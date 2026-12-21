"""WeasyPrint catalog adapter package.

Provider discovery and in-process/CLI transform translation live in
:mod:`pyxsd_catalog.adapters.weasyprint.adapter`, policy-mediated resource
fetching in :mod:`pyxsd_catalog.adapters.weasyprint.fetch`, and prepared-runner
transport in :mod:`pyxsd_catalog.adapters.weasyprint.runner`. This package
preserves the legacy ``pyxsd_catalog.adapters.weasyprint`` import path and
exports.
"""

from __future__ import annotations

from pyxsd.formats.xhtml import inspect_xhtml_package as inspect_xhtml_package

from .adapter import (
    WeasyPrintCliTransform,
    WeasyPrintProvider,
    WeasyPrintTransform,
    provider,
)
from .adapter import _load_renderer as _load_renderer
from .adapter import (
    _remediation as _remediation,
)
from .adapter import (
    _StopRendering as _StopRendering,
)
from .fetch import PolicyUrlFetcher
from .fetch import _check_budget as _check_budget
from .fetch import _inspect_package as _inspect_package
from .runner import _MAX_RUNNER_STDOUT_BYTES as _MAX_RUNNER_STDOUT_BYTES
from .runner import _PROBE_TIMEOUT_SECONDS as _PROBE_TIMEOUT_SECONDS
from .runner import WeasyPrintRunnerTransform
from .runner import _convert_with_runner as _convert_with_runner
from .runner import _runner_environment as _runner_environment
from .runner import _runner_package_root as _runner_package_root
from .runner import _runner_remediation as _runner_remediation

__all__ = [
    "PolicyUrlFetcher",
    "WeasyPrintCliTransform",
    "WeasyPrintProvider",
    "WeasyPrintRunnerTransform",
    "WeasyPrintTransform",
    "provider",
]
