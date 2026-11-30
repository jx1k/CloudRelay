from pathlib import Path

import httpx
import pytest

from CloudRelay import upload_file
from CloudRelay.exceptions import APIError


@pytest.fixture
def sample_file():
    path = Path("upload-test-sample.bin")
    path.write_bytes(b"binary-data")
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def test_upload_posts_multipart_and_returns_body(sample_file):
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["auth"] = request.headers.get("authorization")
        seen["type"] = request.headers.get("content-type", "")
        seen["body"] = request.read()
        return httpx.Response(200, json={"data": {"downloadUrl": "https://cdn.test/f.bin"}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    body = upload_file(
        "https://uploads.test/files",
        sample_file,
        "secret",
        fields={"uploadPath": "images"},
        http=http,
    )

    assert seen["method"] == "POST"
    assert seen["auth"] == "Bearer secret"
    assert seen["type"].startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="upload-test-sample.bin"' in seen["body"]
    assert b'name="uploadPath"' in seen["body"]
    assert b"images" in seen["body"]
    assert body["data"]["downloadUrl"] == "https://cdn.test/f.bin"


def test_upload_field_name_and_content_type_are_configurable(sample_file):
    seen = {}

    def handler(request):
        seen["body"] = request.read()
        return httpx.Response(200, json={"ok": True})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    upload_file(
        "https://uploads.test/files",
        sample_file,
        "secret",
        field="media",
        content_type="image/png",
        http=http,
    )

    assert b'name="media"' in seen["body"]
    assert b"Content-Type: image/png" in seen["body"]


def test_upload_url_path_returns_one_value(sample_file):
    def handler(request):
        return httpx.Response(200, json={"data": {"downloadUrl": "https://cdn.test/f.bin"}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    url = upload_file(
        "https://uploads.test/files",
        sample_file,
        "secret",
        url_path="data.downloadUrl",
        http=http,
    )

    assert url == "https://cdn.test/f.bin"


def test_upload_reports_missing_url_path(sample_file):
    def handler(request):
        return httpx.Response(200, json={"data": {}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(APIError, match="no value"):
        upload_file("https://uploads.test/files", sample_file, "secret", url_path="data.url", http=http)


def test_upload_raises_on_http_error(sample_file):
    def handler(request):
        return httpx.Response(500, text="broken")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(APIError) as info:
        upload_file("https://uploads.test/files", sample_file, "secret", http=http)

    assert info.value.status == 500
    assert "broken" in info.value.body
