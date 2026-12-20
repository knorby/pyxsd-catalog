"""Shared deterministic fake Pandoc executable fixture for Pandoc tests."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

AST = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": []}
AST_BYTES = json.dumps(AST).encode()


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
