"""Schema-driven HTTP client for declared generation endpoints."""

from __future__ import annotations

import ipaddress
import json
import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit

import requests

from .exceptions import (
    APIError,
    ConfigurationError,
    ExtractionError,
    PollingCancelled,
    QueueTimeout,
)
from .extractors import dig, extract_outputs
from .spec import EndpointSpec, origin_of

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def _default_delay(attempt: int) -> float:
    """Exponential backoff with jitter: attempt 1 starts at 0.5s, capped at 8s."""
    return min(8.0, 0.5 * (2 ** (attempt - 1))) * (0.5 + random.random() / 2)


def _snippet(text: str | None) -> str:
    return (text or "")[:1000]


def _as_spec(endpoint: EndpointSpec | Mapping[str, Any]) -> EndpointSpec:
    if isinstance(endpoint, EndpointSpec):
        return endpoint
    return EndpointSpec.from_dict(endpoint, source="<spec>")


def _forbidden_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _checked_provider_url(spec: EndpointSpec, url: str, request_id: str | None) -> str:
    """Reject provider-supplied URLs that could reach internal services or use plain HTTP."""
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError as error:
        raise APIError(
            f"{spec.name}: invalid response URL {url!r}: {error}", request_id=request_id
        ) from error
    if parts.scheme != "https" or not parts.hostname:
        raise APIError(
            f"{spec.name}: response URL must be https: {url!r}", request_id=request_id
        )
    if parts.username or parts.password:
        raise APIError(
            f"{spec.name}: response URL must not contain user info",
            request_id=request_id,
        )
    if _forbidden_host(parts.hostname):
        raise APIError(
            f"{spec.name}: response URL host is not allowed: {parts.hostname}",
            request_id=request_id,
        )
    return url


@dataclass(frozen=True)
class Job:
    """A submitted task. Pass it to status() to poll and to result() when it finishes."""

    spec: EndpointSpec
    request_id: str | None
    status_url: str | None
    response_url: str | None
    submitted: Any
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class JobStatus:
    """One status poll: the raw state value and whether it is terminal."""

    state: Any
    done: bool
    failed: bool
    raw: Any


@dataclass(frozen=True)
class Progress:
    """Snapshot passed to on_progress on every poll of a queue endpoint."""

    endpoint: str
    request_id: str | None
    state: Any
    elapsed_sec: float
    polls: int
    max_wait_sec: float


class Client:
    """A reusable HTTP session. Each call names its endpoint and its api_key."""

    def __init__(
        self,
        *,
        timeout: float = 60.0,
        max_attempts: int = 4,
        retry_delay: Callable[[int], float] | None = None,
        retry_submit: bool = False,
        http: requests.Session | None = None,
    ) -> None:
        """Transport settings only. Pass api_key to each call.

        retry_submit retries POSTs after transport errors and 5xx responses. Off by default,
        because a retried submit can create a second paid job.
        """
        self._timeout = timeout
        self._http = http if http is not None else requests.Session()
        self._owns_http = http is None
        self._max_attempts = max_attempts
        self._retry_delay = retry_delay if retry_delay is not None else _default_delay
        self._retry_submit = retry_submit

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def call(
        self,
        endpoint: EndpointSpec | Mapping[str, Any],
        payload: Mapping[str, Any],
        api_key: str | None = None,
        file: str | Path | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_status: Callable[[Any], None] | None = None,
        on_progress: Callable[["Progress"], None] | None = None,
    ) -> dict[str, Any]:
        """Submit, poll until finished, and return the normalized result.

        Convenience wrapper around submit(), status(), and result(). Use those three directly
        when the polling loop belongs to the caller. on_status fires on state changes;
        on_progress fires on every poll with elapsed time and poll count.
        """
        job = self.submit(endpoint, payload, api_key, file)
        spec = job.spec
        if spec.execution.mode == "sync":
            result = self._result(spec, None, spec.validate_response(job.submitted))
            logger.info("%s: request completed", spec.name)
            return result

        execution = spec.execution
        logger.info(
            "%s: waiting for task %s (up to %ss)",
            spec.name,
            job.request_id,
            execution.max_wait_sec,
        )
        started = time.monotonic()
        deadline = started + execution.max_wait_sec
        polls = 0
        last_state = None
        while True:
            if should_cancel is not None and should_cancel():
                raise PollingCancelled(
                    f"{spec.name}: polling cancelled by the caller", request_id=job.request_id
                )

            status = self.status(job)
            polls += 1
            if on_progress is not None:
                on_progress(
                    Progress(
                        endpoint=spec.name,
                        request_id=job.request_id,
                        state=status.state,
                        elapsed_sec=time.monotonic() - started,
                        polls=polls,
                        max_wait_sec=execution.max_wait_sec,
                    )
                )
            if status.state != last_state:
                logger.debug("%s: task %s is %s", spec.name, job.request_id, status.state)
                if on_status is not None:
                    on_status(status.state)
                last_state = status.state

            if status.done:
                logger.info(
                    "%s: task %s finished as %s", spec.name, job.request_id, status.state
                )
                break
            if status.failed:
                logger.warning(
                    "%s: task %s failed as %s", spec.name, job.request_id, status.state
                )
                raise APIError(
                    f"{spec.name}: job {job.request_id} ended with status {status.state}",
                    body=_snippet(json.dumps(status.raw, default=str)),
                    request_id=job.request_id,
                )

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise QueueTimeout(
                    f"{spec.name}: job {job.request_id} still {status.state} after "
                    f"{execution.max_wait_sec}s",
                    request_id=job.request_id,
                )
            time.sleep(min(execution.poll_interval_sec, remaining))

        return self.result(job, status)

    def submit(
        self,
        endpoint: EndpointSpec | Mapping[str, Any],
        payload: Mapping[str, Any],
        api_key: str | None = None,
        file: str | Path | None = None,
    ) -> Job:
        """Send one request and return the job handle. No polling, no waiting.

        file is the local path for a multipart endpoint. It is rejected for JSON endpoints.
        """
        spec = _as_spec(endpoint)
        file_path: Path | None = None
        if spec.request_encoding == "multipart":
            if file is None:
                raise ConfigurationError(f"{spec.name}: pass file= for a multipart endpoint")
            file_path = Path(file)
            if not file_path.is_file():
                raise ConfigurationError(f"{spec.name}: file not found: {file_path}")
        elif file is not None:
            raise ConfigurationError(f"{spec.name}: file= is only valid for multipart endpoints")

        body = spec.validate_request(payload)
        submitted = self._json(
            self._send(
                spec.method,
                spec.url,
                headers=self._auth_headers(spec, api_key, spec.url),
                body=body,
                file_path=file_path,
                file_field=spec.file_field,
                retry=self._retry_submit,
            )
        )
        self._check_code(spec, submitted)
        job = self._job(spec, submitted, api_key)
        if job.request_id:
            logger.info("%s: submitted task %s", spec.name, job.request_id)
        return job

    def status(self, job: Job) -> JobStatus:
        """Check the job once and report its current state."""
        spec = job.spec
        execution = spec.execution
        if not job.status_url:
            raise ConfigurationError(f"{spec.name}: this job has no status URL")
        url = _checked_provider_url(spec, job.status_url, job.request_id)
        data = self._json(
            self._send(
                "GET",
                url,
                headers=self._auth_headers(spec, job.api_key, url),
                request_id=job.request_id,
            ),
            job.request_id,
        )
        self._check_code(spec, data, job.request_id)
        state = dig(data, execution.status_field)
        if state is None:
            raise APIError(
                f"{spec.name}: status response has no value at {execution.status_field!r}",
                body=_snippet(json.dumps(data, default=str)),
                request_id=job.request_id,
            )
        return JobStatus(
            state=state,
            done=state in execution.completed_values,
            failed=state in execution.failed_values,
            raw=data,
        )

    def result(self, job: Job, status: JobStatus | None = None) -> dict[str, Any]:
        """Fetch, validate, and extract the final payload.

        status is required when the spec takes its result from the final status response.
        """
        spec = job.spec
        execution = spec.execution
        if execution.mode == "sync":
            return self._result(spec, None, spec.validate_response(job.submitted))
        if execution.response_source == "status":
            if status is None:
                raise ConfigurationError(
                    f"{spec.name}: pass the final status to result() for "
                    "response_source 'status'"
                )
            final = status.raw
        else:
            if not job.response_url:
                raise ConfigurationError(f"{spec.name}: this job has no response URL")
            url = _checked_provider_url(spec, job.response_url, job.request_id)
            final = self._json(
                self._send(
                    "GET",
                    url,
                    headers=self._auth_headers(spec, job.api_key, url),
                    request_id=job.request_id,
                ),
                job.request_id,
            )
        self._check_code(spec, final, job.request_id)
        return self._result(spec, job.request_id, spec.validate_response(final, job.request_id))

    def _check_code(
        self, spec: EndpointSpec, data: Any, request_id: str | None = None
    ) -> None:
        """Map a provider response code to APIError when the spec declares one."""
        if spec.response_code_path is None:
            return
        code = dig(data, spec.response_code_path)
        if code not in spec.response_code_values:
            raise APIError(
                f"{spec.name}: provider returned code {code!r}",
                body=_snippet(json.dumps(data, default=str)),
                request_id=request_id,
            )

    def _job(self, spec: EndpointSpec, submitted: Any, api_key: str | None) -> Job:
        execution = spec.execution
        request_id = dig(submitted, execution.request_id_path)
        request_id = None if request_id is None else str(request_id)
        if execution.mode == "sync":
            return Job(
                spec=spec,
                request_id=None,
                status_url=None,
                response_url=None,
                submitted=submitted,
                api_key=api_key,
            )

        status_url = dig(submitted, execution.status_url_path)
        if not status_url and execution.status_url_template:
            if request_id is None:
                raise APIError(
                    f"{spec.name}: submit response has no task id at {execution.request_id_path!r}",
                    body=_snippet(json.dumps(submitted, default=str)),
                )
            status_url = execution.status_url_template.format(
                request_id=quote(request_id, safe="")
            )
        if not isinstance(status_url, str) or not status_url:
            raise APIError(
                f"{spec.name}: submit response has no value at {execution.status_url_path!r}",
                body=_snippet(json.dumps(submitted, default=str)),
                request_id=request_id,
            )
        response_url = (
            _required_url(spec, submitted, execution.response_url_path, request_id)
            if execution.response_source == "url"
            else None
        )
        return Job(
            spec=spec,
            request_id=request_id,
            status_url=status_url,
            response_url=response_url,
            submitted=submitted,
            api_key=api_key,
        )

    def _auth_headers(
        self, spec: EndpointSpec, api_key: str | None, url: str
    ) -> dict[str, str]:
        if spec.auth is None:
            return {}
        # Never send credentials to a host the spec did not declare.
        if origin_of(url) != origin_of(spec.base_url):
            return {}
        key = (api_key or "").strip()
        if not key:
            raise ConfigurationError(
                f"{spec.name}: pass api_key= when calling an endpoint that needs auth"
            )
        return {spec.auth.header: f"{spec.auth.prefix}{key}"}

    def _send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Any = None,
        request_id: str | None = None,
        file_path: Path | None = None,
        file_field: str = "file",
        retry: bool = True,
    ) -> requests.Response:
        attempt = 0
        while True:
            attempt += 1
            try:
                response = self._attempt(
                    method, url, headers, body, request_id, file_path, file_field
                )
            except (requests.Timeout, requests.ConnectionError) as error:
                if not retry:
                    raise APIError(
                        f"{method} {url} failed: {error}", request_id=request_id
                    ) from error
                if attempt >= self._max_attempts:
                    raise APIError(
                        f"{method} {url} failed after {self._max_attempts} attempts: {error}",
                        request_id=request_id,
                    ) from error
                delay = self._retry_delay(attempt)
                logger.warning(
                    "%s %s failed (%s); retrying in %.1fs", method, url, error, delay
                )
                time.sleep(delay)
                continue
            except requests.RequestException as error:
                raise APIError(
                    f"{method} {url} failed: {error}", request_id=request_id
                ) from error

            if response.status_code in RETRYABLE_STATUS:
                # 429 means the request was not processed, so it is safe even for a POST.
                can_retry = retry or response.status_code == 429
                if can_retry and attempt < self._max_attempts:
                    delay = self._retry_delay(attempt)
                    logger.warning(
                        "%s %s returned HTTP %s; retrying in %.1fs",
                        method,
                        url,
                        response.status_code,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise APIError(
                    f"{method} {url} returned HTTP {response.status_code}",
                    status=response.status_code,
                    body=_snippet(response.text),
                    request_id=request_id,
                )
            if response.status_code >= 300:
                raise APIError(
                    f"{method} {url} returned HTTP {response.status_code}",
                    status=response.status_code,
                    body=_snippet(response.text),
                    request_id=request_id,
                )
            return response

    def _attempt(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        request_id: str | None,
        file_path: Path | None,
        file_field: str,
    ) -> requests.Response:
        parts = urlsplit(url)
        logger.debug("%s %s://%s%s", method, parts.scheme, parts.netloc, parts.path)
        # Redirects are refused everywhere so credentials cannot follow a 3xx to another host.
        allow_redirects = False
        if file_path is None:
            return self._http.request(
                method,
                url,
                headers=dict(headers),
                json=body,
                timeout=self._timeout,
                allow_redirects=allow_redirects,
            )
        # Reopen per attempt so a retry sends the whole file again.
        with file_path.open("rb") as handle:
            return self._http.request(
                method,
                url,
                headers=dict(headers),
                data=body,
                files={file_field: (file_path.name, handle)},
                timeout=self._timeout,
                allow_redirects=allow_redirects,
            )

    def _json(self, response: requests.Response, request_id: str | None = None) -> Any:
        try:
            return response.json()
        except ValueError as error:
            raise APIError(
                f"{response.url} returned a non-JSON body",
                status=response.status_code,
                body=_snippet(response.text),
                request_id=request_id,
            ) from error

    def _result(self, spec: EndpointSpec, request_id: str | None, raw: Any) -> dict[str, Any]:
        try:
            outputs = extract_outputs(spec.outputs, raw)
        except ExtractionError as error:
            raise ExtractionError(
                str(error), endpoint=spec.name, request_id=request_id, raw=raw
            ) from error
        for output in spec.outputs:
            if not outputs.get(output["name"]):
                raise ExtractionError(
                    f"output {output['name']!r} resolved to an empty list",
                    endpoint=spec.name,
                    request_id=request_id,
                    raw=raw,
                )
        return {
            "endpoint": spec.name,
            "request_id": request_id,
            "outputs": outputs,
            "raw": raw,
        }


def call(
    endpoint: EndpointSpec | Mapping[str, Any],
    payload: Mapping[str, Any],
    api_key: str | None = None,
    *,
    file: str | Path | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_status: Callable[[Any], None] | None = None,
    on_progress: Callable[["Progress"], None] | None = None,
    timeout: float = 60.0,
    max_attempts: int = 4,
    retry_delay: Callable[[int], float] | None = None,
    retry_submit: bool = False,
    http: requests.Session | None = None,
) -> dict[str, Any]:
    """One-shot call: opens a session, runs the endpoint, closes the session."""
    with Client(
        timeout=timeout,
        max_attempts=max_attempts,
        retry_delay=retry_delay,
        retry_submit=retry_submit,
        http=http,
    ) as client:
        return client.call(
            endpoint,
            payload,
            api_key,
            file,
            should_cancel,
            on_status,
            on_progress,
        )


def _required_url(
    spec: EndpointSpec, data: Any, path: str, request_id: str | None
) -> str:
    value = dig(data, path)
    if not isinstance(value, str) or not value:
        raise APIError(
            f"{spec.name}: submit response has no URL at {path!r}",
            body=_snippet(json.dumps(data, default=str)),
            request_id=request_id,
        )
    return value
