"""Deterministic decision engine: instruction -> validated target.

No LLM is involved. The parser accepts a small documented grammar, and the
selector returns exactly one target for a pick (or a clear failure state). It
never substitutes an unrelated tool and never resolves an ambiguous request by
guessing.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .config import LabConfig
from .inventory import SceneInventory
from .tools import TOOL_CATALOG, tool_for_label
from .types import InventoryObject

PICK = "pick"
FIND_ALL = "find_all"

SELECTION_SELECTED = "SELECTED"
SELECTION_NO_TARGET = "NO_TARGET"
SELECTION_AMBIGUOUS = "AMBIGUOUS_TARGET"


@dataclass(frozen=True)
class TargetRequest:
    intent: str
    label: str | None
    policy: str
    raw: str
    valid: bool = True
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "label": self.label,
            "policy": self.policy,
            "raw": self.raw,
            "valid": self.valid,
            "reason": self.reason,
        }


@dataclass
class SelectionResult:
    status: str
    request: TargetRequest
    selected: InventoryObject | None = None
    candidates: list[InventoryObject] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "reason": self.reason,
            "request": self.request.to_dict(),
            "selected": self.selected.to_dict() if self.selected else None,
            "candidates": [item.to_dict() for item in self.candidates],
            "rejected": list(self.rejected),
        }


def _strip_articles(text: str) -> str:
    cleaned = text.strip().lower()
    for article in ("a ", "an ", "the "):
        if cleaned.startswith(article):
            cleaned = cleaned[len(article):].strip()
    return cleaned


class InstructionParser:
    """Parse the supported operator instructions.

    Supported forms (case insensitive):

    * ``Pick the <tool>.``
    * ``Pick the nearest reachable <tool>.``
    * ``Find all tools.`` / ``List tools.`` / ``Detect tools.``
    """

    def __init__(self) -> None:
        known = sorted(
            {spec.label for spec in TOOL_CATALOG.values()}
            | {alias for spec in TOOL_CATALOG.values() for alias in spec.aliases},
            key=len,
            reverse=True,
        )
        self._labels = known

    def _match_label(self, text: str) -> str | None:
        normalized = " " + re.sub(r"[^a-z0-9 ]+", " ", text.lower()) + " "
        for label in self._labels:
            if f" {label} " in normalized:
                spec = tool_for_label(label)
                return spec.label if spec else label
        # Plurals that are not an exact alias.
        for word in normalized.split():
            spec = tool_for_label(word)
            if spec is not None:
                return spec.label
        return None

    def parse(self, instruction: str) -> TargetRequest:
        raw = (instruction or "").strip()
        text = raw.lower()
        if not text:
            return TargetRequest(PICK, None, "reject", raw, False, "instruction is empty")

        if re.search(r"\b(find|list|detect|show)\b.*\btools?\b", text):
            return TargetRequest(FIND_ALL, None, "all", raw)

        label = self._match_label(text)
        if label is None:
            if re.search(r"\b(pick|grasp|grab|select|get)\b", text):
                return TargetRequest(
                    PICK, None, "reject", raw, False,
                    "no supported tool name was found in the instruction",
                )
            return TargetRequest(
                PICK, None, "reject", raw, False,
                "instruction does not describe a pick or a tool inventory request",
            )

        if re.search(r"\bnearest\b|\bclosest\b", text):
            policy = "nearest_reachable"
        elif re.search(r"\bany\b|\bfirst\b", text):
            policy = "first_available"
        else:
            policy = "unique"
        return TargetRequest(PICK, label, policy, raw)


class TargetSelector:
    def __init__(self, config: LabConfig) -> None:
        self.config = config
        self.parser = InstructionParser()

    def robot_distance(self, obj: InventoryObject) -> float:
        return math.hypot(
            obj.location["x"] - self.config.arm.base_x,
            obj.location["y"] - self.config.arm.base_y,
        )

    def parse(self, instruction: str) -> TargetRequest:
        return self.parser.parse(instruction)

    def select(self, request: TargetRequest, inventory: SceneInventory) -> SelectionResult:
        if not request.valid:
            return SelectionResult(
                SELECTION_NO_TARGET, request, reason=request.reason,
            )

        if request.intent == FIND_ALL:
            candidates = [
                obj for obj in inventory.all_objects()
                if obj.confidence >= self.config.confidence_threshold
            ]
            return SelectionResult(
                SELECTION_SELECTED if candidates else SELECTION_NO_TARGET,
                request,
                selected=None,
                candidates=candidates,
                reason="" if candidates else "no objects at or above the confidence threshold",
            )

        rejected: list[dict] = []
        matches: list[InventoryObject] = []
        for obj in inventory.all_objects():
            if request.label is None or obj.label != request.label:
                continue
            if obj.confidence < self.config.confidence_threshold:
                rejected.append({
                    "track_id": obj.track_id,
                    "reason": "below_confidence_threshold",
                    "confidence": round(obj.confidence, 4),
                })
                continue
            if obj.state.value in {"lost", "released"}:
                rejected.append({"track_id": obj.track_id, "reason": f"object_is_{obj.state.value}"})
                continue
            if not obj.reachable:
                rejected.append({
                    "track_id": obj.track_id,
                    "reason": obj.rejection_reason or "unreachable",
                })
                continue
            if not obj.is_available:
                rejected.append({
                    "track_id": obj.track_id,
                    "reason": f"object_is_{obj.state.value}",
                })
                continue
            matches.append(obj)

        if not matches:
            return SelectionResult(
                SELECTION_NO_TARGET, request, rejected=rejected,
                reason=(
                    f"no reachable {request.label} with confidence "
                    f">= {self.config.confidence_threshold:.2f} is available"
                ),
            )

        if len(matches) == 1:
            return SelectionResult(
                SELECTION_SELECTED, request, selected=matches[0], candidates=matches,
            )

        if request.policy == "nearest_reachable":
            chosen = min(matches, key=lambda item: (self.robot_distance(item), item.track_id))
            return SelectionResult(
                SELECTION_SELECTED, request, selected=chosen, candidates=matches,
                reason=(
                    "selected the nearest reachable candidate at "
                    f"{self.robot_distance(chosen):.3f} m; policy=nearest_reachable"
                ),
            )
        if request.policy == "first_available":
            chosen = min(matches, key=lambda item: item.track_id)
            return SelectionResult(
                SELECTION_SELECTED, request, selected=chosen, candidates=matches,
                reason="selected the lowest track id; policy=first_available",
            )

        return SelectionResult(
            SELECTION_AMBIGUOUS, request, candidates=matches, rejected=rejected,
            reason=(
                f"{len(matches)} {request.label} candidates are available; "
                "name one explicitly or ask for the nearest reachable "
                f"{request.label}"
            ),
        )
