"""Stream a result URL to a local file."""

from __future__ import annotations

from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import requests

from .exceptions import ConfigurationError, DownloadError
from .urls import forbidden_host

DEFAULT_CHUNK_SIZE = 1024 * 1024


def download(
    url: str,
    path: str | Path,
    *,
    timeout: float = 60.0,
    max_bytes: int | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    on_progress: Callable[[int, int | None], None] | None = None,
    http: requests.Session | None = None,
    allow_redirects: bool = False,
) -> Path:
    """Download url to path and return the path.

    The body is streamed to a ``.part`` file and renamed on success. No API key is sent:
    result URLs are expected to be public or signed by the provider. Redirects are refused
    by default, and the URL must be https on a public host.
    """
    if timeout <= 0:
        raise ConfigurationError("download timeout must be greater than 0")
    if max_bytes is not None and max_bytes <= 0:
        raise ConfigurationError("download max_bytes must be greater than 0")
    if chunk_size <= 0:
        raise ConfigurationError("download chunk_size must be greater than 0")

    checked = _checked_url(url)
    destination = Path(path)
    part = destination.with_name(destination.name + ".part")
    session = http if http is not None else requests.Session()
    owns_session = http is None
    response: requests.Response | None = None
    total: int | None = None
    downloaded = 0

    try:
        try:
            response = session.get(
                checked,
                stream=True,
                timeout=timeout,
                allow_redirects=allow_redirects,
            )
        except requests.RequestException as error:
            raise DownloadError(
                f"GET {checked} failed: {error}", url=checked, path=destination
            ) from error

        try:
            if response.status_code >= 300 or response.status_code < 200:
                raise DownloadError(
                    f"GET {checked} returned HTTP {response.status_code}",
                    url=checked,
                    status=response.status_code,
                    path=destination,
                )
            total = _total_bytes(response)
            if max_bytes is not None and total is not None and total > max_bytes:
                raise DownloadError(
                    f"{checked} is larger than max_bytes={max_bytes}",
                    url=checked,
                    path=destination,
                )
            try:
                with part.open("wb") as handle:
                    for chunk in response.iter_content(chunk_size=chunk_size):
                        if not chunk:
                            continue
                        downloaded += len(chunk)
                        if max_bytes is not None and downloaded > max_bytes:
                            raise DownloadError(
                                f"{checked} is larger than max_bytes={max_bytes}",
                                url=checked,
                                path=destination,
                            )
                        handle.write(chunk)
                        if on_progress is not None:
                            on_progress(downloaded, total)
            except requests.RequestException as error:
                raise DownloadError(
                    f"GET {checked} failed: {error}", url=checked, path=destination
                ) from error
            except OSError as error:
                raise DownloadError(
                    f"cannot write {destination}: {error}", url=checked, path=destination
                ) from error
            part.replace(destination)
        finally:
            response.close()
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        if owns_session:
            session.close()

    return destination


def _checked_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError as error:
        raise DownloadError(f"invalid URL {url!r}: {error}", url=url) from error
    if parts.scheme != "https" or not parts.hostname:
        raise DownloadError(f"download URL must be https: {url!r}", url=url)
    if parts.username or parts.password:
        raise DownloadError("download URL must not contain user info", url=url)
    if forbidden_host(parts.hostname):
        raise DownloadError(
            f"download URL host is not allowed: {parts.hostname}", url=url
        )
    return url


def _total_bytes(response: requests.Response) -> int | None:
    value = response.headers.get("Content-Length")
    if value is None:
        return None
    try:
        total = int(value)
    except (TypeError, ValueError):
        return None
    return total if total >= 0 else None
