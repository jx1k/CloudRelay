import uuid
from pathlib import Path

import pytest

from cloudrelay import cli

EXAMPLES = Path(__file__).resolve().parents[1] / "endpoints" / "examples"
UPLOAD = Path(__file__).resolve().parents[1] / "endpoints" / "kie" / "uploads" / "kie_file_upload.json"


def test_unknown_endpoint_exits_one(capsys):
    code = cli.main(
        ["nope", "--endpoints", str(EXAMPLES), "--api-key", "k", "--json", "{}"]
    )

    assert code == 1
    assert "unknown endpoint" in capsys.readouterr().err


def test_json_and_json_file_are_mutually_exclusive():
    with pytest.raises(SystemExit) as info:
        cli.main(
            ["example_image_sync", "--json", "{}", "--json-file", "payload.json"]
        )

    assert info.value.code == 2


def test_missing_key_env_exits_two(capsys):
    code = cli.main(
        [
            "example_image_sync",
            "--endpoints",
            str(EXAMPLES),
            "--api-key-env",
            "CLOUDRELAY_TEST_MISSING_KEY",
            "--json",
            '{"prompt": "x"}',
        ]
    )

    assert code == 2
    assert "not set" in capsys.readouterr().err


def test_call_receives_file_and_key(monkeypatch, capsys):
    captured = {}
    file_path = Path(__file__).resolve().parent / f".scratch-{uuid.uuid4().hex}.bin"
    file_path.write_bytes(b"data")

    def fake_call(spec, payload, api_key=None, file=None):
        captured["spec"] = spec
        captured["payload"] = payload
        captured["api_key"] = api_key
        captured["file"] = file
        return {"endpoint": spec.name, "request_id": "req-1", "outputs": {}, "raw": {}}

    monkeypatch.setattr(cli, "call", fake_call)
    monkeypatch.setenv("CLOUDRELAY_TEST_KEY", "secret")

    try:
        code = cli.main(
            [
                "kie_file_upload",
                "--endpoints",
                str(UPLOAD),
                "--api-key-env",
                "CLOUDRELAY_TEST_KEY",
                "--json",
                '{"uploadPath": "images"}',
                "--file",
                str(file_path),
            ]
        )
    finally:
        file_path.unlink(missing_ok=True)

    assert code == 0
    assert captured["api_key"] == "secret"
    assert captured["file"] == file_path
    assert captured["payload"] == {"uploadPath": "images"}
