"""Turns a draft with placeholders into text, and finds numbers a model typed itself.

Drafts refer to figures as {{F1}}. Only code writes the number, so the text
cannot disagree with the calculation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.contracts import Figure
from app.tools.toolbox import Evidence, Toolbox

_PLACEHOLDER = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_FALLING = re.compile(
    r"\b(?:fell|fall|falling|dropped|drop|declined|decline|decreased|decrease|shrank|down|reduced|lowered|cut)"
    r"(?:\s+\w+){0,3}\s+(?:by|of)(?:\s+(?:about|only|just))?\s*$", re.IGNORECASE)
_RISING = re.compile(
    r"\b(?:rose|rise|rising|grew|growth|increased|increase|improved|gained|up|climbed)"
    r"(?:\s+\w+){0,3}\s+(?:by|of)(?:\s+(?:about|only|just))?\s*$", re.IGNORECASE)
_SHORTFALL = re.compile(
    r"\b(?:behind|below|short of|missed|under)\b[^.;{}]{0,40}\bby\s*$|\bshortfall of\s*$", re.IGNORECASE)
_CHANGE = re.compile(r"_change(?:_pct)?$|_contribution$|_effect_|^target_gap")
_NUMBER_WORDS = re.compile(
    r"\b(?:doubled|tripled|halved|two-thirds|three-quarters|one-third|a third|a quarter of)\b"
    r"|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|hundred)\b"
    r"[\s-]+(?:\w+[\s-]+)?(?:percent|per cent|percentage|points?|lakhs?|crores?|million|thousand|rupees|times)\b",
    re.IGNORECASE)


@dataclass
class Rendered:
    text: str
    used: list[str] = field(default_factory=list)
    """Figure aliases in the order they appear."""
    problems: list[str] = field(default_factory=list)


def indian_grouping(value: Decimal) -> str:
    whole, _, cents = f"{abs(value):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{','.join([*groups, tail])}.{cents}"


def format_figure(figure: Figure, absolute: bool = False) -> str:
    if figure.value is None:
        return "undefined"
    value = abs(figure.value) if absolute else figure.value
    sign = "-" if value < 0 else ""
    if figure.unit == "INR":
        return f"{sign}₹{indian_grouping(value)}"
    if figure.unit == "count":
        return f"{sign}{abs(value):,.0f}"
    return f"{sign}{abs(value):.2f}" + ("%" if figure.unit == "percent" else " percentage points")


def render(draft: str, evidence: Evidence, toolbox: Toolbox, allowed_text: list[str]) -> Rendered:
    """Fill in placeholders. `allowed_text` holds trusted text whose numbers may be repeated."""
    out = Rendered(text="")
    draft = draft.replace("**", "")
    plain = _PLACEHOLDER.sub(" ", draft)
    out.problems += _typed_numbers(plain, allowed_text)
    if re.search(r"[{}]|\bF\d{1,3}\b", plain):
        out.problems.append("Write every figure ID inside double braces, such as {{F1}}.")

    position, parts = 0, []
    for match in _PLACEHOLDER.finditer(draft):
        parts.append(draft[position:match.start()])
        position = match.end()
        reference, _, option = (p.strip() for p in match.group(1).partition("|"))
        if reference.startswith("name:"):
            name = toolbox.display_name(reference[5:].strip())
            if name is None:
                out.problems.append(f"There is no record with the ID '{reference[5:].strip()}'.")
            parts.append(name or "?")
            continue
        figure = evidence.figures.get(reference)
        if figure is None:
            out.problems.append(f"There is no figure '{reference}'.")
            parts.append("?")
            continue
        before = "".join(parts)
        falling, rising = bool(_FALLING.search(before)), bool(_RISING.search(before))
        short = bool(_SHORTFALL.search(before))
        if figure.value is not None and _CHANGE.search(figure.metric):
            if (rising and figure.value < 0) or (falling and figure.value > 0):
                out.problems.append(f"The wording around {{{{{reference}}}}} gives the wrong direction: it is "
                                    f"{'negative' if figure.value < 0 else 'positive'}.")
        text = format_figure(figure, absolute=option == "abs" or ((falling or short) and (figure.value or 0) < 0))
        if parts and text.startswith("₹"):
            parts[-1] = re.sub(r"(?:₹|\bRs\.?|\bINR)\s*$", "", parts[-1])
        unit = re.match(r"\s*(?:%|percentage points?|percent(?:age)?\b|pp\b|rupees\b|INR\b)", draft[position:])
        if unit and figure.unit != "count":
            position += unit.end()
        parts.append(text)
        if reference not in out.used:
            out.used.append(reference)
    parts.append(draft[position:])
    out.text = " ".join("".join(parts).split())
    return out


def _typed_numbers(text: str, allowed_text: list[str]) -> list[str]:
    allowed = set(re.findall(r"\d+(?:[.,]\d+)*", " ".join(allowed_text)))
    typed = [n for n in re.findall(r"\d+(?:[.,]\d+)*", text) if n not in allowed]
    typed += [m.group(0) for m in _NUMBER_WORDS.finditer(text)]
    if not typed:
        return []
    return [f"Numbers may not be typed ({', '.join(typed[:5])}). Use a figure ID in double braces. "
            "If the number comes from a manager's note, describe the claim in words without the number."]
