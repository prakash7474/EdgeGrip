"""CLI helpers for local Mirage image analysis.

Examples:
    python -m edgegrip.vision status
    python -m edgegrip.vision analyze sample_images/screwdriver.jpg
"""

from __future__ import annotations

import argparse
import json
import sys

from PIL import Image

from .service import build_analyzer


def cmd_status(args: argparse.Namespace) -> int:
    analyzer = build_analyzer()
    print(json.dumps(analyzer.status(), indent=2))
    return 0


def cmd_warmup(args: argparse.Namespace) -> int:
    analyzer = build_analyzer()
    print(json.dumps(analyzer.warmup(), indent=2))
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    analyzer = build_analyzer()
    with Image.open(args.image) as handle:
        image = handle.convert("RGB")
    result = analyzer.analyze(image, backend=args.backend, filename=args.image)
    print(json.dumps(result.model_dump(), indent=2))
    if args.summary_only:
        print(result.scene_summary)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="edgegrip.vision")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="Show model status (does not load it)")
    status.set_defaults(func=cmd_status)

    warmup = sub.add_parser("warmup", help="Load the Mirage model now")
    warmup.set_defaults(func=cmd_warmup)

    analyze = sub.add_parser("analyze", help="Analyze one image locally")
    analyze.add_argument("image")
    analyze.add_argument(
        "--backend", choices=["mirage", "grounding_dino"], default=None
    )
    analyze.add_argument("--summary-only", action="store_true")
    analyze.set_defaults(func=cmd_analyze)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
