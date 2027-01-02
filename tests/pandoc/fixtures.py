"""Shared deterministic fake Pandoc executable and grammar fixtures.

The Pandoc validation grammar is derived in memory from the byte-exact
upstream ``pandoc-xml.rnc`` pinned by ``pandoc/manifests/format.toml``. Tests never
embed those bytes and never fetch the pinned URL: every run must point
``PYXSD_PANDOC_UPSTREAM_RNC`` at a local copy of the upstream file. Missing or
mismatched bytes fail loudly instead of skipping.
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

PANDOC_UPSTREAM_ID = "catalog:pyxsd-catalog/resource/pandoc-xml-rnc@3.8"
PANDOC_UPSTREAM_URL = "https://raw.githubusercontent.com/jgm/pandoc/3.8/tools/pandoc-xml.rnc"
PANDOC_UPSTREAM_SHA256 = "294e5160e2f2eed05f5bbab53b872ccb8509137522df1fc43b6c4c333af697ae"
PANDOC_UPSTREAM_SIZE = 8586
# Digest and size of the validation grammar derived from the pinned upstream
# file; pyxsd_catalog.pandoc derives it in memory and never ships it.
PANDOC_GRAMMAR_SHA256 = "c235e604439803494bcac5c0a5c236ab87496fe28d49fe21d8670174369cc08b"
PANDOC_GRAMMAR_SIZE = 9617
PANDOC_UPSTREAM_ENV = "PYXSD_PANDOC_UPSTREAM_RNC"
_GRAMMAR_LIMIT = 16 * 1024 * 1024

AST = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": []}
AST_BYTES = json.dumps(AST).encode()


def local_upstream_grammar() -> bytes:
    """Return the verified local copy of the upstream grammar.

    The file is supplied only through ``PYXSD_PANDOC_UPSTREAM_RNC``; the pinned
    upstream URL is never fetched implicitly. Digest and size are checked
    against the pinned resource record.
    """
    configured = os.environ.get(PANDOC_UPSTREAM_ENV)
    if not configured:
        raise AssertionError(
            "Pandoc upstream grammar is not configured; set "
            f"{PANDOC_UPSTREAM_ENV} to a local copy of {PANDOC_UPSTREAM_URL}"
        )
    data = Path(configured).read_bytes()
    assert len(data) <= _GRAMMAR_LIMIT, "upstream grammar exceeds the test byte cap"
    assert len(data) == PANDOC_UPSTREAM_SIZE
    assert hashlib.sha256(data).hexdigest() == PANDOC_UPSTREAM_SHA256
    return data


def seed_pandoc_grammar(catalog, store: VerifiedResourceStore) -> bytes:
    """Publish the local upstream grammar into a verified store under its URL."""
    record = catalog.get(PANDOC_UPSTREAM_ID)
    assert record.path is None and record.url == PANDOC_UPSTREAM_URL
    assert record.archive_entry is None and record.entry_sha256 is None
    data = local_upstream_grammar()
    view = store.put(record, ResourceData(record.url, data), provenance=record.provenance)
    assert view.digest == PANDOC_UPSTREAM_SHA256
    assert view.read_bytes() == data
    return data


def cached_pandoc_grammar(catalog, store: VerifiedResourceStore) -> bytes:
    """Read the verified upstream grammar bytes from an already seeded store."""
    record = catalog.get(PANDOC_UPSTREAM_ID)
    view = store.cached(
        record, provenance=record.provenance, authorize=lambda _record, _origins: None
    )
    assert view is not None
    assert view.digest == PANDOC_UPSTREAM_SHA256
    data = view.read_bytes()
    assert (hashlib.sha256(data).hexdigest(), len(data)) == (
        PANDOC_UPSTREAM_SHA256,
        PANDOC_UPSTREAM_SIZE,
    )
    return data


def stored_pandoc_grammar(catalog, store: VerifiedResourceStore) -> bytes:
    """Seed the local upstream grammar into a store and return the verified bytes."""
    seed_pandoc_grammar(catalog, store)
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
    "PANDOC_GRAMMAR_SHA256",
    "PANDOC_GRAMMAR_SIZE",
    "PANDOC_UPSTREAM_ENV",
    "PANDOC_UPSTREAM_ID",
    "PANDOC_UPSTREAM_SHA256",
    "PANDOC_UPSTREAM_SIZE",
    "PANDOC_UPSTREAM_URL",
    "cached_pandoc_grammar",
    "fake_pandoc",
    "local_upstream_grammar",
    "seed_pandoc_grammar",
    "stored_pandoc_grammar",
]
