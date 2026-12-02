import uuid
from pathlib import Path

import pytest
import requests

from cloudrelay import DownloadError, download
from cloudrelay.exceptions import ConfigurationError


class FakeResponse:
    def __init__(self, chunks, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = chunks
        self.closed = False

    def iter_content(self, chunk_size=1):
        yield from self._chunks

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return self.response

    def close(self):
        self.closed = True


@pytest.fixture
def dest():
    path = Path(__file__).resolve().parent / f".scratch-{uuid.uuid4().hex}.bin"
    yield path
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".part").unlink(missing_ok=True)


def test_download_streams_and_reports_progress(dest):
    response = FakeResponse([b"abc", b"def"], headers={"Content-Length": "6"})
    session = FakeSession(response)
    seen = []

    result = download(
        "https://cdn.test/file.bin",
        dest,
        http=session,
        on_progress=lambda downloaded, total: seen.append((downloaded, total)),
    )

    assert result == dest
    assert dest.read_bytes() == b"abcdef"
    assert not dest.with_name(dest.name + ".part").exists()
    assert seen == [(3, 6), (6, 6)]
    assert response.closed
    assert not session.closed
    assert session.calls[0][1]["stream"] is True
    assert session.calls[0][1]["allow_redirects"] is False


def test_download_without_content_length_reports_none(dest):
    response = FakeResponse([b"abc"])
    seen = []

    download(
        "https://cdn.test/file.bin",
        dest,
        http=FakeSession(response),
        on_progress=lambda downloaded, total: seen.append((downloaded, total)),
    )

    assert seen == [(3, None)]


def test_download_rejects_http(dest):
    with pytest.raises(DownloadError, match="https"):
        download("http://cdn.test/file.bin", dest)


def test_download_rejects_private_host(dest):
    with pytest.raises(DownloadError, match="not allowed"):
        download("https://127.0.0.1/file.bin", dest)


def test_download_rejects_invalid_url(dest):
    with pytest.raises(DownloadError, match="invalid URL"):
        download("https://[::1", dest)


def test_download_error_status_leaves_no_file(dest):
    response = FakeResponse([b"nope"], status=404)

    with pytest.raises(DownloadError) as info:
        download("https://cdn.test/missing.bin", dest, http=FakeSession(response))

    assert info.value.status == 404
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()


def test_download_rejects_redirect_by_default(dest):
    response = FakeResponse([], status=302)

    with pytest.raises(DownloadError) as info:
        download("https://cdn.test/file.bin", dest, http=FakeSession(response))

    assert info.value.status == 302


def test_download_enforces_max_bytes_while_streaming(dest):
    response = FakeResponse([b"abcd"], headers={"Content-Length": "4"})

    with pytest.raises(DownloadError, match="max_bytes"):
        download("https://cdn.test/file.bin", dest, http=FakeSession(response), max_bytes=3)

    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()


def test_download_enforces_max_bytes_from_content_length(dest):
    response = FakeResponse([], headers={"Content-Length": "10"})

    with pytest.raises(DownloadError, match="max_bytes"):
        download("https://cdn.test/file.bin", dest, http=FakeSession(response), max_bytes=5)

    assert not dest.exists()


def test_download_wraps_transport_errors(dest):
    error = requests.ConnectionError("refused")

    with pytest.raises(DownloadError, match="failed"):
        download("https://cdn.test/file.bin", dest, http=FakeSession(error=error))


def test_download_wraps_write_errors(dest):
    response = FakeResponse([b"abc"])

    with pytest.raises(DownloadError, match="cannot write"):
        download(
            "https://cdn.test/file.bin",
            dest.parent / "missing" / dest.name,
            http=FakeSession(response),
        )


def test_download_option_validation(dest):
    with pytest.raises(ConfigurationError):
        download("https://cdn.test/file.bin", dest, timeout=0)
    with pytest.raises(ConfigurationError):
        download("https://cdn.test/file.bin", dest, max_bytes=0)
    with pytest.raises(ConfigurationError):
        download("https://cdn.test/file.bin", dest, chunk_size=0)
