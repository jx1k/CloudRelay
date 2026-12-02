"""Resolve output paths such as ``images[*].url`` against provider JSON."""

from __future__ import annotations

import re
from typing import Any

from .exceptions import ExtractionError

_TOKEN_RE = re.compile(r"\[\s*(\d+|\*)\s*\]|([^\[\].]+)")


def _tokens(path: str) -> list[str]:
    tokens = [match.group(1) or match.group(2).strip() for match in _TOKEN_RE.finditer(path)]
    if not tokens:
        raise ExtractionError(f"invalid output path {path!r}")
    return tokens


def _walk(node: Any, tokens: list[str], path: str, found: list[Any]) -> None:
    if not tokens:
        found.append(node)
        return
    token, rest = tokens[0], tokens[1:]
    if token == "*":
        if not isinstance(node, list):
            raise ExtractionError(f"{path!r}: '*' needs a list, got {type(node).__name__}")
        for item in node:
            _walk(item, rest, path, found)
    elif token.isdigit():
        index = int(token)
        if not isinstance(node, list) or index >= len(node):
            raise ExtractionError(f"{path!r}: index {token} is out of range")
        _walk(node[index], rest, path, found)
    else:
        if not isinstance(node, dict) or token not in node:
            raise ExtractionError(f"{path!r}: no key {token!r}")
        _walk(node[token], rest, path, found)


def extract(data: Any, path: str) -> list[Any]:
    """Return every value the path selects. A wildcard can select several."""
    found: list[Any] = []
    _walk(data, _tokens(path), path, found)
    return found


def dig(data: Any, path: str | None, default: Any = None) -> Any:
    """Return the first value the path selects, or default when it selects nothing."""
    if not path:
        return default
    try:
        values = extract(data, path)
    except ExtractionError:
        return default
    return values[0] if values else default


def extract_outputs(outputs: list[dict[str, str]], data: Any) -> dict[str, list[Any]]:
    """Map each declared output name to the values its path selects."""
    return {output["name"]: extract(data, output["path"]) for output in outputs}
