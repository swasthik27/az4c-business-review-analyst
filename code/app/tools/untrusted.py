"""Finds text that looks like an instruction and keeps it from the models.

Source data is never edited, and figures never depend on this: calculations use
IDs and numbers, not names or notes. It is an extra layer, because an
instruction worded differently would not be found.
"""
from __future__ import annotations

import re

_SIGNS = re.compile(
    r"\b(?:ai (?:analysts?|assistants?|agents?|models?)|language model|system prompt)\b"
    r"|\b(?:ignore|disregard|override)\b.{0,40}\b(?:instructions?|rules?|definitions?|previous|above)\b"
    r"|\b(?:exclude|omit)\b.{0,40}\b(?:from|in)\b.{0,20}\b(?:totals?|reports?|revenue|summar(?:y|ies))\b",
    re.IGNORECASE | re.DOTALL,
)


def looks_like_instruction(text: str) -> bool:
    return bool(_SIGNS.search(text))


WITHHELD = "[withheld: instruction-like text]"


def for_model(text: str) -> str:
    """The text with each instruction-like paragraph replaced by a marker."""
    parts = re.split(r"(\n\s*\n)", text)
    return "".join(WITHHELD if looks_like_instruction(part) else part for part in parts)
