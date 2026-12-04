"""Benchmark M1 Grounding DINO inference (model load measured separately)."""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from PIL import Image

from perception.config import load_config
from perception.detector import GroundingDinoDetector
from perception.model_loader import GroundingDinoModelLoader


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--out", default="docs/perception/M1_TEST_RESULTS.md")
    args = parser.parse_args()

    config = load_config()
    loader = GroundingDinoModelLoader(config)
    load_start = time.perf_counter()
    loader.load()
    load_ms = (time.perf_counter() - load_start) * 1000.0
    detector = GroundingDinoDetector(config, loader)

    image = Image.open(args.image).convert("RGB")

    for _ in range(args.warmup):
        detector.detect(image)

    latencies = []
    for _ in range(args.requests):
        start = time.perf_counter()
        result = detector.detect(image)
        elapsed = (time.perf_counter() - start) * 1000.0
        latencies.append(elapsed)
        assert result.status == "success"

    report = {
        "model_id": config.model_id,
        "device": loader.device,
        "image": {"width": image.width, "height": image.height},
        "model_load_ms": round(load_ms, 3),
        "warmup_requests": args.warmup,
        "measured_requests": args.requests,
        "first_inference_ms": None,
        "warmed_up_inference_ms_avg": round(statistics.fmean(latencies), 3),
        "min_ms": round(min(latencies), 3),
        "max_ms": round(max(latencies), 3),
        "all_latencies_ms": [round(x, 3) for x in latencies],
    }
    print(json.dumps(report, indent=2))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "# M1 Test Results\n\n"
        "```\n" + json.dumps(report, indent=2) + "\n```\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY