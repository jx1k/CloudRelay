"""Discover and load endpoint JSON files. Kept separate from the HTTP client."""

from __future__ import annotations

import json
from pathlib import Path

from .exceptions import SpecError
from .spec import EndpointSpec

SPEC_SUFFIX = ".json"


def load_endpoint(path: str | Path) -> EndpointSpec:
    """Load one endpoint JSON file."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SpecError(f"{path}: {error}") from error
    return EndpointSpec.from_dict(data, source=str(path))


def load_endpoints(path: str | Path) -> dict[str, EndpointSpec]:
    """Load one endpoint file, or every *.json file under a directory, keyed by endpoint name."""
    path = Path(path)
    if path.is_dir():
        files = sorted(path.rglob(f"*{SPEC_SUFFIX}"))
        if not files:
            raise SpecError(f"no *{SPEC_SUFFIX} endpoint specs in {path}")
    elif path.is_file():
        files = [path]
    else:
        raise SpecError(f"endpoint spec not found: {path}")

    specs: dict[str, EndpointSpec] = {}
    for file in files:
        spec = load_endpoint(file)
        if spec.name in specs:
            raise SpecError(f"{file}: duplicate endpoint name {spec.name!r}")
        specs[spec.name] = spec
    return specs
