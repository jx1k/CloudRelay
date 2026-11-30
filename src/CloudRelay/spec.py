"""Endpoint specification parsing, default injection, and compiled Draft 2020-12 validators."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import jsonschema
from jsonschema import Draft202012Validator

from .exceptions import ResponseValidationError, SchemaValidationError, SpecError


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
        return cls(
            mode=mode,
            poll_interval_sec=float(data.get("poll_interval_sec", 1.5)),
            max_wait_sec=float(data.get("max_wait_sec", 300.0)),
            status_url_path=str(data.get("status_url_path", "status_url")),
            response_url_path=str(data.get("response_url_path", "response_url")),
            status_url_template=(
                str(data["status_url_template"]) if data.get("status_url_template") else None
            ),
            response_source=response_source,
            request_id_path=str(data.get("request_id_path", "request_id")),
            status_field=str(data.get("status_field", "status")),
            completed_values=tuple(data.get("completed_values", ("COMPLETED",))),
            failed_values=tuple(data.get("failed_values", ("FAILED", "CANCELLED", "ERROR"))),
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
    request_validator: Draft202012Validator | None = field(default=None, repr=False, compare=False)
    response_validator: Draft202012Validator | None = field(default=None, repr=False, compare=False)

    @property
    def url(self) -> str:
        return f"{self.base_url.rstrip('/')}/{self.path.lstrip('/')}"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], source: str = "<dict>") -> "EndpointSpec":
        request_schema = data.get("request_schema") or {"type": "object"}
        response_schema = data.get("response_schema")
        request_encoding = str(data.get("request_encoding", "json")).lower()
        if request_encoding not in {"json", "multipart"}:
            raise SpecError(
                f"{source}: request_encoding must be 'json' or 'multipart', "
                f"got {data.get('request_encoding')!r}"
            )
        file_field = str(data.get("file_field", "file"))
        execution = ExecutionSpec.from_dict(data.get("execution") or {"mode": "sync"}, source)
        if request_encoding == "multipart":
            if not file_field:
                raise SpecError(f"{source}: multipart requests need a non-empty file_field")
            if execution.mode != "sync":
                raise SpecError(f"{source}: multipart requests require execution.mode 'sync'")
        return cls(
            name=str(_required(data, "name", source)),
            provider=str(data.get("provider", "")),
            base_url=str(_required(data, "base_url", source)).rstrip("/"),
            path=str(_required(data, "path", source)),
            method=str(data.get("method", "POST")).upper(),
            auth=_auth_spec(data.get("auth"), source),
            execution=execution,
            outputs=_output_specs(data.get("outputs"), source),
            request_schema=request_schema,
            response_schema=response_schema,
            request_encoding=request_encoding,
            file_field=file_field,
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

    def validate_response(self, data: Any) -> Any:
        """Return the provider payload if it matches response_schema, else raise."""
        if self.response_validator is None:
            return data
        errors = format_errors(self.response_validator.iter_errors(data))
        if errors:
            snippet = json.dumps(data, ensure_ascii=False, default=str)[:1000]
            raise ResponseValidationError(self.name, errors, snippet)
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


def _required(data: Mapping[str, Any], key: str, source: str) -> Any:
    if key not in data:
        raise SpecError(f"{source}: missing required key {key!r}")
    return data[key]


def _auth_spec(data: Mapping[str, Any] | None, source: str) -> AuthSpec | None:
    if data is None:
        return None
    return AuthSpec(
        header=str(_required(data, "header", source)),
        prefix=str(data.get("prefix", "")),
    )


def _output_specs(data: list[dict[str, Any]] | None, source: str) -> list[dict[str, str]]:
    outputs: list[dict[str, str]] = []
    for index, item in enumerate(data or []):
        if "name" not in item or "path" not in item:
            raise SpecError(f"{source}: outputs[{index}] needs 'name' and 'path'")
        outputs.append(
            {
                "name": str(item["name"]),
                "type": str(item.get("type", "url")),
                "path": str(item["path"]),
            }
        )
    if not outputs:
        raise SpecError(f"{source}: 'outputs' must declare at least one path")
    return outputs


def _compile(schema: Mapping[str, Any], source: str, label: str) -> Draft202012Validator:
    try:
        Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as error:
        raise SpecError(f"{source}: {label} is not valid JSON Schema: {error.message}") from error
    return Draft202012Validator(schema)
