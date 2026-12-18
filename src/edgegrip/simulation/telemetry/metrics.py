"""Simulation metrics."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Metrics:
    counters: dict[str, int] = field(default_factory=dict)
    samples: dict[str, list[float]] = field(default_factory=dict)
    max_samples: int = 200

    def increment(self, name: str, amount: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + int(amount)

    def record(self, name: str, value: float) -> None:
        series = self.samples.setdefault(name, [])
        series.append(float(value))
        if len(series) > self.max_samples:
            del series[: len(series) - self.max_samples]

    def summary(self) -> dict:
        metrics = {}
        for name, values in sorted(self.samples.items()):
            ordered = sorted(values)
            mid = ordered[len(ordered) // 2]
            metrics[name] = {
                "count": len(values),
                "last": round(values[-1], 4),
                "median": round(mid, 4),
                "unit": "ms",
            }
        return {
            "counters": dict(self.counters),
            "metrics": metrics,
            "scope": "simulation only",
        }

    def reset(self) -> None:
        self.counters.clear()
        self.samples.clear()
