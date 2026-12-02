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
`python -m CloudRelay.cli`.

## API keys

The module never reads environment variables, and no key is stored in an endpoint file. `auth` only
declares how the header is built: `header` and `prefix`. The caller decides where the key comes from
and passes the value to the client or to one call:

```python
import os

from CloudRelay import SchemaAPIClient, load_endpoint

spec = load_endpoint("endpoints/examples/example_sync.json")
with SchemaAPIClient(os.environ["EXAMPLE_API_KEY"]) as client:
    result = client.call(spec, {"prompt": "a red fox"})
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

One client is a reusable session. The key given to it is the default; a call can pass its own. A
missing key raises `ConfigurationError` before any request.

## CLI

```pwsh
$env:EXAMPLE_API_KEY = "your-key"
cloudrelay fal_flux_dev --api-key $env:EXAMPLE_API_KEY --json '{"prompt": "a red fox"}'
cloudrelay example_image_sync --api-key $env:EXAMPLE_API_KEY --json '{"prompt": "a red fox"}' --raw
python -m CloudRelay.cli fal_flux_dev --api-key $env:EXAMPLE_API_KEY --json-file payload.json
```

The CLI prints `endpoint`, `request_id`, and `outputs` as JSON. Add `--raw` to include the validated
provider response. It loads the spec folder or file, picks the requested endpoint, and makes one call.

## Endpoint files

Loading is separate from the HTTP client. `load_endpoints` reads specs and returns a name to
`EndpointSpec` mapping; pass one of them to each call. Load one file for a single endpoint, or a folder
for a catalog and pick a slug. To add a provider, follow
[docs/adding-endpoints.md](docs/adding-endpoints.md).

```python
from CloudRelay import SchemaAPIClient, call, load_endpoint, load_endpoints

# a reusable session, like requests.Session()
spec = load_endpoint("endpoints/examples/example_sync.json")
with SchemaAPIClient(api_key="...") as client:
    result = client.call(spec, {"prompt": "a red fox"})

# one call, like requests.request()
result = call(spec, {"prompt": "a red fox"}, api_key="...")

# a folder: pick by slug
specs = load_endpoints("endpoints")
with SchemaAPIClient(api_key="...") as client:
    result = client.call(specs["example_image_sync"], {"prompt": "a red fox"})
```

`load_endpoints` reads recursively and accepts a folder or a single file. The session keeps one
connection pool across endpoints; `call()` opens and closes a pool per call. The engine has no
provider-specific code, so a spec can target any JSON API; the `provider` key is only a label. Keep the
files you need and delete the rest.

Required keys: `name`, `base_url`, `path`, `outputs`, `request_schema`. Optional: `provider`, `method`
(defaults to `POST`), `auth`, `execution` (defaults to `{"mode": "sync"}`), `response_schema`.

- `auth`: `header`, `prefix`. The key value is passed to the client or to one call.
- `execution.mode`: `sync` or `queue`. Queue mode needs `poll_interval_sec`, `max_wait_sec`, and the
  `status_url_path`, `response_url_path`, `request_id_path`, `status_field`, `completed_values`,
  `failed_values` fields. Optional: `status_url_template` (built from `{request_id}` when the submit
  response has no status URL) and `response_source` (`url` for a separate result GET, `status` to use
  the last status payload as the result).
- `outputs`: list of `{name, type, path}`. `path` supports dots, indexes, and wildcards:
  `images[*].url`, `video.url`, `data[0].url`.
- `request_schema` defaults are filled in before validation. The caller's dict is not mutated.

## Jobs and polling

Queue endpoints split into three calls, so the waiting loop stays in your code:

```python
job = client.submit(spec, payload)  # one POST, returns a Job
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
`status`, and `result` when the loop, the retry policy, or the timing belongs to your code. The three
methods perform one HTTP step each and read job ids, URLs, and state values from the spec.

The client never downloads media. `outputs` holds URLs; fetching the bytes is up to you.

## Logging and progress

The package uses the standard `logging` module under the `CloudRelay` logger and configures no handlers.
Set the level in your application:

```python
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

# or only this package
logging.getLogger("CloudRelay").setLevel(logging.DEBUG)
```

INFO logs the submission, the start of waiting, and the terminal state. DEBUG adds every poll result and
every HTTP request. Retries log at WARNING with the exception. The CLI has the same switch:
`--log-level DEBUG`.

For a console status line, use `on_progress`. It fires on every poll with the state, elapsed seconds,
poll count, request id, and the endpoint's wait budget. tqdm stays optional and is not a dependency:

```python
from tqdm import tqdm

spec = load_endpoint("endpoints/examples/example_queue.json")
with SchemaAPIClient(api_key=key) as client:
    with tqdm(total=spec.execution.max_wait_sec, unit="s", desc="waiting") as bar:
        def report(progress):
            bar.n = min(progress.elapsed_sec, bar.total)
            bar.set_description(f"{progress.state} (poll {progress.polls})")
            bar.refresh()

        result = client.call(spec, payload, on_progress=report)
```

`on_status` still exists for state changes only. The bar above measures elapsed time against
`max_wait_sec`, not job completion, since providers do not report a percentage.

## Uploading local files

Uploads are endpoint specs too. An upload spec sets `"request_encoding": "multipart"` and names the
file form field. Pass the text fields as the payload and the local path as `file`:

```python
import os

from CloudRelay import SchemaAPIClient, load_endpoint

key = os.environ["EXAMPLE_API_KEY"]

with SchemaAPIClient(key) as client:
    result = client.call(
        load_endpoint("endpoints/kie/uploads/kie_file_upload.json"),
        {"uploadPath": "images", "fileName": "fox.png"},
        file="fox.png",
    )
url = result["outputs"]["url"][0]

with SchemaAPIClient(key) as client:
    result = client.call(
        load_endpoint("endpoints/kie/models/kie_bytedance_seedance_2.json"),
        {"input": {"prompt": "a red fox", "image_url": url}},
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

The distribution is called `cloudrelay`, the import package is `CloudRelay`. Endpoint JSON files live in
the consuming project, not in the wheel:

```python
from CloudRelay import SchemaAPIClient, load_endpoint

spec = load_endpoint("path/to/endpoints/examples/example_sync.json")
with SchemaAPIClient(api_key="...") as client:
    result = client.call(spec, {"prompt": "a red fox"})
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
