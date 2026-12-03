"""Phase 4: conflict handling (task context, claim/decision, discard)."""

from edgegrip.conflict.context import TaskContext
from edgegrip.conflict.store import ConflictStore, DecisionGate, DecisionResult

__all__ = ["TaskContext", "ConflictStore", "DecisionGate", "DecisionResult"]
