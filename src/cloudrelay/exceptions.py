"""Domain errors. Everything a caller can act on is a CloudRelayError."""

from __future__ import annotations

from typing import Any


class CloudRelayError(Exception):
    """Base class for every error raised by CloudRelay."""


class ConfigurationError(CloudRelayError):
    """The client or endpoint is misconfigured, such as a missing API key."""


class SpecError(CloudRelayError):
    """An endpoint specification is missing a key or is malformed."""


class SchemaValidationError(CloudRelayError):
    """The request payload does not satisfy the endpoint's request schema."""

    def __init__(self, endpoint: str, errors: list[str]) -> None:
        self.endpoint = endpoint
        self.errors = errors
        super().__init__(f"{endpoint}: " + "; ".join(errors))


class ResponseValidationError(CloudRelayError):
    """The provider returned JSON that does not match the response schema."""

    def __init__(
        self,
        endpoint: str,
        errors: list[str],
        snippet: str,
        request_id: str | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.errors = errors
        self.snippet = snippet
        self.request_id = request_id
        super().__init__(f"{endpoint}: response does not match schema: " + "; ".join(errors))


class ExtractionError(CloudRelayError):
    """An output path cannot be resolved against the provider response."""

    def __init__(
        self,
        message: str,
        *,
        endpoint: str | None = None,
        request_id: str | None = None,
        raw: Any = None,
    ) -> None:
        self.endpoint = endpoint
        self.request_id = request_id
        self.raw = raw
        super().__init__(f"{endpoint}: {message}" if endpoint else message)


class DownloadError(CloudRelayError):
    """A result URL could not be downloaded to a local file."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status: int | None = None,
        path: Any = None,
    ) -> None:
        self.url = url
        self.status = status
        self.path = path
        super().__init__(message)


class APIError(CloudRelayError):
    """The provider rejected a request or returned an unusable response."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        body: str | None = None,
        request_id: str | None = None,
    ) -> None:
        self.status = status
        self.body = body
        self.request_id = request_id
        super().__init__(message)


class QueueTimeout(CloudRelayError):
    """A queued job did not reach a terminal status within max_wait_sec."""

    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        self.request_id = request_id
        super().__init__(message)


class PollingCancelled(CloudRelayError):
    """The caller's should_cancel callback stopped polling."""

    def __init__(self, message: str, *, request_id: str | None = None) -> None:
        self.request_id = request_id
        super().__init__(message)
