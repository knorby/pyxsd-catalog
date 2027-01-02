"""The host platform's install channel in rendered setup guidance.

Core renders a requirement's setup channels for the host platform only: the
Homebrew channel on macOS and the APT channel on Linux. Tests that read the
rendered guidance expect the host's entry of the channel tables the requirement
records declare; the records stay authoritative. A platform without an entry
fails (never skips).
"""

from __future__ import annotations

import sys

# (channel, command) per ``sys.platform``, copied from the requirement records:
# ``weasyprint-cli`` in xhtml/manifests/providers/weasyprint.toml and ``pandoc`` and
# ``pandoc-xml`` in pandoc/manifests/providers/pandoc.toml.
WEASYPRINT_CLI_CHANNELS = {
    "darwin": ("homebrew", "brew install weasyprint"),
    "linux": ("apt", "apt-get install weasyprint"),
}
PANDOC_CHANNELS = {
    "darwin": ("brew", "brew install pandoc"),
    "linux": ("apt", "apt-get install pandoc"),
}


def host_channel(channels: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """Return the host platform's ``(channel, install command)``."""
    try:
        return channels[sys.platform]
    except KeyError:
        raise AssertionError(
            f"no setup channel is expected for sys.platform {sys.platform!r}"
        ) from None


def host_command(channels: dict[str, tuple[str, str]]) -> str:
    """Return the host platform's install command as the setup report renders it."""
    return host_channel(channels)[1]


def host_instruction(channels: dict[str, tuple[str, str]]) -> str:
    """Return the ``channel: command`` line of the text ``catalog check`` report."""
    channel, command = host_channel(channels)
    return f"{channel}: {command}"
