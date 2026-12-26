"""Provider and in-process, confined CLI, and runner transports for WeasyPrint.

WeasyPrint itself is an optional dependency of the ``pyxsd-catalog[weasyprint]``
extra and is imported lazily, only when the provider is probed or a transform
is prepared; importing this module never imports the renderer. Every transport
(in-process, confined CLI, and prepared runner) starts from one
``inspect_xhtml_package`` snapshot of the input document. Policy-mediated
resource fetching lives in :mod:`pyxsd_catalog.xhtml.adapters.fetch`, the
prepared-runner transport in :mod:`pyxsd_catalog.xhtml.adapters.runner`, and
the confined CLI transport in :mod:`pyxsd_catalog.xhtml.adapters._cli`.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Mapping
from contextlib import redirect_stdout
from dataclasses import dataclass, field, replace
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Protocol, cast

from pyxsd.pipeline.errors import (
    AdapterExecutionError,
    CapabilityUnavailable,
    Remediation,
)
from pyxsd.pipeline.values import FormatRef
from pyxsd.providers import ProviderProbe
from pyxsd.resource_policy import policy_compilation
from pyxsd_catalog.xhtml.adapters import _cli as _cli_transport
from pyxsd_catalog.xhtml.adapters._pdf import PDF_MAGIC, strip_generator_marker
from pyxsd_catalog.xhtml.adapters.fetch import (
    PolicyUrlFetcher,
    _check_budget,
    _inspect_package,
)
from pyxsd_catalog.xhtml.adapters.runner import (
    _ADAPTER_ID,
    _CAPABILITY,
    _DOCS,
    _PDF_FORMAT,
    WeasyPrintRunnerTransform,
    _context_tables,
    _probe_runner,
    _runner_python,
    _runner_remediation,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from pyxsd.catalog import ResolvedResource, TransformRecord
    from pyxsd.pipeline.adapters import AdapterContext, TransformAdapter, TransformInput
    from pyxsd.pipeline.documents import PipelineDocument
    from pyxsd.pipeline.providers import ProviderExecutionContext
    from pyxsd.providers import ProviderContext
    from pyxsd.resource_policy import ResourcePolicy

__all__ = [
    "PolicyUrlFetcher",
    "WeasyPrintCliTransform",
    "WeasyPrintProvider",
    "WeasyPrintRunnerTransform",
    "WeasyPrintTransform",
    "provider",
]


class _StopRendering(BaseException):
    """Abort the renderer even when it normally logs and ignores fetch errors."""


class _RendererErrorCollector(logging.Handler):
    """Collect WeasyPrint logger records at ERROR level or above."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class _RendererErrorGuard:
    """Capture WeasyPrint ERROR log records during one render scope.

    WeasyPrint logs broken image decodes and failed SVG draws to ``weasyprint``
    and still writes a blank PDF; recording those records lets every transport
    refuse the blank result without changing renderer control flow.
    """

    def __init__(self) -> None:
        self._logger = logging.getLogger("weasyprint")
        self._handler = _RendererErrorCollector()

    def __enter__(self) -> list[str]:
        self._logger.addHandler(self._handler)
        return self._handler.messages

    def __exit__(self, *exc: object) -> None:
        self._logger.removeHandler(self._handler)


class _HtmlRenderer(Protocol):
    def write_pdf(self, *, finisher: Callable[[object, object], None] | None = None) -> object: ...


class _HtmlFactory(Protocol):
    def __call__(
        self, *, string: bytes, base_url: str, url_fetcher: Callable[[str], object]
    ) -> _HtmlRenderer: ...


class _FetchResponseFactory(Protocol):
    def __call__(self, url: object, body: object, headers: Mapping[str, object], /) -> object: ...


def _load_renderer() -> tuple[_HtmlFactory, _FetchResponseFactory | None]:
    # WeasyPrint prints a banner to stdout when its native libraries are
    # missing; keep stdout reserved for the caller's own protocol (the
    # MCP worker frame, the runner reply, CLI reports).
    with redirect_stdout(io.StringIO()):
        module = import_module("weasyprint")
    html = getattr(module, "HTML", None)
    if not callable(html):
        raise ImportError("weasyprint.HTML is unavailable")
    # New renderers consume a URLFetcherResponse; older ones accept a mapping.
    response_type = getattr(getattr(module, "urls", None), "URLFetcherResponse", None)
    if response_type is None:
        return html, None
    # Keep the final URL for relative imports, but prevent the renderer from
    # reopening file-URL images instead of using the authorized response bytes.
    response = type("_InMemoryResponse", (response_type,), {"path": None})
    return html, cast("_FetchResponseFactory", response)


def _remediation() -> Remediation:
    return Remediation(
        "Use a Python environment with WeasyPrint and its native libraries available.",
        adapter_id=_ADAPTER_ID,
        capabilities=(_CAPABILITY,),
        configuration_keys=("provider_paths", "environment"),
        documentation_links=(_DOCS,),
    )


@dataclass(frozen=True, kw_only=True, slots=True)
class WeasyPrintTransform:
    """Render one inspected XHTML package and derive a binary PDF in memory.

    ``html_factory`` is the renderer's HTML constructor. ``fetcher`` supplies
    the resource policy configuration; at run time its bag and base URI are
    replaced by the inspected package's, and each render starts a fresh fetch
    budget. ``max_input_bytes`` and ``max_output_bytes`` bound the primary
    bytes and returned PDF sizes when supplied as run budgets.
    """

    html_factory: _HtmlFactory
    fetcher: PolicyUrlFetcher
    output_format: FormatRef = _PDF_FORMAT
    _response_factory: _FetchResponseFactory | None = None
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Return a fresh PDF document or raise an operational adapter error."""
        from pyxsd.xdm import as_xdm

        document = input.document
        package = _inspect_package(document, self.adapter_id)
        budgets = {**self.fetcher.budgets, **context.budgets}
        fetcher = replace(
            self.fetcher,
            resource_bag=package.resources,
            base_uri=package.base_uri,
            budgets=budgets,
        )
        fetch_failure: tuple[str, Exception] | None = None

        def fetch_url(url: str) -> object:
            nonlocal fetch_failure
            if fetch_failure is not None:
                raise _StopRendering
            try:
                response = fetcher.fetch(url)
                if self._response_factory is None:
                    return dict(response)
                return self._response_factory(
                    response["redirected_url"],
                    response["string"],
                    {"Content-Type": response["mime_type"]},
                )
            except Exception as exc:
                fetch_failure = (url, exc)
                raise _StopRendering from exc

        try:
            xhtml = package.primary_bytes
            _check_budget(budgets, "max_input_bytes", len(xhtml))
            with (
                policy_compilation(fetcher.policy, root_read=False),
                _RendererErrorGuard() as errors,
            ):
                pdf = self.html_factory(
                    string=xhtml, base_url=fetcher.base_url, url_fetcher=fetch_url
                ).write_pdf(finisher=strip_generator_marker)
            if errors:
                raise ValueError(f"WeasyPrint reported resource errors: {'; '.join(errors)}")
            if not isinstance(pdf, bytes) or not pdf:
                raise TypeError("WeasyPrint write_pdf() must return nonempty bytes")
            if not pdf.startswith(PDF_MAGIC):
                raise TypeError("WeasyPrint write_pdf() must return PDF bytes")
            _check_budget(budgets, "max_output_bytes", len(pdf))
        except Exception as exc:
            raise AdapterExecutionError(
                f"WeasyPrint could not render PDF: {exc}",
                adapter_id=self.adapter_id,
                reason="conversion",
            ) from exc
        finally:
            if fetch_failure is not None:
                url, error = fetch_failure
                raise AdapterExecutionError(
                    f"WeasyPrint could not fetch {url!r}: {error}",
                    adapter_id=self.adapter_id,
                    reason="conversion",
                ) from error
        return document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class WeasyPrintCliTransform:
    """Derive a binary PDF by running the confined WeasyPrint CLI once.

    ``cli`` is the resolved executable the workspace wrapper execs.
    ``profile_file`` is the operator-supplied confinement profile, when
    configured; otherwise the platform default profile is built for the
    staged workspace. ``path_env`` is the configured ``PATH`` used to
    locate ``bwrap`` on linux. ``denied_roots`` names absolute roots the
    profile must deny reads from (used to prove denied asset reads).
    """

    cli: str
    profile_file: str | None
    path_env: str | None
    budgets: Mapping[str, object] = field(default_factory=dict)
    denied_roots: tuple[str, ...] = ()
    output_format: FormatRef = _PDF_FORMAT
    adapter_id: ClassVar[str] = _ADAPTER_ID
    config_digest: ClassVar[None] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "budgets", MappingProxyType(dict(self.budgets)))
        object.__setattr__(self, "denied_roots", tuple(self.denied_roots))

    def transform(self, input: TransformInput, context: AdapterContext) -> PipelineDocument:
        """Stage the inspected package and run the confined CLI once; no fallback occurs."""
        from pyxsd.xdm import as_xdm

        document = input.document
        package = _inspect_package(document, self.adapter_id)
        budgets: dict[str, object] = {**self.budgets, **context.budgets}
        _check_budget(budgets, "max_input_bytes", len(package.primary_bytes))  # type: ignore[arg-type]
        # The primary is staged by its member path below; every other bag
        # member is staged beside it under its own path.
        primary = package.resources.get(package.member_path)
        members = tuple(member for member in package.resources.resources if member is not primary)
        pdf = _cli_transport.run_cli_conversion(
            cli=self.cli,
            profile_file=self.profile_file,
            denied_roots=self.denied_roots,
            path_env=self.path_env,
            base_uri=package.base_uri,
            document_uri=package.member_path,
            document_media_type=primary.media_type,
            xhtml=package.primary_bytes,
            resources=members,
            budgets=budgets,
        )
        return document.replace_xdm(
            as_xdm(pdf), action_id=context.action_id, format=self.output_format
        )


class WeasyPrintProvider:
    """Probe an installed WeasyPrint and prepare a policy-mediated PDF transform.

    The transform renders inspected ``format/xhtml-package@1`` documents: the
    primary bytes, the package resource bag, and the logical base URI all
    come from the input document itself, whichever edge composed it. The
    execution context contributes only the resource policy and run budgets.
    """

    def __init__(self) -> None:
        self._cli_probe_cache: dict[
            tuple[str, tuple[int, int, int, int], str | None, str | None, str, str | None], bool
        ] = {}

    def probe(self, context: ProviderContext) -> ProviderProbe:
        """Report rendering capability and optional distribution diagnostics.

        The probe is configuration-aware: when the in-process renderer
        cannot load but a configured prepared runner or confined CLI
        transport is available, the provider still reports the capability
        available, because transport selection (not this probe) decides
        which mode a formula step uses. With no configured transport the
        probe stays unavailable with the in-process remediation.
        """
        load_error: ImportError | OSError | None = None
        try:
            _load_renderer()
        except (ImportError, OSError) as exc:
            load_error = exc
        if load_error is not None and not (
            self.supports_transport("runner", None, context)
            or self.supports_transport("cli", None, context)
        ):
            return ProviderProbe(
                context.provider_id,
                False,
                frozenset(),
                None,
                None,
                {"error": f"{type(load_error).__name__}: {load_error}"},
                _remediation(),
            )
        try:
            observed_version = version("weasyprint")
        except PackageNotFoundError:
            observed_name, observed_version = "WeasyPrint", None
        else:
            observed_name = "WeasyPrint"
        return ProviderProbe(
            context.provider_id,
            True,
            frozenset({_CAPABILITY}),
            observed_name,
            observed_version,
            {},
            None,
        )

    def supports_transport(
        self, transport: str, policy: ResourcePolicy | None = None, context: object = None
    ) -> bool:
        """Report in-process, runner, and CLI availability without converting.

        ``context`` (a provider or execution context, when supplied)
        carries the configured prepared interpreter and CLI/profile
        paths; without one the runner and CLI transports are unavailable
        rather than guessing the parent interpreter or PATH. The CLI
        check may run a bounded confined ``--version`` probe (cached per
        adapter instance); it never starts a conversion.
        """
        if transport == "in-process":
            try:
                return find_spec("weasyprint") is not None
            except (ImportError, AttributeError, ValueError):
                return False
        if transport == "runner":
            python = _runner_python(context)
            return python is not None and _probe_runner(python)
        if transport == "cli":
            return self._supports_cli(context)
        return False

    def _supports_cli(self, context: object) -> bool:
        """Report confined CLI availability from *context* configuration."""
        paths, environment = _context_tables(context)
        cli = _cli_transport.resolve_cli(paths, environment)
        if cli is None:
            return False
        identity = _cli_transport.cli_identity(cli)
        if identity is None:
            return False
        path_env = _cli_transport.environment_path(environment)
        try:
            profile_file = _cli_transport.resolve_profile_file(paths, environment)
            _cli_transport.check_confinement(profile_file, path_env)
            if profile_file is not None:
                _cli_transport.check_supplied_profile(profile_file)
        except CapabilityUnavailable:
            return False
        # The cache key identifies the actual binary (stat identity, not
        # just its path) and the profile file's current contents, so
        # replacing either re-probes instead of reusing a stale result.
        key = (
            cli,
            identity,
            profile_file,
            _cli_transport.profile_digest(profile_file),
            _cli_transport.platform_name(),
            path_env,
        )
        if key in self._cli_probe_cache:
            return self._cli_probe_cache[key]
        result = _cli_transport.probe_cli(cli=cli, profile_file=profile_file, path_env=path_env)
        self._cli_probe_cache[key] = result
        return result

    def transform(
        self,
        record: TransformRecord,
        *,
        resources: Mapping[str, ResolvedResource],
        context: ProviderExecutionContext,
    ) -> TransformAdapter:
        """Prepare in-memory or prepared-runner rendering with caller budgets.

        Renderer resource URLs are resolved against the input document's
        inspected package bag and the caller's policy rather than
        interpreted as named transform resources.

        :raises CapabilityUnavailable: The renderer cannot be imported, the
            selected transport is unsupported, or no prepared interpreter
            is configured for the runner transport.
        :raises AdapterExecutionError: The target is not a binary PDF.
        """
        if context.transport == "runner":
            target = context.output_format or _PDF_FORMAT
            if target.media_type != "application/pdf" or target.representation != "binary":
                raise AdapterExecutionError(
                    "WeasyPrint requires a binary PDF output format",
                    adapter_id=_ADAPTER_ID,
                    reason="shape",
                )
            python = _runner_python(context)
            if python is None:
                remediation = _runner_remediation()
                raise CapabilityUnavailable(
                    "capability-unavailable",
                    remediation.summary,
                    adapter_id=str(record.provider),
                    capabilities=(_CAPABILITY,),
                    remediation=remediation,
                )
            return WeasyPrintRunnerTransform(
                python=python, budgets=context.budgets, output_format=target
            )
        if context.transport == "cli":
            target = context.output_format or _PDF_FORMAT
            if target.media_type != "application/pdf" or target.representation != "binary":
                raise AdapterExecutionError(
                    "WeasyPrint requires a binary PDF output format",
                    adapter_id=_ADAPTER_ID,
                    reason="shape",
                )
            paths, environment = _context_tables(context)
            cli = _cli_transport.resolve_cli(paths, environment)
            if cli is None:
                remediation = _cli_transport.cli_remediation()
                raise CapabilityUnavailable(
                    "capability-unavailable",
                    remediation.summary,
                    adapter_id=str(record.provider),
                    capabilities=(_CAPABILITY,),
                    remediation=remediation,
                )
            profile_file = _cli_transport.resolve_profile_file(paths, environment)
            path_env = _cli_transport.environment_path(environment)
            _cli_transport.check_confinement(profile_file, path_env)
            if profile_file is not None:
                _cli_transport.check_supplied_profile(profile_file)
            return WeasyPrintCliTransform(
                cli=cli,
                profile_file=profile_file,
                path_env=path_env,
                budgets=context.budgets,
                output_format=target,
            )
        if context.transport is not None and context.transport != "in-process":
            remediation = _remediation()
            raise CapabilityUnavailable(
                "capability-unavailable",
                f"transport {context.transport!r} is unavailable for WeasyPrint",
                adapter_id=str(record.provider),
                capabilities=(_CAPABILITY,),
                remediation=remediation,
            )
        try:
            html, response = _load_renderer()
        except (ImportError, OSError) as exc:
            remediation = _remediation()
            raise CapabilityUnavailable(
                "capability-unavailable",
                remediation.summary,
                adapter_id=str(record.provider),
                capabilities=(_CAPABILITY,),
                remediation=remediation,
            ) from exc
        target = context.output_format or _PDF_FORMAT
        if target.media_type != "application/pdf" or target.representation != "binary":
            raise AdapterExecutionError(
                "WeasyPrint requires a binary PDF output format",
                adapter_id=_ADAPTER_ID,
                reason="shape",
            )
        return WeasyPrintTransform(
            html_factory=html,
            fetcher=PolicyUrlFetcher(
                policy=context.resource_policy,
                budgets=context.budgets,
            ),
            output_format=target,
            _response_factory=response,
        )


provider = WeasyPrintProvider
