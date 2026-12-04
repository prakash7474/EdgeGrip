"""CLI helpers for M1 perception."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PIL import Image

from .camera import CameraCapture
from .config import load_config
from .detector import GroundingDinoDetector
from .image_processor import load_image
from .model_loader import GroundingDinoModelLoader
from .visualizer import annotate_image


def _build_detector(config):
    loader = GroundingDinoModelLoader(config)
    return GroundingDinoDetector(config, loader)


def cmd_detect(args: argparse.Namespace) -> int:
    config = load_config()
    detector = _build_detector(config)
    image = Image.open(args.image).convert("RGB")
    data = image  # keep reference
    prompts = None
    if args.prompts:
        prompts = [p.strip() for p in args.prompts.split(",") if p.strip()]
    result = detector.detect(image, prompts=prompts)
    print(f"task_id={result.task_id} inference_ms={result.inference_ms}")
    for det in result.detections:
        print(f"{det.label} {det.score:.3f} {det.box.model_dump()}")
    if args.annotate:
        path = annotate_image(image, result.detections, config=config, image_id=Path(args.image).stem)
        print(f"annotated={path}")
    return 0


def cmd_camera(args: argparse.Namespace) -> int:
    config = load_config()
    camera = CameraCapture(config)
    try:
        image = camera.capture()
    except Exception as exc:
        print(f"camera capture failed: {exc}", file=sys.stderr)
        return 1
    finally:
        camera.release()
    detector = _build_detector(config)
    result = detector.detect(image)
    path = annotate_image(image, result.detections, config=config, image_id="camera")
    print(f"captured and annotated: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="edgegrip.perception")
    sub = parser.add_subparsers(dest="command", required=True)

    detect = sub.add_parser("detect", help="Detect tools in an image")
    detect.add_argument("image", help="Path to an image file")
    detect.add_argument("--prompts", help="Comma-separated prompts")
    detect.add_argument("--annotate", action="store_true", help="Save an annotated image")
    detect.set_defaults(func=cmd_detect)

    camera = sub.add_parser("camera", help="Capture from camera and detect")
    camera.set_defaults(func=cmd_camera)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
PY