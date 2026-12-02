import copy
import logging
from pathlib import Path

import pytest
import requests

from CloudRelay.client import SchemaAPIClient, call
from CloudRelay.endpoints import load_endpoint
from CloudRelay.exceptions import (
    APIError,
    ConfigurationError,
    PollingCancelled,
    QueueTimeout,
    ResponseValidationError,
)
from CloudRelay.spec import EndpointSpec
from support import FakeSession, json_body, make_response, path_of, query_of

REQUEST_SCHEMA = {
    "type": "object",
    "required": ["prompt"],
    "additionalProperties": False,
    "properties": {
        "prompt": {"type": "string", "minLength": 1},
        "steps": {"type": "integer", "minimum": 1, "maximum": 100, "default": 28},
    },
}

RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["images"],
    "properties": {
        "images": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["url"],
                "properties": {"url": {"type": "string", "minLength": 1}},
            },
        }
    },
}

SYNC = {
    "name": "sync_echo",
    "provider": "test",
    "base_url": "https://api.test",
    "path": "/v1/generate",
    "method": "POST",
    "auth": {"header": "Authorization", "prefix": "Bearer "},
    "execution": {"mode": "sync"},
    "outputs": [{"name": "images", "type": "image_url", "path": "images[*].url"}],
    "request_schema": REQUEST_SCHEMA,
    "response_schema": RESPONSE_SCHEMA,
}

QUEUE = copy.deepcopy(SYNC)
QUEUE.update(
    {
        "name": "queued",
        "base_url": "https://queue.test",
        "path": "/job",
        "auth": {"header": "Authorization", "prefix": "Key "},
        "execution": {
            "mode": "queue",
            "poll_interval_sec": 0.01,
            "max_wait_sec": 1.0,
            "status_url_path": "status_url",
            "response_url_path": "response_url",
            "request_id_path": "request_id",
            "status_field": "status",
            "completed_values": ["COMPLETED"],
            "failed_values": ["FAILED", "CANCELLED", "ERROR"],
        },
    }
)


KIE = {
    "name": "kie_demo",
    "provider": "kie",
    "base_url": "https://api.kie.ai",
    "path": "/api/v1/jobs/createTask",
    "method": "POST",
    "auth": {"header": "Authorization", "prefix": "Bearer "},
    "execution": {
        "mode": "queue",
        "poll_interval_sec": 0.01,
        "max_wait_sec": 1.0,
        "request_id_path": "data.taskId",
        "status_url_template": "https://api.kie.ai/api/v1/jobs/recordInfo?taskId={request_id}",
        "response_source": "status",
        "status_field": "data.state",
        "completed_values": ["success"],
        "failed_values": ["fail"],
    },
    "outputs": [
        {"name": "videos", "type": "video_url", "path": "data.response.resultUrls[*]"}
    ],
    "request_schema": {
        "type": "object",
        "required": ["input"],
        "properties": {"input": {"type": "object"}},
    },
    "response_schema": {"type": "object", "required": ["data"]},
}


def make_spec(data, **overrides):
    data = copy.deepcopy(data)
    data.update(overrides)
    return EndpointSpec.from_dict(data, source="<test>")


def make_client(handler, api_key="k"):
    return SchemaAPIClient(
        api_key,
        http=FakeSession(handler),
        retry_delay=lambda attempt: 0,
    )


def submit_response(request_id="req-1"):
    return {
        "request_id": request_id,
        "status_url": f"https://queue.test/status/{request_id}",
        "response_url": f"https://queue.test/response/{request_id}",
    }


def test_sync_call_sends_defaults_and_returns_extracted_urls():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["payload"] = json_body(request)
        return make_response(
            200,
            json_body={
                "images": [
                    {"url": "https://cdn.test/a.png"},
                    {"url": "https://cdn.test/b.png"},
                ]
            },
        )

    with make_client(handler, api_key="s3cret") as client:
        result = client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert seen["auth"] == "Bearer s3cret"
    assert seen["payload"] == {"prompt": "a cat", "steps": 28}
    assert result["endpoint"] == "sync_echo"
    assert result["request_id"] is None
    assert result["outputs"]["images"] == [
        "https://cdn.test/a.png",
        "https://cdn.test/b.png",
    ]
    assert result["raw"]["images"][0]["url"] == "https://cdn.test/a.png"


def test_client_accepts_raw_endpoint_json():
    def handler(request):
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/one.png"}]}
        )

    with SchemaAPIClient(
        "k", http=FakeSession(handler), retry_delay=lambda attempt: 0
    ) as client:
        result = client.call(SYNC, {"prompt": "a cat"})

    assert result["outputs"]["images"] == ["https://cdn.test/one.png"]


def test_client_calls_a_spec_loaded_from_a_file():
    spec = load_endpoint(
        Path(__file__).resolve().parents[1] / "endpoints" / "examples" / "example_sync.json"
    )

    def handler(request):
        return make_response(
            200, json_body={"data": [{"url": "https://cdn.test/one.png"}]}
        )

    with SchemaAPIClient(
        "k", http=FakeSession(handler), retry_delay=lambda attempt: 0
    ) as client:
        result = client.call(spec, {"prompt": "a cat"})

    assert result["outputs"]["images"] == ["https://cdn.test/one.png"]


def test_one_shot_call_function():
    def handler(request):
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/one.png"}]}
        )

    result = call(
        make_spec(SYNC),
        {"prompt": "a cat"},
        "k",
        http=FakeSession(handler),
        retry_delay=lambda attempt: 0,
    )

    assert result["outputs"]["images"] == ["https://cdn.test/one.png"]


def test_per_call_key_overrides_client_default():
    seen = []

    def handler(request):
        seen.append(request.headers.get("Authorization"))
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/one.png"}]}
        )

    with make_client(handler, api_key="default") as client:
        client.call(make_spec(SYNC), {"prompt": "a cat"})
        client.call(make_spec(SYNC), {"prompt": "a cat"}, api_key="override")

    assert seen == ["Bearer default", "Bearer override"]


def test_missing_api_key_fails_before_any_request():
    calls = []

    def handler(request):
        calls.append(request)
        return make_response(200, json_body={})

    with make_client(handler, api_key=None) as client:
        with pytest.raises(ConfigurationError, match="api_key"):
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert calls == []


def test_submit_does_not_follow_redirects_and_status_does():
    seen = []

    def handler(request):
        seen.append((request.method, request.allow_redirects))
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": "COMPLETED"})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with make_client(handler) as client:
        client.call(make_spec(QUEUE), {"prompt": "a cat"})

    assert ("POST", False) in seen
    assert ("GET", True) in seen


def test_post_redirect_is_reported_as_an_error():
    attempts = []

    def handler(request):
        attempts.append(request)
        return make_response(302, text="")

    with make_client(handler) as client:
        with pytest.raises(APIError) as info:
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 1
    assert info.value.status == 302


def test_queue_polls_status_then_fetches_final_response():
    statuses = iter(["IN_QUEUE", "IN_PROGRESS", "COMPLETED"])
    status_calls = []

    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            status_calls.append(request.url)
            return make_response(200, json_body={"status": next(statuses)})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with make_client(handler) as client:
        result = client.call(make_spec(QUEUE), {"prompt": "a cat"})

    assert len(status_calls) == 3
    assert result["request_id"] == "req-1"
    assert result["outputs"]["images"] == ["https://cdn.test/out.png"]


def test_queue_reports_progress_on_every_poll():
    statuses = iter(["IN_QUEUE", "IN_PROGRESS", "COMPLETED"])
    seen = []

    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": next(statuses)})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with make_client(handler) as client:
        client.call(make_spec(QUEUE), {"prompt": "a cat"}, on_progress=seen.append)

    assert [item.polls for item in seen] == [1, 2, 3]
    assert [item.state for item in seen] == ["IN_QUEUE", "IN_PROGRESS", "COMPLETED"]
    assert all(item.endpoint == "queued" for item in seen)
    assert all(item.request_id == "req-1" for item in seen)
    assert all(item.max_wait_sec == 1.0 for item in seen)
    assert seen[0].elapsed_sec >= 0
    assert seen[2].elapsed_sec >= seen[0].elapsed_sec


def test_queue_logs_submission_and_completion(caplog):
    statuses = iter(["COMPLETED"])

    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": next(statuses)})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with caplog.at_level(logging.INFO, logger="CloudRelay.client"):
        with make_client(handler) as client:
            client.call(make_spec(QUEUE), {"prompt": "a cat"})

    messages = [record.getMessage() for record in caplog.records]
    assert any("submitted task req-1" in message for message in messages)
    assert any("finished as COMPLETED" in message for message in messages)


def test_queue_failed_status_raises_with_request_id():
    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": "FAILED"})
        raise AssertionError("final response must not be fetched for a failed job")

    with make_client(handler) as client:
        with pytest.raises(APIError) as info:
            client.call(make_spec(QUEUE), {"prompt": "a cat"})

    assert info.value.request_id == "req-1"
    assert "FAILED" in str(info.value)


def test_retryable_status_is_retried_until_success():
    attempts = []

    def handler(request):
        attempts.append(request)
        if len(attempts) < 3:
            return make_response(503, text="busy")
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/ok.png"}]}
        )

    with make_client(handler) as client:
        result = client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 3
    assert result["outputs"]["images"] == ["https://cdn.test/ok.png"]


def test_retryable_status_gives_up_after_max_attempts():
    attempts = []

    def handler(request):
        attempts.append(request)
        return make_response(429, text="slow down")

    with make_client(handler) as client:
        with pytest.raises(APIError) as info:
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 4
    assert info.value.status == 429


def test_transport_error_is_retried_until_success():
    attempts = []

    def handler(request):
        attempts.append(request)
        if len(attempts) < 3:
            raise requests.ConnectionError("connection refused")
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/ok.png"}]}
        )

    with make_client(handler) as client:
        result = client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 3
    assert result["outputs"]["images"] == ["https://cdn.test/ok.png"]


def test_transport_error_gives_up_after_max_attempts():
    attempts = []

    def handler(request):
        attempts.append(request)
        raise requests.ConnectionError("connection refused")

    with make_client(handler) as client:
        with pytest.raises(APIError, match="failed after 4 attempts"):
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 4


@pytest.mark.parametrize("status", [401, 422])
def test_client_errors_fail_without_retry(status):
    attempts = []

    def handler(request):
        attempts.append(request)
        return make_response(status, json_body={"error": "nope"})

    with make_client(handler) as client:
        with pytest.raises(APIError) as info:
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert len(attempts) == 1
    assert info.value.status == status
    assert "nope" in info.value.body


def test_invalid_response_is_reported():
    def handler(request):
        return make_response(200, json_body={"images": []})

    with make_client(handler) as client:
        with pytest.raises(ResponseValidationError) as info:
            client.call(make_spec(SYNC), {"prompt": "a cat"})

    assert any("images" in error for error in info.value.errors)
    assert info.value.snippet


def test_queue_reports_status_changes_to_the_callback():
    statuses = iter(["IN_QUEUE", "IN_PROGRESS", "IN_PROGRESS", "COMPLETED"])
    seen = []

    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": next(statuses)})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with make_client(handler) as client:
        client.call(make_spec(QUEUE), {"prompt": "a cat"}, on_status=seen.append)

    assert seen == ["IN_QUEUE", "IN_PROGRESS", "COMPLETED"]


def test_submit_status_result_are_separate_steps():
    calls = []

    def handler(request):
        calls.append((request.method, path_of(request)))
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        if path_of(request).startswith("/status/"):
            return make_response(200, json_body={"status": "COMPLETED"})
        return make_response(
            200, json_body={"images": [{"url": "https://cdn.test/out.png"}]}
        )

    with make_client(handler) as client:
        job = client.submit(make_spec(QUEUE), {"prompt": "a cat"})
        assert calls == [("POST", "/job")]
        assert job.request_id == "req-1"

        status = client.status(job)
        assert status.done and status.state == "COMPLETED"
        assert calls == [("POST", "/job"), ("GET", "/status/req-1")]

        result = client.result(job, status)

    assert calls == [
        ("POST", "/job"),
        ("GET", "/status/req-1"),
        ("GET", "/response/req-1"),
    ]
    assert result["outputs"]["images"] == ["https://cdn.test/out.png"]


def test_should_cancel_stops_polling_between_iterations():
    polls = []

    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        polls.append(request)
        return make_response(200, json_body={"status": "IN_PROGRESS"})

    with make_client(handler) as client:
        with pytest.raises(PollingCancelled) as info:
            client.call(
                make_spec(QUEUE),
                {"prompt": "a cat"},
                should_cancel=lambda: len(polls) >= 2,
            )

    assert len(polls) == 2
    assert info.value.request_id == "req-1"


def test_queue_timeout_reports_request_id():
    def handler(request):
        if request.method == "POST":
            return make_response(200, json_body=submit_response())
        return make_response(200, json_body={"status": "IN_PROGRESS"})

    spec = make_spec(QUEUE, execution={**QUEUE["execution"], "max_wait_sec": 0.05})
    with make_client(handler) as client:
        with pytest.raises(QueueTimeout) as info:
            client.call(spec, {"prompt": "a cat"})

    assert info.value.request_id == "req-1"


def test_kie_style_polling_builds_status_url_and_uses_status_payload():
    states = iter(["generating", "success"])
    calls = []

    def handler(request):
        calls.append((request.method, path_of(request), query_of(request, "taskId")))
        if request.method == "POST":
            return make_response(200, json_body={"code": 200, "data": {"taskId": "task-1"}})
        return make_response(
            200,
            json_body={
                "code": 200,
                "data": {
                    "taskId": "task-1",
                    "state": next(states),
                    "response": {"resultUrls": ["https://cdn.test/out.mp4"]},
                },
            },
        )

    with make_client(handler) as client:
        result = client.call(make_spec(KIE), {"input": {"prompt": "a fox"}})

    assert calls == [
        ("POST", "/api/v1/jobs/createTask", None),
        ("GET", "/api/v1/jobs/recordInfo", "task-1"),
        ("GET", "/api/v1/jobs/recordInfo", "task-1"),
    ]
    assert result["request_id"] == "task-1"
    assert result["outputs"]["videos"] == ["https://cdn.test/out.mp4"]


def test_kie_style_missing_task_id_reports_submit_body():
    def handler(request):
        return make_response(
            200, json_body={"code": 401, "msg": "invalid api key", "data": None}
        )

    with make_client(handler) as client:
        with pytest.raises(APIError) as info:
            client.call(make_spec(KIE), {"input": {"prompt": "a fox"}})

    assert "task id" in str(info.value)
    assert "invalid api key" in info.value.body
