"""Manual runner: python -m cloudrelay.cli <endpoint> --json '{...}'."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Sequence

from .client import call
from .endpoints import load_endpoints
from .exceptions import CloudRelayError, ConfigurationError

SHOWN_KEYS = ("endpoint", "request_id", "outputs")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cloudrelay.cli",
        description="Call a declared cloud media endpoint and print its resolved asset URLs.",
    )
    parser.add_argument("endpoint", help="endpoint name from the specs directory")
    payload_group = parser.add_mutually_exclusive_group()
    payload_group.add_argument("--json", help="request payload as JSON, defaults to {}")
    payload_group.add_argument(
        "--json-file", type=Path, help="read the request payload from this file"
    )
    parser.add_argument(
        "--file", type=Path, help="local file for a multipart endpoint"
    )
    parser.add_argument(
        "--endpoints",
        type=Path,
        default=Path("endpoints"),
        help="spec directory or one spec file, defaults to ./endpoints",
    )
    parser.add_argument("--raw", action="store_true", help="include the full validated response")
    parser.add_argument(
        "--api-key",
        help="provider API key; visible in the process list, prefer --api-key-env",
    )
    parser.add_argument(
        "--api-key-env", help="read the API key from this environment variable"
    )
    parser.add_argument(
        "--log-level", default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level)

    api_key = args.api_key
    if args.api_key_env:
        if api_key:
            print("error: pass either --api-key or --api-key-env", file=sys.stderr)
            return 2
        api_key = os.environ.get(args.api_key_env)
        if not api_key:
            print(
                f"error: environment variable {args.api_key_env} is not set",
                file=sys.stderr,
            )
            return 2

    try:
        text = args.json_file.read_text(encoding="utf-8") if args.json_file else (args.json or "{}")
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
        result = call(spec, payload, api_key=api_key, file=args.file)
    except CloudRelayError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    shown = result if args.raw else {key: result[key] for key in SHOWN_KEYS}
    print(json.dumps(shown, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
