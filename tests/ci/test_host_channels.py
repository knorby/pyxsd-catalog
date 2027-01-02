"""The host-platform setup channel helper used by the guidance tests.

CI runs the guidance tests on Linux and macOS, and core renders only the
channel each requirement record declares for the running platform. The shared
helper must keep naming exactly those declared entries, render either platform
independently of the host, and fail rather than skip on a platform that has no
entry.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from host_channels import (
    PANDOC_CHANNELS,
    WEASYPRINT_CLI_CHANNELS,
    host_channel,
    host_command,
    host_instruction,
)
from source_inventory import read_toml

MANIFESTS = Path(__file__).resolve().parents[2] / "src" / "pyxsd_catalog"

# Each channel table and the requirement records whose declared channels it
# mirrors: (id, table, manifest, requirement names).
DECLARED = [
    (
        "weasyprint-cli",
        WEASYPRINT_CLI_CHANNELS,
        MANIFESTS / "xhtml" / "manifests" / "providers" / "weasyprint.toml",
        ("weasyprint-cli",),
    ),
    (
        "pandoc",
        PANDOC_CHANNELS,
        MANIFESTS / "pandoc" / "manifests" / "providers" / "pandoc.toml",
        ("pandoc", "pandoc-xml"),
    ),
]

# (id, table, platform, channel, command) as the setup report renders them.
RENDERED = [
    ("weasyprint-darwin", WEASYPRINT_CLI_CHANNELS, "darwin", "homebrew", "brew install weasyprint"),
    ("weasyprint-linux", WEASYPRINT_CLI_CHANNELS, "linux", "apt", "apt-get install weasyprint"),
    ("pandoc-darwin", PANDOC_CHANNELS, "darwin", "brew", "brew install pandoc"),
    ("pandoc-linux", PANDOC_CHANNELS, "linux", "apt", "apt-get install pandoc"),
]


@pytest.mark.parametrize(
    ("table", "manifest", "requirements"),
    [entry[1:] for entry in DECLARED],
    ids=[entry[0] for entry in DECLARED],
)
def test_every_entry_is_the_channel_the_records_declare(table, manifest, requirements) -> None:
    declared = read_toml(manifest)["requirements"]
    for requirement in requirements:
        setup_channels = declared[requirement]["setup"]["channels"]
        for channel, command in table.values():
            assert setup_channels[channel] == command, (requirement, channel, command)


@pytest.mark.parametrize(
    ("table", "platform", "channel", "command"),
    [entry[1:] for entry in RENDERED],
    ids=[entry[0] for entry in RENDERED],
)
def test_rendering_follows_the_platform(monkeypatch, table, platform, channel, command) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    assert host_channel(table) == (channel, command)
    assert host_command(table) == command
    assert host_instruction(table) == f"{channel}: {command}"


def test_an_unknown_platform_fails_instead_of_skipping(monkeypatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(
        AssertionError, match=r"no setup channel is expected for sys\.platform 'win32'"
    ):
        host_channel(PANDOC_CHANNELS)
