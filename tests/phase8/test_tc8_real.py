"""TC8.20–TC8.22 — cases that cannot be verified offline.

These are marked skipped, not passed. The offline suite uses a deterministic
fake agent, synthetic log rows and fake provider outcomes, so nothing here
proves a real VLM answer, a real bill or a real factory outcome.
"""

from __future__ import annotations

import pytest


def test_tc8_20_real_vlm_agent_needs_a_live_endpoint():
    pytest.skip(
        "needs a real VLM agent endpoint, credentials and network access; the "
        "Phase 8 suite uses DeterministicFakeAgent only"
    )


def test_tc8_21_real_token_costs_are_not_measured():
    pytest.skip(
        "needs real agent calls with a real billing account; the token and cost "
        "values in Phase 8 tests are synthetic and labelled as such"
    )


def test_tc8_22_real_outcomes_need_a_physical_run():
    pytest.skip(
        "needs a physical hand and an operator to label success/fail outcomes; "
        "the log's synthetic outcomes prove the plumbing only"
    )
