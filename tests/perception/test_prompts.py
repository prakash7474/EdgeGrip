from perception.prompts import normalize_prompts


def test_m1_normalize_string_with_periods():
    assert normalize_prompts("a screwdriver. a wrench.") == ["screwdriver", "wrench"]


def test_m1_normalize_list_and_dedup():
    assert normalize_prompts(["Screwdriver", "wrench", "screwdriver"]) == ["screwdriver", "wrench"]


def test_m1_normalize_none():
    assert normalize_prompts(None) == []


def test_m1_normalize_too_long_raises():
    import pytest

    with pytest.raises(ValueError):
        normalize_prompts("a" * 100)
