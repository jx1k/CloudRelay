"""Upload a local file to an HTTP endpoint that accepts multipart form data."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import httpx

from .exceptions import APIError
from .extractors import dig


def upload_file(
    url: str,
    path: str | Path,
    api_key: str | None = None,
    *,
    field: str = "file",
    fields: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    content_type: str | None = None,
    url_path: str | None = None,
    timeout: float = 120.0,
    http: httpx.Client | None = None,
) -> Any:
    """POST a local file as multipart form data.

    api_key adds an Authorization: Bearer header. fields are extra text form fields.
    content_type overrides the guessed MIME type. url_path returns one value from the
    JSON response with a dot path, instead of the whole body.
    """
    path = Path(path)
    request_headers = dict(headers or {})
    if api_key:
        request_headers.setdefault("Authorization", f"Bearer {api_key}")

    client = http if http is not None else httpx.Client(timeout=timeout)
    try:
        with path.open("rb") as handle:
            response = client.post(
                url,
                headers=request_headers,
                files={field: (path.name, handle, content_type)},
                data=dict(fields or {}),
            )
    except OSError as error:
        raise APIError(f"{path}: cannot read file: {error}") from error
    finally:
        if http is None:
            client.close()

    if response.status_code >= 400:
        raise APIError(
            f"POST {url} returned HTTP {response.status_code}",
            status=response.status_code,
            body=response.text[:1000],
        )
    try:
        body = response.json()
    except ValueError as error:
        raise APIError(
            f"{url} returned a non-JSON body",
            status=response.status_code,
            body=response.text[:1000],
        ) from error

    if url_path:
        value = dig(body, url_path)
        if value is None:
            raise APIError(
                f"{url}: response has no value at {url_path!r}",
                body=str(body)[:1000],
            )
        return value
    return body
