"""Clean-cache proof for the documented XRechnung provisioning workflows.

Each README example is executed from a fresh working directory: its documented
public-API component provisioning runs first, then the complete selected-closure
``pyxsd catalog fetch`` command fills the same verified cache from the live
upstream archives, and offline verification and route planning prove that the
selected implementation closure is provisioned without hidden test seeding.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import CHAINED_IMPLEMENTATION, DIRECT_IMPLEMENTATION, FORMULA
from pyxsd.catalog import (
    CatalogLock,
    ResourceCache,
    ResourceLimits,
    VerifiedResourceStore,
)

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
NS = "catalog:pyxsd.official"
PROFILE = f"{NS}/profile/xrechnung-invoice@1"
UBL_FORMAT = f"{NS}/format/ubl-invoice@1"
PDF_FORMAT = f"{NS}/format/pdf@1"
ORIGIN = "https://release-assets.githubusercontent.com"
DIRECT_RESOURCES = {
    f"{NS}/resource/ubl-invoice-2.3-xsd@2021-06-15",
    f"{NS}/resource/en16931-ubl-validation@validation-1.3.16",
    f"{NS}/resource/xrechnung-ubl-validation@2.6.0",
    f"{NS}/resource/ubl-oasis-catalog@1",
}
XHTML_RESOURCES = DIRECT_RESOURCES | {
    f"{NS}/resource/ubl-invoice-xhtml-xsl@1",
    f"{NS}/resource/xrechnung-invoice-css@1",
}
DIRECT_COMPONENTS = {
    f"{NS}/resource/ubl-oasis-catalog@1": "components/ubl/catalog.xml",
}
XHTML_COMPONENTS = {
    **DIRECT_COMPONENTS,
    f"{NS}/resource/ubl-invoice-xhtml-xsl@1": "components/xrechnung/invoice-xhtml.xsl",
    f"{NS}/resource/xrechnung-invoice-css@1": "components/xrechnung/invoice.css",
}
CLI_TIMEOUT = 1500
PYTHON_TIMEOUT = 120


def _completed_failure(completed) -> str:
    return (
        f"command failed with exit {completed.returncode}\n"
        f"stdout:\n{completed.stdout}\n"
        f"stderr:\n{completed.stderr}"
    )


def _section() -> str:
    return README.split("## Run the XRechnung invoice formula", 1)[1].split("## HTML recovery", 1)[
        0
    ]


def _blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", _section(), flags=re.DOTALL)


def _block_commands(block: str) -> list[list[str]]:
    commands: list[list[str]] = []
    current: list[str] = []
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.endswith("\\"):
            current.append(line[:-1].strip())
            continue
        current.append(line)
        commands.append(" ".join(current).split())
        current = []
    assert not current
    return commands


def _shell_commands(prefix: tuple[str, ...]) -> list[list[str]]:
    return [
        command
        for block in _blocks("sh")
        for command in _block_commands(block)
        if tuple(command[: len(prefix)]) == prefix
    ]


def _fetch_refs(tokens: list[str]) -> list[str]:
    refs = []
    for token in tokens[tokens.index("fetch") + 1 :]:
        if token.startswith("-"):
            break
        refs.append(token)
    return refs


def _fetch_command(implementation: str) -> list[str]:
    resources = DIRECT_RESOURCES if implementation == DIRECT_IMPLEMENTATION else XHTML_RESOURCES
    matches = [
        command
        for command in _shell_commands(("pyxsd", "catalog", "fetch"))
        if set(_fetch_refs(command)) == resources
    ]
    assert len(matches) == 1, (implementation, matches)
    return matches[0]


def _provisioning_code(implementation: str) -> str:
    components = DIRECT_COMPONENTS if implementation == DIRECT_IMPLEMENTATION else XHTML_COMPONENTS
    required = set(components)
    exotic = {
        f"{NS}/resource/ubl-invoice-xhtml-xsl@1",
        f"{NS}/resource/xrechnung-invoice-css@1",
    }
    matches = []
    for block in _blocks("python"):
        if not all(resource_id in block for resource_id in required):
            continue
        if implementation == DIRECT_IMPLEMENTATION and any(value in block for value in exotic):
            continue
        matches.append(block)
    assert len(matches) == 1, (implementation, matches)
    return matches[0]


def _run_command(executable: Path, argv: list[str], cwd: Path, *, timeout: int):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return subprocess.run(
        [str(executable), *argv],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


def _installed_executable() -> Path:
    candidate = Path(sys.executable).with_name("pyxsd")
    assert candidate.is_file(), f"missing installed pyxsd console script: {candidate}"
    return candidate


@pytest.mark.parametrize(
    ("implementation", "resources"),
    [
        (DIRECT_IMPLEMENTATION, DIRECT_RESOURCES),
        (CHAINED_IMPLEMENTATION, XHTML_RESOURCES),
    ],
)
def test_readme_fetch_and_component_commands_cover_each_selected_closure(
    catalog, implementation, resources
):
    lock = CatalogLock.create(catalog, FORMULA, implementation=implementation)
    lock_resources = set(json.loads(lock.to_json())["resources"])
    assert lock_resources == resources
    fetch = _fetch_command(implementation)
    assert set(_fetch_refs(fetch)) == lock_resources
    assert fetch.count("--allow-origin") == 1
    assert fetch[fetch.index("--allow-origin") + 1] == ORIGIN
    assert fetch[fetch.index("--max-source-bytes") + 1] == "70000000"
    assert fetch[fetch.index("--max-response-bytes") + 1] == "70000000"
    assert "--allow-network" in fetch
    code = _provisioning_code(implementation)
    expected_components = (
        DIRECT_COMPONENTS if implementation == DIRECT_IMPLEMENTATION else XHTML_COMPONENTS
    )
    for resource_id, relative in expected_components.items():
        assert resource_id in code and relative in code
    assert "store.put(" in code and "ResourceData(" in code


def test_readme_documents_concrete_offline_runs():
    run_commands = _shell_commands(("pyxsd", "pipeline", "run"))
    direct = [
        command
        for command in run_commands
        if f"{NS}/transform/xrechnung-reportlab-pdf@1" in command
    ]
    chained = [
        command for command in run_commands if f"{NS}/transform/ubl-invoice-xhtml@1" in command
    ]
    assert len(direct) == len(chained) == 1
    for command in (direct[0], chained[0]):
        assert "--route" not in command and "ROUTE_ID" not in command
        assert "--offline" in command
        assert command[command.index("--cache-root") + 1] == ".cache"
        assert command[command.index("--allow-origin") + 1] == ORIGIN
        assert command[command.index("--max-source-bytes") + 1] == "70000000"
    assert [
        chained[0][index + 1] for index, token in enumerate(chained[0]) if token == "--transform"
    ] == [
        f"{NS}/transform/ubl-invoice-xhtml@1",
        f"{NS}/transform/xhtml-resources@1",
        f"{NS}/transform/xhtml-pdf@1",
    ]
    assert "--profile" in chained[0] and PROFILE in chained[0]


@pytest.mark.parametrize(
    ("implementation", "resources"),
    [
        (DIRECT_IMPLEMENTATION, DIRECT_RESOURCES),
        (CHAINED_IMPLEMENTATION, XHTML_RESOURCES),
    ],
)
def test_documented_selected_fetch_works_from_fresh_cache(
    catalog, implementation, resources, sample_path, tmp_path
):
    work = tmp_path / "fresh-cache"
    work.mkdir()
    shutil.copytree(ROOT / "components", work / "components")
    provision = _run_command(
        Path(sys.executable),
        ["-I", "-c", _provisioning_code(implementation)],
        work,
        timeout=PYTHON_TIMEOUT,
    )
    assert provision.returncode == 0, _completed_failure(provision)
    fetch = _fetch_command(implementation)
    completed = _run_command(_installed_executable(), fetch[1:], work, timeout=CLI_TIMEOUT)
    assert completed.returncode == 0, _completed_failure(completed)
    assert (work / ".cache").is_dir()
    verify = _run_command(
        _installed_executable(),
        [
            "catalog",
            "verify",
            *sorted(resources),
            "--max-source-bytes",
            "70000000",
            "--allow-origin",
            ORIGIN,
            "--cache-root",
            ".cache",
        ],
        work,
        timeout=CLI_TIMEOUT,
    )
    assert verify.returncode == 0, _completed_failure(verify)
    store = VerifiedResourceStore(
        ResourceCache(work / ".cache"), ResourceLimits(source_bytes=70000000)
    )
    for resource_id in resources:
        assert store.contains(catalog.get(resource_id)), resource_id
    for extra in XHTML_RESOURCES - resources:
        assert not store.contains(catalog.get(extra)), extra
    routes = _run_command(
        _installed_executable(),
        [
            "pipeline",
            "routes",
            str(sample_path),
            "--to",
            PDF_FORMAT,
            "--format",
            UBL_FORMAT,
            "--profile",
            PROFILE,
            "--formula",
            FORMULA,
            "--implementation",
            implementation,
            "--cache-root",
            ".cache",
            "--offline",
            "--max-source-bytes",
            "70000000",
            "--allow-origin",
            ORIGIN,
            "--json",
        ],
        work,
        timeout=CLI_TIMEOUT,
    )
    assert routes.returncode == 0, _completed_failure(routes)
    listing = json.loads(routes.stdout)
    assert listing["available"], listing
    assert listing["blocked"] == []
