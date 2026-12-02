# CloudRelay

Schema-driven HTTP client for JSON APIs that generate images, video, audio, or other media. Endpoints
are declared as JSON files; the Python engine validates requests and responses, submits jobs, polls
queued jobs, and extracts asset URLs. No web server, no UI, no PyTorch imports.

## Documentation

- [API reference](docs/api-reference.md): classes, methods, schemas, and exceptions.
- [Adding endpoints](docs/adding-endpoints.md): declare support for a new provider.

## Setup

Requires Python 3.10+.

With pip:

```pwsh
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

On macOS or Linux, activate with `source .venv/bin/activate`.

With [uv](https://docs.astral.sh/uv/):

```pwsh
uv venv
uv pip install -e .
```

For development, install the test tools with `pip install -e ".[dev]"` or
`uv pip install -e ".[dev]"`. The editable install provides the `cloudrelay` command; without it, use
`python -m cloudrelay.cli`.

## API keys

The module never reads environment variables, and no key is stored in an endpoint file. `auth` only
declares how the header is built: `header` and `prefix`. The caller decides where the key comes from
and passes it to each call:

```python
import os

from cloudrelay import Client, load_endpoint

spec = load_endpoint("endpoints/examples/example_sync.json")
with Client() as client:
    result = client.call(spec, {"prompt": "a red fox"}, api_key=os.environ["EXAMPLE_API_KEY"])
```

### Setting the variable

Substitute your own name for `EXAMPLE_API_KEY`. The module reads nothing itself, so the variable only
has to exist where your code runs.

| Shell | Command |
| --- | --- |
| PowerShell, current window | `$env:EXAMPLE_API_KEY = "your-key"` |
| PowerShell, future windows | `setx EXAMPLE_API_KEY "your-key"` |
| Command Prompt | `set EXAMPLE_API_KEY=your-key` |
| macOS or Linux | `export EXAMPLE_API_KEY="your-key"` |

For persistence on macOS and Linux, append the export line to `~/.zshrc` (zsh, the default on macOS) or
`~/.bashrc` (bash), then open a new shell. `setx` also only affects new windows.

One client is a reusable session for any number of providers. Every call passes its own key, so a key
cannot leak from one provider to another. Credentials are only attached to the origin declared in the
spec's `base_url`; a status or result URL on another host is fetched without them. A missing key raises
`ConfigurationError` before any request.

## CLI

```pwsh
$env:EXAMPLE_API_KEY = "your-key"
cloudrelay fal_flux_dev --api-key-env EXAMPLE_API_KEY --json '{"prompt": "a red fox"}'
cloudrelay example_image_sync --api-key-env EXAMPLE_API_KEY --json '{"prompt": "a red fox"}' --raw
python -m cloudrelay.cli fal_flux_dev --api-key-env EXAMPLE_API_KEY --json-file payload.json
```

`--api-key-env` reads the key from an environment variable without putting it on the command line.
`--api-key` still works, but the value is visible in the process list. `--json` and `--json-file`
cannot be combined. Multipart endpoints take the local path with `--file`.

The CLI prints `endpoint`, `request_id`, and `outputs` as JSON. Add `--raw` to include the validated
provider response. It loads the spec folder or file, picks the requested endpoint, and makes one call.

## Endpoint files

Loading is separate from the HTTP client. `load_endpoints` reads specs and returns a name to
`EndpointSpec` mapping; pass one of them to each call. Load one file for a single endpoint, or a folder
for a catalog and pick a slug. To add a provider, follow
[docs/adding-endpoints.md](docs/adding-endpoints.md).

```python
from cloudrelay import Client, call, load_endpoint, load_endpoints

# a reusable session, like requests.Session()
spec = load_endpoint("endpoints/examples/example_sync.json")
with Client() as client:
    result = client.call(spec, {"prompt": "a red fox"}, api_key="...")

# one call, like requests.request()
result = call(spec, {"prompt": "a red fox"}, api_key="...")

# a folder: pick by slug
specs = load_endpoints("endpoints")
with Client() as client:
    result = client.call(specs["example_image_sync"], {"prompt": "a red fox"}, api_key="...")
```

`load_endpoints` reads recursively and accepts a folder or a single file. The session keeps one
connection pool across endpoints; `call()` opens and closes a pool per call. The engine has no
provider-specific code, so a spec can target any JSON API; the `provider` key is only a label. Keep the
files you need and delete the rest.

Required keys: `name`, `base_url`, `path`, `outputs`, `request_schema`. Optional: `provider`, `method`
(defaults to `POST`), `auth`, `execution` (defaults to `{"mode": "sync"}`), `response_schema`.

Unknown keys are rejected at load time, as are malformed values: non-https base URLs, negative poll
intervals, empty or overlapping terminal states, and templates without exactly `{request_id}`.

- `auth`: `header`, `prefix`. The key value is passed to each call.
- `execution.mode`: `sync` or `queue`. Queue mode uses `poll_interval_sec`, `max_wait_sec`, the
  `status_url_path`, `response_url_path`, `request_id_path`, `status_field`, `completed_values`, and
  `failed_values` fields, all with defaults except `mode`. Optional: `status_url_template` (built from
  `{request_id}` when the submit response has no status URL) and `response_source` (`url` for a separate
  result GET, `status` to use the last status payload as the result).
- `outputs`: list of `{name, type, path}`. `path` supports dots, indexes, and wildcards:
  `images[*].url`, `video.url`, `data[0].url`. An output that resolves to an empty list raises
  `ExtractionError`, so a paid job with no media never looks successful.
- `request_encoding`: `json` (default) or `multipart`, with `file_field` naming the file form field.
- `response_code_path`: dot path to a provider status code, for example `code`. Values not in
  `response_code_values` (default `[200]`) raise `APIError` with the response body.
- `request_schema` defaults are filled in before validation. The caller's dict is not mutated.

## Jobs and polling

Queue endpoints split into three calls, so the waiting loop stays in your code:

```python
job = client.submit(spec, payload, api_key=key)  # one POST, returns a Job
while True:
    status = client.status(job)  # one GET
    if status.done:
        break
    if status.failed:
        raise RuntimeError(f"job {job.request_id} ended as {status.state}")
    time.sleep(5)
result = client.result(job, status)  # final request plus validation
```

`client.call(...)` runs that same loop for you and blocks until the result is ready. Use `submit`,
`status`, and `result` when the loop, the retry policy, or the timing belongs to your code. For queue
jobs, `submit` and `status` make one HTTP call each, and `result` makes the final GET. For sync jobs,
`submit` makes the POST, `status` is invalid, and `result` returns the payload already fetched by
`submit` without another request.

The client never downloads media as part of `call()`. `outputs` holds URLs; pass one to `download()`.

## Downloading results

`download()` streams a result URL to a local file and returns the path:

```python
from cloudrelay import download

result = client.call(spec, {"prompt": "a red fox"}, api_key=key)
path = download(result["outputs"]["images"][0], "outputs/fox.png")
```

The body goes to a `.part` file that is renamed on success, so an interrupted run leaves no
half-written result. No API key is sent: result URLs are public or signed by the provider. The URL must
be https on a public host, and redirects are refused by default. Optional `max_bytes` aborts an
oversized response, and `on_progress(downloaded, total)` drives a status bar. It does not decode or
convert media and does not retry a partial transfer.

## Retries

Status and result GETs retry timeouts, connection errors, and HTTP 429, 500, 502, 503, and 504 with
exponential backoff. A submit POST retries 429 by default, because the provider did not process it. It
does not retry a timeout, connection error, or 5xx after the request was sent, because the job may
already exist and be billed. Pass `retry_submit=True` to `Client` or `call()` when the provider is
idempotent. Redirects are never followed, so credentials cannot follow a 3xx to another host. A status or
result URL supplied by the provider must be https and must not point at localhost or a private,
link-local, reserved, or unspecified address; otherwise `APIError` is raised before the request.

## Logging and progress

The package uses the standard `logging` module under the `cloudrelay` logger and configures no handlers.
Set the level in your application:

```python
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

# or only this package
logging.getLogger("cloudrelay").setLevel(logging.DEBUG)
```

INFO logs the submission, the start of waiting, and the terminal state. DEBUG adds every poll result and
every HTTP request. Retries log at WARNING with the exception. The CLI has the same switch:
`--log-level DEBUG`.

For a console status line, use `on_progress`. It fires on every poll with the state, elapsed seconds,
poll count, request id, and the endpoint's wait budget. tqdm stays optional and is not a dependency:

```python
from tqdm import tqdm

spec = load_endpoint("endpoints/examples/example_queue.json")
with Client() as client:
    with tqdm(total=spec.execution.max_wait_sec, unit="s", desc="waiting") as bar:
        def report(progress):
            bar.n = min(progress.elapsed_sec, bar.total)
            bar.set_description(f"{progress.state} (poll {progress.polls})")
            bar.refresh()

        result = client.call(spec, payload, api_key=key, on_progress=report)
```

`on_status` still exists for state changes only. The bar above measures elapsed time against
`max_wait_sec`, not job completion, since providers do not report a percentage.

## Uploading local files

Uploads are endpoint specs too. An upload spec sets `"request_encoding": "multipart"` and names the
file form field. Pass the text fields as the payload and the local path as `file`:

```python
import os

from cloudrelay import Client, load_endpoint

key = os.environ["EXAMPLE_API_KEY"]

with Client() as client:
    result = client.call(
        load_endpoint("endpoints/kie/uploads/kie_file_upload.json"),
        {"uploadPath": "images", "fileName": "fox.png"},
        api_key=key,
        file="fox.png",
    )
url = result["outputs"]["url"][0]

with Client() as client:
    result = client.call(
        load_endpoint("endpoints/kie/models/kie_bytedance_seedance_2.json"),
        {"input": {"prompt": "a red fox", "image_url": url}},
        api_key=key,
    )
```

The MIME type is guessed from the filename. Multipart specs must use `"mode": "sync"`, and the
response is validated and extracted like any other endpoint. Set `file_field` when the provider's form
field is not called `file`. Uploaded files may expire, so download or re-upload as needed.

## Use from another project

Install the checkout into the other project:

```pwsh
pip install D:\path\to\CloudRelay
```

The distribution and the import package are both called `cloudrelay`. Endpoint JSON files live in the
consuming project, not in the wheel:

```python
from cloudrelay import Client, load_endpoint

spec = load_endpoint("path/to/endpoints/examples/example_sync.json")
with Client() as client:
    result = client.call(spec, {"prompt": "a red fox"}, api_key="...")
    print(result["request_id"], result["outputs"]["images"])
```

For local development, install it editable: `pip install -e D:\path\to\CloudRelay`.

`client.call()` blocks until the remote job finishes, so a future ComfyUI node can call it directly.
`should_cancel=lambda: ...` aborts queue polling between status checks. `on_status=lambda state: ...`
fires whenever a queued job changes state, so a UI can show progress without polling the client.
Repeated states are skipped, and the terminal `success` or `fail` state is reported before the call
returns or raises. Sync endpoints have no intermediate states.

## Tests

```pwsh
pip install -e ".[dev]"
pytest
```
