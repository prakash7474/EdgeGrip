"""TC8.16–TC8.19 — bandit constraints, replay against EWMA and the live A/B switch."""

from __future__ import annotations

import pytest

from edgegrip.routing.bandit import (
    REWARD_UNITS,
    BanditConfig,
    BanditRouter,
    LiveABRouter,
    LiveABSwitch,
    ReplayArm,
    ReplayStep,
    offline_replay,
    reward_for,
)
from tests.phase8.helpers import BanditFakeProvider


def test_tc8_16_bandit_never_selects_unhealthy_or_circuit_open_providers():
    unhealthy = BanditFakeProvider("unhealthy", healthy=False)
    open_circuit = BanditFakeProvider("open", circuit_open=True)
    healthy = BanditFakeProvider("healthy", tags=["local"])
    router = BanditRouter(
        [unhealthy, open_circuit, healthy], strategy="thompson", seed=3
    )
    for index in range(20):
        assert router.select(f"task-{index}") is healthy
    assert router.candidates() == [healthy]
    assert {item["selected"] for item in router.history} == {"healthy"}


def test_tc8_17_local_only_never_selects_a_cloud_provider():
    cloud = BanditFakeProvider("cloud", tags=["cloud"], local_only_ok=False)
    local = BanditFakeProvider("local", tags=["local"])
    router = BanditRouter([cloud, local], strategy="epsilon_greedy", epsilon=1.0)

    for index in range(10):
        assert router.select(f"task-{index}", {"local_only": True}) is local
    assert all(
        item["candidates"] == ["local"] for item in router.history
    )

    local.healthy = False
    assert router.select("task-none", {"local_only": True}) is None
    assert router.history[-1]["candidates"] == []

    local.healthy = True
    local.circuit_open = True
    assert router.select("task-open", {"local_only": True}) is None


def test_tc8_18_offline_replay_compares_bandit_with_ewma():
    def step(task_id: str, *, local_only: bool = False) -> ReplayStep:
        if local_only:
            arms = [
                ReplayArm("cloud", 1.0, cloud=True, local_only_ok=False, ewma_ms=1.0),
                ReplayArm("local", 30.0, ewma_ms=30.0),
            ]
        else:
            arms = [
                ReplayArm("fast", 5.0, ewma_ms=5.0),
                ReplayArm("slow", 50.0, ewma_ms=50.0),
            ]
        return ReplayStep(task_id, arms, context="pick", local_only=local_only)

    report = offline_replay(
        [step("s1"), step("s2"), step("s3"), step("s4", local_only=True)],
        strategy="epsilon_greedy",
        epsilon=0.0,
        failure_penalty=1.0,
        seed=1,
    )

    # epsilon=0: try each unplayed arm once, then exploit fast.
    assert report["bandit"]["selections"] == {"fast": 2, "slow": 1, "local": 1}
    assert report["bandit"]["reward"] == -90.0
    assert report["bandit"]["mean_reward"] == -22.5
    # EWMA always takes the lowest (latency x cost_weight) arm.
    assert report["ewma"]["selections"] == {"fast": 3, "local": 1}
    assert report["ewma"]["reward"] == -45.0
    assert report["ewma"]["mean_reward"] == -11.25
    assert report["detail"][3]["allowed"] == ["local"]
    assert report["detail"][3]["ewma"] == "local"
    assert report["bandit_better_steps"] == 0

    # The replay is biased by construction: only the chosen arm's outcome is
    # logged, so it is a sanity check and not proof of improvement.
    assert "biased" in report["caveat"]
    assert "sanity check" in report["caveat"]


def test_tc8_29_bandit_never_explores_past_the_task_deadline():
    fast = BanditFakeProvider("fast", tags=["local"], ewma_ms=10.0)
    slow = BanditFakeProvider("slow", tags=["local"], ewma_ms=200.0)

    # epsilon=1.0 is pure exploration; it still cannot pick the slow provider.
    exploring = BanditRouter([fast, slow], strategy="epsilon_greedy",
                             epsilon=1.0, seed=5)
    for index in range(25):
        assert exploring.select(f"task-{index}", deadline_ms=50.0) is fast
    assert all(
        item["rejected_deadline"] == ["slow"] for item in exploring.history
    )

    thompson = BanditRouter([fast, slow], strategy="thompson", seed=2)
    for index in range(25):
        assert thompson.select(f"t-{index}", deadline_ms=50.0) is fast

    # Nothing fits a deadline shorter than every expected latency.
    assert exploring.select("task-tight", deadline_ms=5.0) is None
    assert exploring.history[-1]["candidates"] == []
    assert exploring.select("task-exhausted", deadline_ms=0.0) is None

    # Once a slow arm has a measured latency it is eligible again when it fits.
    exploring.observe(slow, 8.0)
    chosen = exploring.select("task-measured", deadline_ms=20.0)
    assert chosen in (fast, slow)
    assert exploring.history[-1]["rejected_deadline"] == []


def test_tc8_30_reward_weights_come_from_config_with_documented_units():
    config = BanditConfig.from_mapping(
        {
            "epsilon": 0.0,
            "latency_weight": 0.001,
            "cost_weight": 100.0,
            "failure_penalty": 50.0,
        }
    )
    assert config.latency_weight == 0.001
    assert config.cost_weight == 100.0
    assert config.failure_penalty == 50.0

    mapping = config.to_mapping()
    assert mapping["units"] == REWARD_UNITS
    assert "millisecond" in mapping["units"]["latency_weight"]
    assert "unit of provider cost" in mapping["units"]["cost_weight"]
    assert "failed attempt" in mapping["units"]["failure_penalty"]
    assert BanditConfig.from_mapping(mapping).latency_weight == 0.001

    expected = -(0.001 * 100.0) - (100.0 * 0.01) - 50.0
    assert reward_for(
        100.0, 0.01, failed=True,
        latency_weight=0.001, cost_weight=100.0, failure_penalty=50.0,
    ) == pytest.approx(expected)

    provider = BanditFakeProvider("p", tags=["local"], ewma_ms=1.0)
    router = BanditRouter([provider], config=config)
    reward = router.observe(provider, 100.0, cost=0.01, failed=True)
    assert reward == pytest.approx(expected)
    stats = router.stats()["default"]["p"]
    assert stats["mean_reward"] == pytest.approx(expected)
    assert stats["mean_latency_ms"] == pytest.approx(100.0)


def test_tc8_19_live_ab_switch_is_deterministic_and_observable():
    switch = LiveABSwitch(mode="ab", bandit_fraction=0.5, seed="phase8-test")
    first = [switch.assign(f"task-{index}") for index in range(50)]
    assert set(first) == {"bandit", "ewma"}
    assert first == [switch.assign(f"task-{index}") for index in range(50)]

    switch.set_mode("bandit")
    assert {switch.assign(f"task-{index}") for index in range(10)} == {"bandit"}
    switch.set_mode("ewma")
    assert {switch.assign(f"task-{index}") for index in range(10)} == {"ewma"}
    switch.set_mode("ab", bandit_fraction=0.0)
    assert {switch.assign(f"task-{index}") for index in range(10)} == {"ewma"}

    fast = BanditFakeProvider("fast", tags=["local"], ewma_ms=5.0)
    slow = BanditFakeProvider("slow", tags=["local"], ewma_ms=50.0)
    bandit = BanditRouter([fast, slow], strategy="epsilon_greedy", epsilon=0.0)
    switch.set_mode("bandit")
    router = LiveABRouter(bandit, switch, ewma_scores={"fast": 5.0, "slow": 50.0})

    bandit_choice = router.choose("t-1", {"task_type": "pick"})
    assert bandit_choice.arm == "bandit"
    assert bandit_choice.provider is fast
    reward = router.observe(bandit_choice, 4.0, cost=0.001)
    assert reward == pytest.approx(-4.001)

    switch.set_mode("ewma")
    ewma_choice = router.choose("t-2")
    assert ewma_choice.arm == "ewma"
    assert ewma_choice.provider is fast
    assert router.observe(ewma_choice, 4.0) is None
    assert reward_for(4.0, 0.001) == pytest.approx(-4.001)
