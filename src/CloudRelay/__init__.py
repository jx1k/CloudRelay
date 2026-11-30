"""Schema-driven HTTP client for media generation APIs."""

from __future__ import annotations

from .client import Job, JobStatus, SchemaAPIClient
from .endpoints import load_endpoint, load_endpoints
from .exceptions import (
    APIError,
    CloudRelayError,
    ConfigurationError,
    ExtractionError,
    PollingCancelled,
    QueueTimeout,
    ResponseValidationError,
    SchemaValidationError,
    SpecError,
)
from .spec import EndpointSpec
from .upload import upload_file

__all__ = [
    "APIError",
    "CloudRelayError",
    "ConfigurationError",
    "EndpointSpec",
    "ExtractionError",
    "Job",
    "JobStatus",
    "PollingCancelled",
    "QueueTimeout",
    "ResponseValidationError",
    "SchemaAPIClient",
    "SchemaValidationError",
    "SpecError",
    "load_endpoint",
    "load_endpoints",
    "upload_file",
]
