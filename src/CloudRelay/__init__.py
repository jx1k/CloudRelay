"""Schema-driven HTTP client for media generation APIs."""

from __future__ import annotations

from .client import Job, JobStatus, Progress, SchemaAPIClient, call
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

__all__ = [
    "APIError",
    "CloudRelayError",
    "ConfigurationError",
    "EndpointSpec",
    "ExtractionError",
    "Job",
    "JobStatus",
    "PollingCancelled",
    "Progress",
    "QueueTimeout",
    "ResponseValidationError",
    "SchemaAPIClient",
    "SchemaValidationError",
    "SpecError",
    "call",
    "load_endpoint",
    "load_endpoints",
]
