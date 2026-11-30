# API reference

Everything importable from the package:

```python
from CloudRelay import (
    SchemaAPIClient, EndpointSpec, Job, JobStatus,
    load_endpoint, load_endpoints, upload_file,
    APIError, CloudRelayError, ConfigurationError, ExtractionError,
    PollingCancelled, QueueTimeout, ResponseValidationError, SchemaValidationError, SpecError,
)
```

## SchemaAPIClient

```python
SchemaAPIClient(spec, api_key=None, *, timeout=60.0, max_attempts=4, retry_wait=None, http=None)
```

Executes exactly one endpoint. Use it as a context manager; the HTTP connection pool closes on exit.

| Argument | Type | Meaning |
| --- | --- | --- |
| `spec` | `EndpointSpec` or `dict` | Parsed spec, or the raw endpoint JSON object. |
| `api_key` | `str` or `None` | Token for the `auth` header. Not needed for public endpoints. |
| `timeout` | `float` | Per-request timeout in seconds. |
| `max_attempts` | `int` | Attempts for retryable failures: 429, 500, 502, 503, 504, timeouts, transport errors. |
| `retry_wait` | tenacity wait strategy | Defaults to exponential backoff with jitter. |
| `http` | `httpx.Client` or `None` | Inject a client for tests or a shared pool. Injected clients are not closed. |

| Method | Returns | HTTP calls |
| --- | --- | --- |
| `call(payload, should_cancel=None, on_status=None)` | result dict | Submit, then poll until a terminal state. Blocks. |
| `submit(payload)` | `Job` | One POST. No waiting. |
| `status(job)` | `JobStatus` | One GET. |
| `result(job, status=None)` | result dict | Final GET, or the terminal status payload. |
| `close()` | `None` | Closes the pool the client created. |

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

## Job

Returned by `submit()`. Pass it to `status()` and `result()`.

| Field | Meaning |
| --- | --- |
| `request_id` | Remote job id from `request_id_path`, or `None`. |
| `status_url` | Status endpoint, from `status_url_path` or `status_url_template`. |
| `response_url` | Result endpoint, or `None` when `response_source` is `status`. |
| `submitted` | Raw JSON returned by the submit call. |

## JobStatus

Returned by `status()`.

| Field | Meaning |
| --- | --- |
| `state` | State value read from `status_field`. |
| `done` | `state` is in `completed_values`. |
| `failed` | `state` is in `failed_values`. |
| `raw` | Raw JSON of the status response. |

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
| `request_validator` | Compiled `Draft202012Validator`. |
| `response_validator` | Compiled validator, or `None`. |

| Member | Meaning |
| --- | --- |
| `url` | `base_url` and `path` joined. |
| `validate_request(payload)` | Returns a defaulted copy, or raises `SchemaValidationError`. Never mutates the caller's dict. |
| `validate_response(data)` | Returns the payload, or raises `ResponseValidationError`. |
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

`ExecutionSpec.from_dict(data, source)` builds one and validates `mode` and `response_source`.

## Loading functions

```python
load_endpoint(path) -> EndpointSpec
load_endpoints(path) -> dict[str, EndpointSpec]
```

`load_endpoint` reads one JSON file. `load_endpoints` reads a file or every `*.json` under a folder,
recursively, and returns them keyed by `name`. A duplicate name or an invalid schema raises `SpecError`.

## upload_file

```python
upload_file(url, path, api_key=None, *, field="file", fields=None, headers=None,
            content_type=None, url_path=None, timeout=120.0, http=None)
```

Posts `path` as `multipart/form-data` and returns the parsed JSON response. `api_key` adds an
`Authorization: Bearer` header, `headers` adds or overrides other headers, `field` names the file part,
and `fields` adds text parts. The MIME type is guessed from the filename unless `content_type` is set.
`url_path` returns a single value from the response instead of the whole body. Raises `APIError` for an
unreadable file, a non-2xx status, or a non-JSON body.

## Exceptions

All inherit from `CloudRelayError`.

| Exception | Raised when | Extra attributes |
| --- | --- | --- |
| `ConfigurationError` | No API key, unknown endpoint in the CLI, no status URL for a job. | |
| `SpecError` | Endpoint file missing, malformed, duplicate name, invalid schema. | |
| `SchemaValidationError` | Request payload fails `request_schema`. | `endpoint`, `errors` |
| `ResponseValidationError` | Final payload fails `response_schema`. | `endpoint`, `errors`, `snippet` |
| `ExtractionError` | An output path does not resolve. | |
| `APIError` | Non-retryable HTTP status, retries exhausted, failed job, unusable body. | `status`, `body`, `request_id` |
| `QueueTimeout` | Polling exceeded `max_wait_sec`. | `request_id` |
| `PollingCancelled` | `should_cancel` returned `True`. | `request_id` |

## Output paths

Each output path is resolved against the final payload. Keys, indexes, and wildcards are supported:
`video.url`, `data[0].url`, `images[*].url`, `data.response.data[*].audio_url`. Every output returns a
list, and a missing key raises `ExtractionError`.

See [adding-endpoints.md](adding-endpoints.md) for the endpoint file format.
