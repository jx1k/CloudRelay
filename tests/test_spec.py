import copy
import json
import re
from pathlib import Path

import pytest

from cloudrelay.endpoints import load_endpoint, load_endpoints
from cloudrelay.exceptions import SchemaValidationError, SpecError
from cloudrelay.spec import EndpointSpec, apply_defaults

REQUEST_SCHEMA = {
    "type": "object",
    "required": ["prompt"],
    "additionalProperties": False,
    "properties": {
        "prompt": {"type": "string", "minLength": 1},
        "steps": {"type": "integer", "minimum": 1, "maximum": 100, "default": 28},
        "nested": {"type": "object", "properties": {"scale": {"type": "number", "default": 3.5}}},
    },
}

SPEC = {
    "name": "demo",
    "provider": "test",
    "base_url": "https://api.test/v1",
    "path": "/generate",
    "method": "POST",
    "auth": {"header": "Authorization", "prefix": "Key "},
    "execution": {"mode": "sync"},
    "outputs": [{"name": "images", "type": "image_url", "path": "images[*].url"}],
    "request_schema": REQUEST_SCHEMA,
    "response_schema": {"type": "object", "required": ["images"]},
}


def make_spec(**overrides):
    data = copy.deepcopy(SPEC)
    data.update(overrides)
    return EndpointSpec.from_dict(data, source="<test>")


def test_defaults_fill_top_level_and_nested_without_touching_caller():
    spec = make_spec()
    payload = {"prompt": "a cat", "nested": {}}
    document = spec.validate_request(payload)

    assert document == {"prompt": "a cat", "steps": 28, "nested": {"scale": 3.5}}
    assert payload == {"prompt": "a cat", "nested": {}}


def test_apply_defaults_keeps_caller_values():
    document = apply_defaults({"prompt": "x", "steps": 4}, REQUEST_SCHEMA)
    assert document["steps"] == 4
    assert "nested" not in document


def test_missing_required_field_is_reported_with_its_path():
    with pytest.raises(SchemaValidationError) as info:
        make_spec().validate_request({"steps": 4})

    assert info.value.endpoint == "demo"
    assert any("prompt" in error for error in info.value.errors)


def test_wrong_type_and_extra_property_are_both_reported():
    with pytest.raises(SchemaValidationError) as info:
        make_spec().validate_request({"prompt": "a cat", "steps": "28", "extra": True})

    joined = " ".join(info.value.errors)
    assert "steps" in joined
    assert "extra" in joined


def test_input_metadata_exposes_defaults_and_bounds():
    metadata = make_spec(execution={"mode": "sync"}).get_input_metadata()

    assert metadata["prompt"]["required"] is True
    assert metadata["prompt"]["type"] == "string"
    assert metadata["steps"] == {
        "type": "integer",
        "required": False,
        "default": 28,
        "minimum": 1,
        "maximum": 100,
    }


def test_unknown_execution_mode_is_a_spec_error():
    with pytest.raises(SpecError, match="execution.mode"):
        make_spec(execution={"mode": "stream"})


def test_endpoint_without_outputs_is_rejected():
    with pytest.raises(SpecError, match="outputs"):
        make_spec(outputs=[])


def test_load_endpoints_accepts_a_single_spec_file():
    spec_file = (
        Path(__file__).resolve().parents[1] / "endpoints" / "examples" / "example_sync.json"
    )

    specs = load_endpoints(spec_file)

    assert list(specs) == ["example_image_sync"]


def test_guide_examples_are_valid_specs():
    guide = Path(__file__).resolve().parents[1] / "docs" / "adding-endpoints.md"
    blocks = re.findall(r"```json\n(.*?)```", guide.read_text(encoding="utf-8"), re.S)
    examples = [json.loads(block) for block in blocks if '"base_url"' in block]

    assert len(examples) >= 3
    for data in examples:
        spec = EndpointSpec.from_dict(data, source="docs/adding-endpoints.md")
        assert spec.url.startswith("https://")


def test_load_endpoints_reads_the_shipped_specs():
    specs = load_endpoints(Path(__file__).resolve().parents[1] / "endpoints")

    assert {"example_image_sync", "fal_flux_dev"} <= set(specs)
    assert specs["example_image_sync"].execution.mode == "sync"
    assert specs["fal_flux_dev"].execution.mode == "queue"
    assert specs["fal_flux_dev"].auth.header == "Authorization"
    assert specs["fal_flux_dev"].auth.prefix == "Key "

    kie = [spec for spec in specs.values() if spec.provider == "kie"]
    assert len(kie) > 200
    assert "kie_bytedance_seedance_2" in {spec.name for spec in kie}
    assert specs["kie_gemini_omni_audio"].execution.mode == "sync"
    for spec in kie:
        if spec.execution.mode != "queue":
            continue
        assert spec.execution.response_source == "status"
        assert spec.execution.status_url_template
        assert spec.request_schema["properties"]["model"]["const"]


def test_seedance_2_requires_prompt():
    spec = load_endpoint(
        Path(__file__).resolve().parents[1]
        / "endpoints"
        / "kie"
        / "models"
        / "kie_bytedance_seedance_2.json"
    )

    with pytest.raises(SchemaValidationError) as info:
        spec.validate_request({"input": {}})

    assert any("prompt" in error for error in info.value.errors)


def test_malformed_specs_raise_spec_error():
    cases = [
        [],
        {**SPEC, "base_url": "http://api.test"},
        {**SPEC, "base_url": "https://api.test:bad"},
        {**SPEC, "base_url": "https://[::1"},
        {**SPEC, "base_url": "https://api.test:99999"},
        {**SPEC, "request_schema": None},
        {**SPEC, "unknown_key": True},
        {**SPEC, "name": None},
        {**SPEC, "path": None},
        {**SPEC, "auth": {"header": None}},
        {**SPEC, "execution": {"mode": "queue", "poll_interval_sec": -1}},
        {**SPEC, "execution": {"mode": "queue", "completed_values": "COMPLETED"}},
        {**SPEC, "execution": {"mode": "queue", "completed_values": ["DONE"], "failed_values": ["DONE"]}},
        {
            **SPEC,
            "execution": {
                "mode": "queue",
                "status_url_template": "https://api.test/v1/status/{wrong}",
            },
        },
        {
            **SPEC,
            "execution": {
                "mode": "queue",
                "status_url_template": "https://api.test/v1/status/{request_id",
            },
        },
        {
            **SPEC,
            "execution": {
                "mode": "queue",
                "status_url_template": "https://api.test/v1/status/{request_id!r}",
            },
        },
    ]

    for data in cases:
        with pytest.raises(SpecError):
            EndpointSpec.from_dict(data, source="<test>")


def test_response_code_path_is_parsed():
    spec = make_spec(response_code_path="code")

    assert spec.response_code_path == "code"
    assert spec.response_code_values == (200,)


def test_all_kie_task_specs_keep_the_provider_code_check():
    specs = load_endpoints(Path(__file__).resolve().parents[1] / "endpoints")
    task_specs = [
        spec
        for spec in specs.values()
        if spec.provider == "kie" and spec.name != "kie_file_upload"
    ]

    assert len(task_specs) == 225
    assert all(spec.response_code_path == "code" for spec in task_specs)
