"""Shared deterministic fake Pandoc executable and component archive fixtures.

The Pandoc validation grammar is a separately distributed GPL component. Tests
never embed its bytes and never fetch the unpublished release URL implicitly:
every run must point ``PYXSD_PANDOC_COMPONENT_ARCHIVE`` at the locally prepared
release archive. Missing or mismatched archive bytes fail loudly instead of
skipping.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pyxsd.catalog import VerifiedResourceStore
from pyxsd.resource_policy import ResourceData

PANDOC_COMPONENT_ID = "catalog:pyxsd-catalog/resource/pandoc-xml-validation-rnc@2"
PANDOC_COMPONENT_URL = (
    "https://github.com/knorby/pyxsd-pandoc-components/releases/download/"
    "pandoc-xml-validation-rnc-2/pandoc-xml-validation-rnc-2.zip"
)
PANDOC_COMPONENT_SHA256 = "10b95866d62c5844eec903221460ca5d9ff1cca67901812029bb6e12587154f9"
PANDOC_COMPONENT_SIZE = 10590
PANDOC_GRAMMAR_ENTRY = "pandoc-xml-validation.rnc"
PANDOC_GRAMMAR_SHA256 = "c235e604439803494bcac5c0a5c236ab87496fe28d49fe21d8670174369cc08b"
PANDOC_GRAMMAR_SIZE = 9617
PANDOC_COMPONENT_ENV = "PYXSD_PANDOC_COMPONENT_ARCHIVE"
_COMPONENT_LIMIT = 16 * 1024 * 1024

AST = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": []}
AST_BYTES = json.dumps(AST).encode()


def local_component_archive() -> bytes:
    """Return verified local release archive bytes.

    The archive is supplied only through ``PYXSD_PANDOC_COMPONENT_ARCHIVE``;
    the unpublished component URL is never fetched implicitly. Digest and size
    are checked against the pinned release metadata.
    """
    configured = os.environ.get(PANDOC_COMPONENT_ENV)
    if not configured:
        raise AssertionError(
            "Pandoc component archive is not configured; set "
            f"{PANDOC_COMPONENT_ENV} to the locally prepared release archive "
            f"{PANDOC_COMPONENT_URL}"
        )
    data = Path(configured).read_bytes()
    assert len(data) <= _COMPONENT_LIMIT, "component archive exceeds the test byte cap"
    assert len(data) == PANDOC_COMPONENT_SIZE
    assert hashlib.sha256(data).hexdigest() == PANDOC_COMPONENT_SHA256
    return data


def seed_pandoc_component(catalog, store: VerifiedResourceStore) -> bytes:
    """Publish the local release archive into a verified store under its URL."""
    record = catalog.get(PANDOC_COMPONENT_ID)
    assert record.path is None and record.url == PANDOC_COMPONENT_URL
    assert record.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert record.entry_sha256 == PANDOC_GRAMMAR_SHA256
    data = local_component_archive()
    view = store.put(record, ResourceData(record.url, data), provenance=record.provenance)
    assert view.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert view.digest == PANDOC_GRAMMAR_SHA256
    assert view.archive is not None
    for entry_name in view.archive.entry_names:
        view.archive.read_member(entry_name).read_bytes()
    view.read_bytes()
    return data


def cached_pandoc_grammar(catalog, store: VerifiedResourceStore) -> bytes:
    """Read the verified grammar entry bytes from an already seeded store."""
    record = catalog.get(PANDOC_COMPONENT_ID)
    view = store.cached(
        record, provenance=record.provenance, authorize=lambda _record, _origins: None
    )
    assert view is not None
    assert view.archive_entry == PANDOC_GRAMMAR_ENTRY
    assert view.digest == PANDOC_GRAMMAR_SHA256
    assert view.source_digest == PANDOC_COMPONENT_SHA256
    data = view.read_bytes()
    assert (hashlib.sha256(data).hexdigest(), len(data)) == (
        PANDOC_GRAMMAR_SHA256,
        PANDOC_GRAMMAR_SIZE,
    )
    return data


def stored_pandoc_grammar(catalog, store: VerifiedResourceStore) -> bytes:
    """Seed the local archive into a store and return the verified entry bytes."""
    seed_pandoc_component(catalog, store)
    return cached_pandoc_grammar(catalog, store)


@pytest.fixture
def fake_pandoc(tmp_path, monkeypatch):
    executable = tmp_path / "pandoc"
    config = tmp_path / "responses.json"
    log = tmp_path / "calls.jsonl"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        f"with open({str(config)!r}, encoding='utf-8') as stream:\n"
        "    config = json.load(stream)\n"
        "args = sys.argv[1:]\n"
        "response = config.get(args[0], config.get('conversion', {}))\n"
        "data = sys.stdin.buffer.read()\n"
        f"with open({str(log)!r}, 'a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps([args, data.hex(), os.getcwd(), os.listdir()]) + '\\n')\n"
        "time.sleep(response.get('delay', 0))\n"
        "sys.stdout.buffer.write(bytes.fromhex(response.get('stdout', '')))\n"
        "sys.stderr.buffer.write(bytes.fromhex(response.get('stderr', '')))\n"
        "sys.exit(response.get('status', 0))\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    def respond(**overrides):
        responses = {
            "--version": {"stdout": b"pandoc 3.14\nFeatures: +lua\n".hex()},
            "--list-input-formats": {"stdout": b"markdown\nhtml\ndocx\njson\n".hex()},
            "--list-output-formats": {"stdout": b"json\nhtml\ndocx\npdf\nchunkedhtml\n".hex()},
            "conversion": {"stdout": AST_BYTES.hex()},
        }
        responses.update(overrides)
        config.write_text(json.dumps(responses), encoding="utf-8")

    def calls():
        return (
            [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            if log.exists()
            else []
        )

    respond()
    return SimpleNamespace(executable=executable, respond=respond, calls=calls)


__all__ = [
    "AST",
    "AST_BYTES",
    "PANDOC_COMPONENT_ENV",
    "PANDOC_COMPONENT_ID",
    "PANDOC_COMPONENT_SHA256",
    "PANDOC_COMPONENT_SIZE",
    "PANDOC_COMPONENT_URL",
    "PANDOC_GRAMMAR_ENTRY",
    "PANDOC_GRAMMAR_SHA256",
    "PANDOC_GRAMMAR_SIZE",
    "cached_pandoc_grammar",
    "fake_pandoc",
    "local_component_archive",
    "seed_pandoc_component",
    "stored_pandoc_grammar",
]
