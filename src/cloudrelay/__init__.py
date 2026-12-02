"""Schema-driven HTTP client for media generation APIs."""

from __future__ import annotations

from .client import Client, Job, JobStatus, Progress, call
from .download import download
from .endpoints import load_endpoint, load_endpoints
from .exceptions import (
    APIError,
    CloudRelayError,
    ConfigurationError,
    DownloadError,
    ExtractionError,
    PollingCancelled,
    QueueTimeout,
    ResponseValidationError,
    SchemaValidationError,
    SpecError,
)
from .spec import EndpointSpec

__all__ = [
    "APIError",
    "Client",
    "CloudRelayError",
    "ConfigurationError",
    "DownloadError",
    "EndpointSpec",
    "ExtractionError",
    "Job",
    "JobStatus",
    "PollingCancelled",
    "Progress",
    "QueueTimeout",
    "ResponseValidationError",
    "SchemaValidationError",
    "SpecError",
    "call",
    "download",
    "load_endpoint",
    "load_endpoints",
]
