"""Run the dashboard: ``python -m ui --port 8080``."""

from __future__ import annotations

import argparse
import sys

import uvicorn

from edgegrip.application import ApplicationSettings
from ui.data import DEMO_BANNER, parse_mock_providers
from ui.server import BindError, create_app, validate_bind


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="EdgeGrip local dashboard (FastAPI + plain HTML/CSS/JS)"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default 8080)")
    parser.add_argument(
        "--demo", action="store_true",
        help="Synthetic data; shows the SIMULATED DATA banner",
    )
    parser.add_argument(
        "--allow-remote", action="store_true",
        help="Allow a non-loopback bind. Requires API_TOKEN.",
    )
    parser.add_argument(
        "--mock-provider", action="append", default=[],
        metavar="NAME=URL",
        help="Local mock control endpoint, e.g. mock-a=http://127.0.0.1:8002 "
             "(repeatable; loopback only)",
    )
    parser.add_argument(
        "--read-only", action="store_true",
        help="Serve the console read-only: every POST/PUT/DELETE is refused",
    )
    parser.add_argument(
        "--allowed-host", action="append", default=[], metavar="NAME",
        help="Extra Host header value accepted by the console. Required when "
             "binding to a wildcard address for remote access.",
    )
    args = parser.parse_args(argv)

    if not 1 <= args.port <= 65535:
        print("error: --port must be between 1 and 65535", file=sys.stderr)
        return 2

    settings = ApplicationSettings.from_env()
    token = settings.api_token
    try:
        validate_bind(args.host, allow_remote=args.allow_remote, token=token)
        mocks = parse_mock_providers(args.mock_provider)
    except (BindError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    allowed_hosts = list(args.allowed_host)
    if args.host not in {"0.0.0.0", "::", ""}:
        allowed_hosts.append(args.host)
    app = create_app(
        demo=args.demo,
        token=token,
        mock_providers=args.mock_provider,
        read_only=args.read_only,
        csrf_mode="always",
        allowed_hosts=allowed_hosts,
        settings=settings,
    )
    print(f"EdgeGrip console: http://{args.host}:{args.port}")
    if args.demo:
        print(f"DEMO MODE: {DEMO_BANNER}")
    if args.read_only:
        print("READ-ONLY: every POST/PUT/DELETE is refused.")
    if token:
        print("X-API-Token required for /api and /stream requests (value never logged).")
    if args.host in {"0.0.0.0", "::"} and not args.allowed_host:
        print(
            "WARNING: bind is a wildcard; remote Host headers are refused until "
            "--allowed-host NAME is supplied."
        )
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        print(f"WARNING: dashboard is bound to {args.host}; traffic may leave this host.")
    # uvicorn never logs headers, and access logging stays off to avoid noise.
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
