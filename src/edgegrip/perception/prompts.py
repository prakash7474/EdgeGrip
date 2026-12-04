"""Prompt normalisation helpers for Grounding DINO."""

from __future__ import annotations

import re
from typing import Iterable, List, Sequence

LEADING_ARTICLES = ("a ", "an ", "the ")


def _clean_phrase(value: str) -> str:
    phrase = value.strip().lower()
    phrase = phrase.strip(" .,;:!?")
    for article in LEADING_ARTICLES:
        if phrase.startswith(article):
            phrase = phrase[len(article):].strip()
    phrase = re.sub(r"\s+", " ", phrase)
    return phrase


def normalize_prompts(value: object, *, max_prompts: int = 16, max_length: int = 64) -> List[str]:
    """Normalise a prompt input into a deduplicated list of phrases.

    Accepts a string, a sequence of strings, or None. Strings may use commas,
    semicolons, newlines or periods as separators.
    """

    if value is None:
        return []

    raw_items: list[str] = []
    if isinstance(value, str):
        # Grounding DINO prompts are often written as "a screwdriver. a wrench."
        for part in re.split(r"[,\n;]|\.\s+", value):
            if part.strip():
                raw_items.append(part)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            if isinstance(item, str):
                raw_items.append(item)
            else:
                raw_items.append(str(item))
    else:
        raw_items.append(str(value))

    result: List[str] = []
    seen: set[str] = set()
    for item in raw_items:
        phrase = _clean_phrase(item)
        if not phrase:
            continue
        if len(phrase) > max_length:
            raise ValueError(f"prompt is too long: {phrase!r}")
        if phrase not in seen:
            seen.add(phrase)
            result.append(phrase)
        if len(result) >= max_prompts:
            break
    return result


def format_prompt_string(prompts: Sequence[str]) -> str:
    """Format phrases into the dotted style used by Grounding DINO."""

    phrases = [p.strip().lower() for p in prompts if p and p.strip()]
    return ". ".join(phrases) + ("." if phrases else "")
