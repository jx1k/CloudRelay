# Adding endpoints

Instructions for adding support for a new JSON media API. Read one doc page, write one JSON file,
verify locally. No Python changes; the engine is generic.

## Layout

```text
endpoints/
  examples/              generic examples
  <provider>/models/     one spec per model
  <provider>/uploads/    multipart upload endpoints
  <provider>/utilities/  endpoints that operate on an existing task
```

`load_endpoints` reads recursively, so nesting does not affect loading.

## Fast path

1. Copy the endpoint's request example from the provider docs. That is your `request_schema` body,
   including wrapper fields such as `model` and `input`. Do not flatten it.
2. Fill `name`, `base_url`, `path`, `method`, and `auth` from the docs.
3. Choose `execution.mode` with the decision table below.
4. Set `outputs` paths from a documented success response, not from prose.
5. Run the two checks in Verify. Fix until both pass.

One endpoint per file in `endpoints/`, named after `name`. Every difference between providers lives in
those fields.

## Which execution shape

| What the docs show | What to write |
| --- | --- |
| POST response contains the media or its URLs | `"execution": {"mode": "sync"}` |
| POST returns a job id and a status URL | queue mode, default `status_url_path` |
| POST returns a job id only | queue mode plus `status_url_template` with `{request_id}` |
| Status payload eventually contains the media | `"response_source": "status"` |
| A separate result GET returns the media | `"response_source": "url"` (default) with `response_url_path` |
| State strings and terminal values | `status_field`, `completed_values`, `failed_values` |

If the docs answer none of these, stop and mark the endpoint unimplemented. Do not invent paths.

## Spec skeleton

```json
{
  "name": "acme_text_to_image",
  "provider": "acme",
  "base_url": "https://api.acme.test",
  "path": "/v1/images",
  "method": "POST",
  "auth": { "header": "Authorization", "prefix": "Bearer " },
  "execution": { "mode": "sync" },
  "outputs": [{ "name": "images", "type": "image_url", "path": "data[*].url" }],
  "request_schema": {
    "type": "object",
    "required": ["prompt"],
    "properties": { "prompt": { "type": "string", "minLength": 1 } }
  },
  "response_schema": { "type": "object", "required": ["data"] }
}
```

## auth

The module never reads environment variables and never stores keys. `auth` declares only the header
name and prefix. Whoever calls obtains the key and passes it to each `call(..., api_key=...)`. A missing
key raises `ConfigurationError` before any request. `prefix` is concatenated verbatim, so keep the
trailing space (`"Key "`, `"Bearer "`) or use `""` for a bare token.

## execution

Sync mode sends one request and validates the response.

Queue mode sends the request, polls, then fetches the result:

| Field | Default | Meaning |
| --- | --- | --- |
| `request_id_path` | `request_id` | Dot path to the job id. Used in errors and the URL template. |
| `status_url_path` | `status_url` | Dot path to a status URL in the submit response. |
| `status_url_template` | none | URL with `{request_id}`, used when no status URL is returned. The id is URL-quoted. |
| `response_url_path` | `response_url` | Dot path to a result URL. Read only when `response_source` is `url`. |
| `response_source` | `url` | `url` fetches the result; `status` reuses the terminal status payload. |
| `status_field` | `status` | Dot path to the state value. |
| `completed_values` | `["COMPLETED"]` | Exact values that mean finished. |
| `failed_values` | `["FAILED", "CANCELLED", "ERROR"]` | Exact values that mean failed. |
| `poll_interval_sec` | `1.5` | Delay between polls. |
| `max_wait_sec` | `300.0` | Total budget before `QueueTimeout`. Raise it for video jobs. |

The loop: POST, read the id and URLs, GET the status, compare the state exactly, sleep between polls,
then take the terminal status payload or GET the result URL, validate, extract. A `null` state raises
`APIError`. Every polling error carries `request_id`. A template must be https, must use plain
`{request_id}` without conversions or format specs, and must share the spec's `base_url` origin.
Credentials are never sent to another host. A status or result URL returned by the provider must be
https and must not point at localhost or a literal private, link-local, reserved, or unspecified
address; otherwise the call fails before the request.

## Multipart uploads

An endpoint that takes a file instead of JSON adds two keys:

```json
"request_encoding": "multipart",
"file_field": "file"
```

`request_schema` then describes the text form fields, not the file. The caller passes the local path as
`call(endpoint, payload, file=...)`, and the MIME type is guessed from the filename. Multipart endpoints
must use `"mode": "sync"`. Without a file argument the client raises `ConfigurationError` before any
request.

## outputs

```json
"outputs": [{ "name": "images", "type": "image_url", "path": "data.response.resultUrls[*]" }]
```

Paths support keys, indexes, and wildcards: `video.url`, `data[0].url`, `images[*].url`,
`output[*].content[*].text`. `type` is a label only.

Every output returns a list, even for one value. A missing key or bad index raises `ExtractionError`,
so the path must match the documented response exactly. Wildcards require a list. An output that
resolves to an empty list also raises `ExtractionError`, with the endpoint, request id, and raw payload.

## request_schema

The schema of the whole HTTP body, not an inner `input`.

- Fixed fields such as the model id: `"type": "string", "const": "acme/model-x", "default": "acme/model-x"`.
  The default fills it for the caller; `const` rejects other values.
- Defaults are injected before validation for object properties, including nested objects the caller
  passed. Defaults inside array items are not filled. The caller's dict is never mutated.
- Keep `additionalProperties: false` only when the provider rejects unknown fields.
- `format` is ignored by the validator; use enums and bounds for real checks.

## response_schema

Optional. Applied to the final payload only: sync response, result GET, or terminal status payload.
Failure raises `ResponseValidationError` with field errors, a snippet, and the request id. Keep required
fields minimal.

## response_code_path

Providers often return HTTP 200 with an error code in the body. Declare the path so those bodies do not
look like success:

```json
"response_code_path": "code",
"response_code_values": [200]
```

`response_code_values` defaults to `[200]`. Anything else raises `APIError` with the provider body and
the known request id. The check runs after submit, after every status poll, and on the final payload.

## Spec validation

Loading is strict. Unknown top-level, execution, auth, or output keys raise `SpecError`, as do a missing
`request_schema`, a base URL that is not https, an unsupported method, a negative poll interval, empty
or overlapping terminal state lists, and templates without exactly `{request_id}`. Failing at load time
beats failing after a paid request.

## Examples

Sync:

```json
{
  "name": "acme_image_sync",
  "base_url": "https://api.acme.test",
  "path": "/v1/images",
  "auth": { "header": "Authorization", "prefix": "Bearer " },
  "execution": { "mode": "sync" },
  "outputs": [{ "name": "images", "type": "image_url", "path": "data[*].url" }],
  "request_schema": {
    "type": "object",
    "required": ["prompt"],
    "properties": { "prompt": { "type": "string", "minLength": 1 } }
  }
}
```

Queue with a constructed status URL and the media inside the status payload:

```json
{
  "name": "acme_video_status_result",
  "base_url": "https://api.acme.test",
  "path": "/v1/createTask",
  "auth": { "header": "Authorization", "prefix": "Bearer " },
  "execution": {
    "mode": "queue",
    "request_id_path": "data.taskId",
    "status_url_template": "https://api.acme.test/v1/jobs/{request_id}",
    "response_source": "status",
    "status_field": "data.state",
    "completed_values": ["success"],
    "failed_values": ["fail"],
    "poll_interval_sec": 3.0,
    "max_wait_sec": 900.0
  },
  "outputs": [{ "name": "videos", "type": "video_url", "path": "data.response.resultUrls[*]" }],
  "request_schema": {
    "type": "object",
    "required": ["model", "input"],
    "properties": {
      "model": { "type": "string", "const": "acme/video", "default": "acme/video" },
      "input": { "type": "object", "required": ["prompt"], "properties": { "prompt": { "type": "string" } } }
    }
  }
}
```

Queue with a returned status URL and a separate result GET: same fields, keep `status_url_path` and
`response_url_path`, drop `status_url_template`, leave `response_source` at `url`.

## Verify

1. Load it, which compiles both schemas:

   ```pwsh
   python -c "from cloudrelay import load_endpoint; print(load_endpoint('endpoints/<provider>/models/<name>.json').url)"
   ```

2. Check local validation with a dummy key so no request is attempted:

   ```pwsh
   cloudrelay acme_video_status_result --api-key dummy --json '{}'
   ```

   Expect a schema error such as `'input' is a required property`, not a network error.

3. Exercise polling offline with a fake `requests.Session`, or add a test. Assert the request sequence
   (POST, status GET, result GET) and the extracted outputs. Run `pytest`.

4. With a real key, run one small job with `--raw` and confirm the result paths before trusting a
   batch.

## Mistakes that waste a review round

- Schema written for the inner `input` only, so `model` and wrappers are rejected.
- Wrong state case. Comparison is exact.
- `response_source: "status"` when the terminal payload has no result fields.
- Output path one level off. Extraction fails loudly, so this is caught, but it costs a cycle.
- Default `max_wait_sec` on video models.
- Duplicate `name` across files, including subfolders.
- Marking a queued API as `sync`.

## Done criteria

- `load_endpoints` loads the file without `SpecError`.
- Request schema matches the docs; fixed values use `const` plus `default`.
- Queue specs name the id, status URL, result source, and state values.
- Output paths match a documented or mocked success payload.
