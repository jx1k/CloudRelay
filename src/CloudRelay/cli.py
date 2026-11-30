"""Manual runner: python -m CloudRelay.cli <endpoint> --json '{...}'."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

from .client import SchemaAPIClient
from .endpoints import load_endpoints
from .exceptions import CloudRelayError, ConfigurationError

SHOWN_KEYS = ("endpoint", "request_id", "outputs")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="CloudRelay.cli",
        description="Call a declared cloud media endpoint and print its resolved asset URLs.",
    )
    parser.add_argument("endpoint", help="endpoint name from the specs directory")
    parser.add_argument("--json", default="{}", help="request payload as JSON, defaults to {}")
    parser.add_argument("--json-file", type=Path, help="read the request payload from this file")
    parser.add_argument(
        "--endpoints",
        type=Path,
        default=Path("endpoints"),
        help="spec directory or one spec file, defaults to ./endpoints",
    )
    parser.add_argument("--raw", action="store_true", help="include the full validated response")
    parser.add_argument(
        "--api-key",
        help="provider API key; read it from your own environment or secret store",
    )
    parser.add_argument(
        "--log-level", default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level)

    try:
        text = args.json_file.read_text(encoding="utf-8") if args.json_file else args.json
        payload = json.loads(text)
    except (OSError, json.JSONDecodeError) as error:
        print(f"error: invalid request JSON: {error}", file=sys.stderr)
        return 2

    try:
        specs = load_endpoints(args.endpoints)
        spec = specs.get(args.endpoint)
        if spec is None:
            known = ", ".join(sorted(specs)) or "none"
            raise ConfigurationError(f"unknown endpoint {args.endpoint!r} (known: {known})")
        with SchemaAPIClient(spec, args.api_key) as client:
            result = client.call(payload)
    except CloudRelayError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    shown = result if args.raw else {key: result[key] for key in SHOWN_KEYS}
    print(json.dumps(shown, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
