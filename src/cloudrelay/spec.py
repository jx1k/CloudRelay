"""Endpoint specification parsing, default injection, and compiled Draft 2020-12 validators."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from string import Formatter
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

import jsonschema
from jsonschema import Draft202012Validator

from .exceptions import ResponseValidationError, SchemaValidationError, SpecError

TOP_LEVEL_KEYS = {
    "name",
    "provider",
    "base_url",
    "path",
    "method",
    "auth",
    "execution",
    "outputs",
    "request_schema",
    "response_schema",
    "request_encoding",
    "file_field",
    "response_code_path",
    "response_code_values",
}
EXECUTION_KEYS = {
    "mode",
    "poll_interval_sec",
    "max_wait_sec",
    "status_url_path",
    "response_url_path",
    "status_url_template",
    "response_source",
    "request_id_path",
    "status_field",
    "completed_values",
    "failed_values",
}
AUTH_KEYS = {"header", "prefix"}
OUTPUT_KEYS = {"name", "type", "path"}
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def format_errors(errors: Iterable[jsonschema.exceptions.ValidationError]) -> list[str]:
    """One readable line per validation error, ordered by field path."""
    ordered = sorted(errors, key=lambda error: list(error.absolute_path))
    return [
        f"{'/'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in ordered
    ]


def apply_defaults(payload: Mapping[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    """Copy payload and fill schema defaults, including nested objects. The caller's dict is untouched."""
    result = copy.deepcopy(dict(payload))
    for name, prop in (schema.get("properties") or {}).items():
        if name in result:
            if prop.get("type") == "object" and isinstance(result[name], Mapping):
                result[name] = apply_defaults(result[name], prop)
        elif "default" in prop:
            result[name] = copy.deepcopy(prop["default"])
    return result


def origin_of(url: str) -> tuple[str, str | None, int]:
    """Scheme, host, and explicit or default port, used to scope credentials."""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return (parts.scheme, parts.hostname, port)


@dataclass(frozen=True)
class AuthSpec:
    """How the Authorization header is built. The key value is supplied by the caller."""

    header: str
    prefix: str


@dataclass(frozen=True)
class ExecutionSpec:
    mode: str
    poll_interval_sec: float = 1.5
    max_wait_sec: float = 300.0
    status_url_path: str = "status_url"
    response_url_path: str = "response_url"
    status_url_template: str | None = None
    response_source: str = "url"
    request_id_path: str = "request_id"
    status_field: str = "status"
    completed_values: tuple[str, ...] = ("COMPLETED",)
    failed_values: tuple[str, ...] = ("FAILED", "CANCELLED", "ERROR")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], source: str) -> "ExecutionSpec":
        if not isinstance(data, Mapping):
            raise SpecError(f"{source}: execution must be an object")
        unknown = set(data) - EXECUTION_KEYS
        if unknown:
            raise SpecError(f"{source}: unknown execution keys: {', '.join(sorted(unknown))}")

        mode = str(data.get("mode", "")).lower()
        if mode not in {"sync", "queue"}:
            raise SpecError(
                f"{source}: execution.mode must be 'sync' or 'queue', got {data.get('mode')!r}"
            )
        response_source = str(data.get("response_source", "url")).lower()
        if response_source not in {"url", "status"}:
            raise SpecError(
                f"{source}: execution.response_source must be 'url' or 'status', "
                f"got {data.get('response_source')!r}"
            )

        poll_interval = _number(data, "poll_interval_sec", 1.5, source, minimum=0.0)
        max_wait = _number(data, "max_wait_sec", 300.0, source, minimum=0.0)
        if max_wait <= 0:
            raise SpecError(f"{source}: execution.max_wait_sec must be greater than 0")

        completed = _state_values(data, "completed_values", ("COMPLETED",), source)
        failed = _state_values(data, "failed_values", ("FAILED", "CANCELLED", "ERROR"), source)
        if not completed:
            raise SpecError(f"{source}: execution.completed_values must not be empty")
        if set(completed) & set(failed):
            raise SpecError(f"{source}: completed_values and failed_values overlap")

        template = data.get("status_url_template")
        if template is not None:
            if not isinstance(template, str) or not template:
                raise SpecError(f"{source}: execution.status_url_template must be a string")
            try:
                fields = list(Formatter().parse(template))
            except ValueError as error:
                raise SpecError(
                    f"{source}: status_url_template is malformed: {error}"
                ) from error
            for _, field, format_spec, conversion in fields:
                if field is not None and (format_spec or conversion):
                    raise SpecError(
                        f"{source}: status_url_template must not use format specs or conversions"
                    )
            placeholders = {field for _, field, _, _ in fields if field is not None}
            if placeholders != {"request_id"}:
                raise SpecError(
                    f"{source}: status_url_template must use exactly {{request_id}}, "
                    f"found {sorted(placeholders)}"
                )

        return cls(
            mode=mode,
            poll_interval_sec=poll_interval,
            max_wait_sec=max_wait,
            status_url_path=_path(data, "status_url_path", "status_url", source),
            response_url_path=_path(data, "response_url_path", "response_url", source),
            status_url_template=template,
            response_source=response_source,
            request_id_path=_path(data, "request_id_path", "request_id", source),
            status_field=_path(data, "status_field", "status", source),
            completed_values=completed,
            failed_values=failed,
        )


@dataclass
class EndpointSpec:
    """One endpoint file: transport settings, schema validators, and output paths."""

    name: str
    provider: str
    base_url: str
    path: str
    method: str
    auth: AuthSpec | None
    execution: ExecutionSpec
    outputs: list[dict[str, str]]
    request_schema: dict[str, Any]
    response_schema: dict[str, Any] | None
    request_encoding: str = "json"
    file_field: str = "file"
    response_code_path: str | None = None
    response_code_values: tuple[Any, ...] = (200,)
    request_validator: Draft202012Validator | None = field(default=None, repr=False, compare=False)
    response_validator: Draft202012Validator | None = field(default=None, repr=False, compare=False)

    @property
    def url(self) -> str:
        return f"{self.base_url.rstrip('/')}/{self.path.lstrip('/')}"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], source: str = "<dict>") -> "EndpointSpec":
        if not isinstance(data, Mapping):
            raise SpecError(f"{source}: endpoint spec must be an object")
        unknown = set(data) - TOP_LEVEL_KEYS
        if unknown:
            raise SpecError(f"{source}: unknown endpoint keys: {', '.join(sorted(unknown))}")

        request_schema = data.get("request_schema")
        if not isinstance(request_schema, Mapping):
            raise SpecError(f"{source}: 'request_schema' is required and must be an object")
        response_schema = data.get("response_schema")
        if response_schema is not None and not isinstance(response_schema, Mapping):
            raise SpecError(f"{source}: 'response_schema' must be an object or null")

        name = _required_text(data, "name", source)
        path = _required_text(data, "path", source)
        base_url = _required_text(data, "base_url", source).rstrip("/")
        try:
            parts = urlsplit(base_url)
            base_origin = origin_of(base_url)
        except ValueError as error:
            raise SpecError(f"{source}: base_url is not a valid URL: {error}") from error
        if parts.scheme != "https" or not parts.hostname:
            raise SpecError(f"{source}: base_url must be an absolute https URL")

        method_value = data.get("method", "POST")
        if not isinstance(method_value, str) or not method_value:
            raise SpecError(f"{source}: 'method' must be a non-empty string")
        method = method_value.upper()
        if method not in METHODS:
            raise SpecError(f"{source}: unsupported method {method!r}")

        execution = ExecutionSpec.from_dict(data.get("execution") or {"mode": "sync"}, source)
        if execution.status_url_template:
            try:
                template_origin = origin_of(execution.status_url_template)
            except ValueError as error:
                raise SpecError(f"{source}: status_url_template is not a valid URL") from error
            if template_origin != base_origin:
                raise SpecError(
                    f"{source}: status_url_template must use the same origin as base_url"
                )

        encoding_value = data.get("request_encoding", "json")
        if not isinstance(encoding_value, str) or not encoding_value:
            raise SpecError(f"{source}: 'request_encoding' must be a non-empty string")
        request_encoding = encoding_value.lower()
        if request_encoding not in {"json", "multipart"}:
            raise SpecError(
                f"{source}: request_encoding must be 'json' or 'multipart', "
                f"got {encoding_value!r}"
            )
        file_field_value = data.get("file_field", "file")
        if not isinstance(file_field_value, str) or not file_field_value:
            raise SpecError(f"{source}: 'file_field' must be a non-empty string")
        file_field = file_field_value
        if request_encoding == "multipart" and execution.mode != "sync":
            raise SpecError(f"{source}: multipart requests require execution.mode 'sync'")

        provider_value = data.get("provider", "")
        if not isinstance(provider_value, str):
            raise SpecError(f"{source}: 'provider' must be a string")

        code_path = data.get("response_code_path")
        if code_path is not None and (not isinstance(code_path, str) or not code_path):
            raise SpecError(f"{source}: 'response_code_path' must be a non-empty string or null")
        code_values = data.get("response_code_values", (200,))
        if not isinstance(code_values, (list, tuple)) or not code_values:
            raise SpecError(f"{source}: 'response_code_values' must be a non-empty list")

        return cls(
            name=name,
            provider=provider_value,
            base_url=base_url,
            path=path,
            method=method,
            auth=_auth_spec(data.get("auth"), source),
            execution=execution,
            outputs=_output_specs(data.get("outputs"), source),
            request_schema=request_schema,
            response_schema=response_schema,
            request_encoding=request_encoding,
            file_field=file_field,
            response_code_path=code_path,
            response_code_values=tuple(code_values),
            request_validator=_compile(request_schema, source, "request_schema"),
            response_validator=(
                _compile(response_schema, source, "response_schema") if response_schema else None
            ),
        )

    def validate_request(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Return a defaulted copy of payload, or raise SchemaValidationError before any request."""
        document = apply_defaults(payload, self.request_schema)
        errors = format_errors(self.request_validator.iter_errors(document))
        if errors:
            raise SchemaValidationError(self.name, errors)
        return document

    def validate_response(self, data: Any, request_id: str | None = None) -> Any:
        """Return the provider payload if it matches response_schema, else raise."""
        if self.response_validator is None:
            return data
        errors = format_errors(self.response_validator.iter_errors(data))
        if errors:
            snippet = json.dumps(data, ensure_ascii=False, default=str)[:1000]
            raise ResponseValidationError(self.name, errors, snippet, request_id)
        return data

    def get_input_metadata(self) -> dict[str, dict[str, Any]]:
        """Schema view for a future ComfyUI node generator: type, default, enum, bounds."""
        required = set(self.request_schema.get("required") or [])
        metadata: dict[str, dict[str, Any]] = {}
        for name, prop in (self.request_schema.get("properties") or {}).items():
            entry: dict[str, Any] = {"type": prop.get("type", "object"), "required": name in required}
            for key in ("default", "enum", "minimum", "maximum", "description"):
                if key in prop:
                    entry[key] = prop[key]
            metadata[name] = entry
        return metadata


def _number(
    data: Mapping[str, Any], key: str, default: float, source: str, *, minimum: float
) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"{source}: {key} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise SpecError(f"{source}: {key} must be finite")
    if number < minimum:
        raise SpecError(f"{source}: {key} must be at least {minimum}")
    return number


def _state_values(
    data: Mapping[str, Any], key: str, default: tuple[str, ...], source: str
) -> tuple[str, ...]:
    value = data.get(key, default)
    if not isinstance(value, (list, tuple)):
        raise SpecError(f"{source}: {key} must be a list of strings")
    if not all(isinstance(item, str) and item for item in value):
        raise SpecError(f"{source}: {key} must contain non-empty strings")
    return tuple(value)


def _path(data: Mapping[str, Any], key: str, default: str, source: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise SpecError(f"{source}: {key} must be a non-empty string")
    return value


def _required_text(data: Mapping[str, Any], key: str, source: str) -> str:
    if key not in data:
        raise SpecError(f"{source}: missing required key {key!r}")
    value = data[key]
    if not isinstance(value, str) or not value:
        raise SpecError(f"{source}: {key!r} must be a non-empty string")
    return value


def _auth_spec(data: Mapping[str, Any] | None, source: str) -> AuthSpec | None:
    if data is None:
        return None
    if not isinstance(data, Mapping):
        raise SpecError(f"{source}: 'auth' must be an object")
    unknown = set(data) - AUTH_KEYS
    if unknown:
        raise SpecError(f"{source}: unknown auth keys: {', '.join(sorted(unknown))}")
    header = _required_text(data, "header", source)
    prefix = data.get("prefix", "")
    if not isinstance(prefix, str):
        raise SpecError(f"{source}: auth.prefix must be a string")
    return AuthSpec(header=header, prefix=prefix)


def _output_specs(data: list[dict[str, Any]] | None, source: str) -> list[dict[str, str]]:
    if data is not None and not isinstance(data, list):
        raise SpecError(f"{source}: 'outputs' must be a list")
    outputs: list[dict[str, str]] = []
    for index, item in enumerate(data or []):
        if not isinstance(item, Mapping):
            raise SpecError(f"{source}: outputs[{index}] must be an object")
        unknown = set(item) - OUTPUT_KEYS
        if unknown:
            raise SpecError(f"{source}: outputs[{index}] has unknown keys: {sorted(unknown)}")
        if "name" not in item or "path" not in item:
            raise SpecError(f"{source}: outputs[{index}] needs 'name' and 'path'")
        name = item["name"]
        path = item["path"]
        if not isinstance(name, str) or not name:
            raise SpecError(f"{source}: outputs[{index}].name must be a non-empty string")
        if not isinstance(path, str) or not path:
            raise SpecError(f"{source}: outputs[{index}].path must be a non-empty string")
        output_type = item.get("type", "url")
        if not isinstance(output_type, str) or not output_type:
            raise SpecError(f"{source}: outputs[{index}].type must be a non-empty string")
        outputs.append({"name": name, "type": output_type, "path": path})
    if not outputs:
        raise SpecError(f"{source}: 'outputs' must declare at least one path")
    return outputs


def _compile(schema: Mapping[str, Any], source: str, label: str) -> Draft202012Validator:
    try:
        Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as error:
        raise SpecError(f"{source}: {label} is not valid JSON Schema: {error.message}") from error
    return Draft202012Validator(schema)
