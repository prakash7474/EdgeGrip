"""Pure command validation used by the safety controller."""

from __future__ import annotations

import math
from typing import Iterable


def finite_vector(values: Iterable[float], length: int, label: str) -> list[str]:
    values = [float(value) for value in values]
    if len(values) != length:
        return [f"{label} must contain {length} values, got {len(values)}"]
    if any(not math.isfinite(value) for value in values):
        return [f"{label} contains a non-finite value"]
    return []


def joint_limit_reasons(targets: Iterable[float], specs) -> list[str]:
    reasons: list[str] = []
    for spec, value in zip(specs, targets):
        if value < spec.lower - 1e-6 or value > spec.upper + 1e-6:
            reasons.append(
                f"{spec.name}={value:.4f} outside [{spec.lower:.4f}, {spec.upper:.4f}]"
            )
    return reasons


def quaternion_reasons(orientation) -> list[str]:
    values = [float(value) for value in orientation]
    if len(values) != 4:
        return ["orientation must contain four quaternion values"]
    if any(not math.isfinite(value) for value in values):
        return ["orientation contains a non-finite value"]
    norm = math.sqrt(sum(value * value for value in values))
    if abs(norm - 1.0) > 0.05:
        return [f"orientation quaternion is not normalised (norm={norm:.3f})"]
    return []
