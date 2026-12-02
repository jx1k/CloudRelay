import uuid
from pathlib import Path

import pytest
from support import FakeSession, make_response

from cloudrelay import Client
from cloudrelay.exceptions import ConfigurationError, SpecError
from cloudrelay.spec import EndpointSpec

UPLOAD = {
    "name": "upload_demo",
    "base_url": "https://uploads.test",
    "path": "/files",
    "method": "POST",
    "auth": {"header": "Authorization", "prefix": "Bearer "},
    "execution": {"mode": "sync"},
    "request_encoding": "multipart",
    "file_field": "file",
    "outputs": [{"name": "url", "type": "url", "path": "data.downloadUrl"}],
    "request_schema": {
        "type": "object",
        "required": ["uploadPath"],
        "properties": {
            "uploadPath": {"type": "string", "minLength": 1},
            "fileName": {"type": "string", "minLength": 1},
        },
    },
    "response_schema": {"type": "object", "required": ["data"]},
}


@pytest.fixture
def sample_file():
    path = Path(__file__).resolve().parent / f".scratch-{uuid.uuid4().hex}.bin"
    path.write_bytes(b"binary-data")
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def make_client(handler):
    return Client(
        http=FakeSession(handler),
        retry_delay=lambda attempt: 0,
    )


def test_multipart_call_sends_file_and_text_fields(sample_file):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["type"] = request.headers.get("Content-Type", "")
        seen["body"] = request.body
        return make_response(
            200, json_body={"data": {"downloadUrl": "https://cdn.test/f.bin"}}
        )

    with make_client(handler) as client:
        result = client.call(
            EndpointSpec.from_dict(UPLOAD),
            {"uploadPath": "images", "fileName": "x.bin"},
            api_key="secret",
            file=sample_file,
        )

    assert seen["auth"] == "Bearer secret"
    assert seen["type"].startswith("multipart/form-data; boundary=")
    assert f'name="file"; filename="{sample_file.name}"'.encode() in seen["body"]
    assert b'name="uploadPath"' in seen["body"]
    assert b"images" in seen["body"]
    assert result["outputs"]["url"] == ["https://cdn.test/f.bin"]


def test_file_field_name_is_configurable(sample_file):
    seen = {}

    def handler(request):
        seen["body"] = request.body
        return make_response(
            200, json_body={"data": {"downloadUrl": "https://cdn.test/f.bin"}}
        )

    spec = EndpointSpec.from_dict({**UPLOAD, "file_field": "media"})
    with make_client(handler) as client:
        client.call(
            spec, {"uploadPath": "images"}, api_key="secret", file=sample_file
        )

    assert b'name="media"' in seen["body"]


def test_multipart_spec_requires_a_file(sample_file):
    def handler(request):
        raise AssertionError("no request should be sent")

    with make_client(handler) as client:
        with pytest.raises(ConfigurationError, match="file="):
            client.call(
                EndpointSpec.from_dict(UPLOAD),
                {"uploadPath": "images"},
                api_key="secret",
            )


def test_file_is_rejected_for_json_endpoints(sample_file):
    spec = EndpointSpec.from_dict({**UPLOAD, "request_encoding": "json"})

    def handler(request):
        raise AssertionError("no request should be sent")

    with make_client(handler) as client:
        with pytest.raises(ConfigurationError, match="multipart"):
            client.call(
                spec, {"uploadPath": "images"}, api_key="secret", file=sample_file
            )


def test_multipart_requires_sync_execution():
    with pytest.raises(SpecError, match="multipart"):
        EndpointSpec.from_dict({**UPLOAD, "execution": {"mode": "queue"}})
