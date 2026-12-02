# API reference

Everything importable from the package:

```python
from cloudrelay import (
    Client, call, download, EndpointSpec, Job, JobStatus, Progress,
    load_endpoint, load_endpoints,
    APIError, CloudRelayError, ConfigurationError, DownloadError, ExtractionError,
    PollingCancelled, QueueTimeout, ResponseValidationError, SchemaValidationError, SpecError,
)
```

## call

```python
call(endpoint, payload, api_key=None, *, file=None, should_cancel=None, on_status=None,
     on_progress=None, timeout=60.0, max_attempts=4, retry_delay=None, retry_submit=False,
     http=None)
```

One-shot call. Opens a `Client`, runs one endpoint, closes it. It takes the same call arguments as
`Client.call` plus the client options.

## download

```python
download(url, path, *, timeout=60.0, max_bytes=None, chunk_size=1048576,
         on_progress=None, http=None, allow_redirects=False) -> Path
```

Streams a result URL to `path` and returns the path. The body is written to `<name>.part` and renamed
on success. No API key is sent. The URL must be https and must not use localhost or a literal private,
link-local, reserved, or unspecified address. Redirects are refused unless `allow_redirects=True`.

| Argument | Type | Meaning |
| --- | --- | --- |
| `url` | `str` | Result URL from `outputs`. |
| `path` | `str` or `Path` | Destination file. Parent directories must exist. |
| `timeout` | `float` | Per-request timeout in seconds. |
| `max_bytes` | `int` or `None` | Abort when the body is larger. Checked against `Content-Length` and while streaming. |
| `chunk_size` | `int` | Read size in bytes, default 1 MiB. |
| `on_progress` | callable `(downloaded, total)` | Called after each chunk. `total` is `None` without `Content-Length`. |
| `http` | `requests.Session` or `None` | Inject a session for tests. Injected sessions are not closed. |
| `allow_redirects` | `bool` | Follow redirects. Off by default, consistent with the client. |

Failures raise `DownloadError` with `url`, `status`, and `path`; the partial file is removed.

## Client

```python
Client(*, timeout=60.0, max_attempts=4, retry_delay=None, retry_submit=False, http=None)
```

A reusable HTTP session. Each call names its endpoint and its `api_key`. Use it as a context manager;
the connection pool closes on exit.

| Argument | Type | Meaning |
| --- | --- | --- |
| `timeout` | `float` | Per-request timeout in seconds. |
| `max_attempts` | `int` | Attempts for retryable failures: 429, 500, 502, 503, 504, timeouts, transport errors. |
| `retry_delay` | callable attempt number to seconds | Defaults to exponential backoff with jitter, capped at 8s. |
| `retry_submit` | `bool` | Retry POSTs after transport errors and 5xx. Off by default, because a retried submit can create a second paid job. 429 is always retried. |
| `http` | `requests.Session` or `None` | Inject a session for tests or a shared connection pool. Injected sessions are not closed. |

| Method | Returns | HTTP calls |
| --- | --- | --- |
| `call(endpoint, payload, api_key=None, file=None, should_cancel=None, on_status=None, on_progress=None)` | result dict | Submit, then poll until a terminal state. Blocks. |
| `submit(endpoint, payload, api_key=None, file=None)` | `Job` | One POST. No waiting. |
| `status(job)` | `JobStatus` | One GET. Queue jobs only. |
| `result(job, status=None)` | result dict | Final GET, the terminal status payload, or the submit payload for sync jobs. |
| `close()` | `None` | Closes the pool the client created. |

`endpoint` is an `EndpointSpec` or the raw endpoint JSON object. `api_key` is passed per call, so one
session can serve several providers without leaking a key across them. `file` is a local path for a
multipart endpoint and is rejected for JSON endpoints.

Redirects are never followed, and any 3xx status raises `APIError`. Credentials are attached only when
the request URL has the same origin as the spec's `base_url`; a status or result URL on another host is
fetched without auth. Provider-supplied URLs must be https and must not resolve to a literal localhost,
private, link-local, reserved, or unspecified address.

If the spec declares `response_code_path`, a value outside `response_code_values` raises `APIError`
with the provider body. If a declared output resolves to an empty list, `ExtractionError` is raised with
the endpoint, request id, and raw payload.

Logs go to the `cloudrelay` logger (`cloudrelay.client`) at INFO for submission, waiting, and terminal
states, at DEBUG for polls and requests, and at WARNING for retries. The package installs no handlers.

The result dict has four keys:

```python
{
    "endpoint": "example_image_sync",
    "request_id": None,           # remote job id, or None for sync endpoints
    "outputs": {"images": [...]}, # one list per declared output
    "raw": {...},                 # validated final payload
}
```

`call()` arguments:

- `should_cancel`: called before each poll. Return `True` to raise `PollingCancelled` between iterations.
- `on_status`: called with the state value whenever it changes, including the terminal state.
- `on_progress`: called with a `Progress` on every poll, for time-based status displays.

## Job

Returned by `submit()`. Pass it to `status()` and `result()`.

| Field | Meaning |
| --- | --- |
| `spec` | The endpoint this job belongs to. |
| `request_id` | Remote job id from `request_id_path`, or `None`. |
| `status_url` | Status endpoint, from `status_url_path` or `status_url_template`. |
| `response_url` | Result endpoint, or `None` when `response_source` is `status`. |
| `submitted` | Raw JSON returned by the submit call. |
| `api_key` | Key used for the submit, reused by `status()` and `result()`. Hidden from `repr`. |

## JobStatus

Returned by `status()`.

| Field | Meaning |
| --- | --- |
| `state` | State value read from `status_field`. |
| `done` | `state` is in `completed_values`. |
| `failed` | `state` is in `failed_values`. |
| `raw` | Raw JSON of the status response. |

## Progress

Passed to `on_progress` on every poll of a queue endpoint.

| Field | Meaning |
| --- | --- |
| `endpoint` | Endpoint name. |
| `request_id` | Remote job id, or `None`. |
| `state` | State value read from `status_field`. |
| `elapsed_sec` | Seconds since the call started. |
| `polls` | Number of status requests so far, starting at 1. |
| `max_wait_sec` | The endpoint's polling budget. |

## EndpointSpec

Compiled endpoint definition. `load_endpoint()` and `load_endpoints()` return these; the client also
accepts a plain dict.

```python
EndpointSpec.from_dict(data, source="<dict>")
```

| Field | Meaning |
| --- | --- |
| `name` | Unique endpoint name. |
| `provider` | Optional label. The engine never reads it. |
| `base_url` | Scheme and host. |
| `path` | Path appended to `base_url`. |
| `method` | HTTP method, uppercased. |
| `auth` | `AuthSpec` or `None`. |
| `execution` | `ExecutionSpec`. |
| `outputs` | List of `{name, type, path}`. |
| `request_schema` | JSON Schema for the request body. |
| `response_schema` | JSON Schema for the final payload, or `None`. |
| `request_encoding` | `json` or `multipart`. Multipart endpoints send the payload as form fields plus one file. |
| `file_field` | Form field name for the file, default `file`. |
| `response_code_path` | Dot path to a provider status code, or `None`. |
| `response_code_values` | Accepted code values, default `(200,)`. |
| `request_validator` | Compiled `Draft202012Validator`. |
| `response_validator` | Compiled validator, or `None`. |

| Member | Meaning |
| --- | --- |
| `url` | `base_url` and `path` joined. |
| `validate_request(payload)` | Returns a defaulted copy, or raises `SchemaValidationError`. Never mutates the caller's dict. |
| `validate_response(data, request_id=None)` | Returns the payload, or raises `ResponseValidationError` with the request id. |
| `get_input_metadata()` | Maps request properties to `type`, `required`, and any of `default`, `enum`, `minimum`, `maximum`, `description`. For building UIs. |

## AuthSpec

| Field | Meaning |
| --- | --- |
| `header` | Header name, such as `Authorization`. |
| `prefix` | Text before the key, such as `"Bearer "`. |

## ExecutionSpec

| Field | Default | Meaning |
| --- | --- | --- |
| `mode` | required | `sync` or `queue`. |
| `poll_interval_sec` | `1.5` | Delay between polls. |
| `max_wait_sec` | `300.0` | Total polling budget before `QueueTimeout`. |
| `status_url_path` | `"status_url"` | Path to a status URL in the submit response. |
| `response_url_path` | `"response_url"` | Path to a result URL in the submit response. |
| `status_url_template` | `None` | URL with `{request_id}`, used when no status URL is returned. |
| `response_source` | `"url"` | `url` fetches the result; `status` reuses the terminal status payload. |
| `request_id_path` | `"request_id"` | Path to the job id. |
| `status_field` | `"status"` | Path to the state value. |
| `completed_values` | `("COMPLETED",)` | Values that mean done. |
| `failed_values` | `("FAILED", "CANCELLED", "ERROR")` | Values that mean failed. |

`ExecutionSpec.from_dict(data, source)` builds one and rejects negative or non-finite intervals, empty
or overlapping terminal state lists, and templates that do not use exactly `{request_id}`.

`EndpointSpec.from_dict` also rejects unknown keys, a missing `request_schema`, a non-https `base_url`,
an unsupported method, and a mismatched `status_url_template` origin.

## Loading functions

```python
load_endpoint(path) -> EndpointSpec
load_endpoints(path) -> dict[str, EndpointSpec]
```

`load_endpoint` reads one JSON file. `load_endpoints` reads a file or every `*.json` under a folder,
recursively, and returns them keyed by `name`. A duplicate name or an invalid schema raises `SpecError`.

## Multipart uploads

An upload endpoint is a normal spec with `"request_encoding": "multipart"` and `"mode": "sync"`. The
payload is validated against `request_schema` and sent as text form fields. The `file` argument to
`call()` or `submit()` is opened and sent as the file part, with the MIME type guessed from the
filename. `file_field` names the form field, default `file`.

```json
{
  "name": "example_upload",
  "base_url": "https://uploads.example.com",
  "path": "/files",
  "auth": { "header": "Authorization", "prefix": "Bearer " },
  "execution": { "mode": "sync" },
  "request_encoding": "multipart",
  "file_field": "file",
  "outputs": [{ "name": "url", "type": "url", "path": "data.url" }],
  "request_schema": { "type": "object", "required": ["kind"], "properties": { "kind": { "type": "string" } } }
}
```

## Exceptions

All inherit from `CloudRelayError`.

| Exception | Raised when | Extra attributes |
| --- | --- | --- |
| `ConfigurationError` | No API key, unknown endpoint in the CLI, no status URL for a job. | |
| `SpecError` | Endpoint file missing, malformed, duplicate name, invalid schema. | |
| `SchemaValidationError` | Request payload fails `request_schema`. | `endpoint`, `errors` |
| `ResponseValidationError` | Final payload fails `response_schema`. | `endpoint`, `errors`, `snippet`, `request_id` |
| `ExtractionError` | An output path does not resolve or resolves to an empty list. | `endpoint`, `request_id`, `raw` |
| `DownloadError` | A result URL cannot be streamed to a file. | `url`, `status`, `path` |
| `APIError` | Non-retryable HTTP status, retries exhausted, failed job, unusable body. | `status`, `body`, `request_id` |
| `QueueTimeout` | Polling exceeded `max_wait_sec`. | `request_id` |
| `PollingCancelled` | `should_cancel` returned `True`. | `request_id` |

## Output paths

Each output path is resolved against the final payload. Keys, indexes, and wildcards are supported:
`video.url`, `data[0].url`, `images[*].url`, `data.response.data[*].audio_url`. Every output returns a
list, and a missing key or an empty result raises `ExtractionError`.

See [adding-endpoints.md](adding-endpoints.md) for the endpoint file format.
