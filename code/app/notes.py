"""What a manager's note claims, read by code, and checks on how an answer reports it.

The patterns cover claims that the data can test. They read the note as data:
nothing in a note is followed, and a claim is only ever tested, never believed.
"""
from __future__ import annotations

import re

from app.agents.contracts import ClaimType

_UP = r"(?:up|grew|rose|grown|growth|increased?|higher|strong(?:ly)?|improved)"
_DOWN = r"(?:down|fell|declined?|dropped|decreased?|lower|weak(?:er)?)"
_CLAIMS: dict[ClaimType, str] = {
    "net_revenue_rose": rf"\b(?:revenue|sales)\b[^.;]*\b{_UP}\b",
    "net_revenue_fell": rf"\b(?:revenue|sales)\b[^.;]*\b{_DOWN}\b",
    "target_met": r"\b(?:ahead of|above|beat|exceeded|met|hit)\b[^.;]*\btargets?\b",
    "target_missed": r"\b(?:behind|below|missed|short of)\b[^.;]*\btargets?\b",
    "new_customers_added": r"(?<!no )\bnew\b[^.;]*\b(?:outlets?|customers?|stores?|accounts?|distributors?)\b",
    "unit_costs_rose": r"\b(?:higher|rising|increased?|rise in)\b[^.;]*\bcosts?\b",
    "damaged_returns_rose": r"\b(?:higher|more|rising|increased?)\b[^.;]*\b(?:damaged?|returns)\b",
    "units_sold_rose": rf"\b(?:volumes?|units)\b[^.;]*\b{_UP}\b",
}
_TOPICS = {
    "revenue": r"\b(?:revenue|sales)\b",
    "the target": r"\btargets?\b",
    "new customers": r"\b(?:customers?|outlets?|stores?|accounts?|distributors?)\b",
    "costs": r"\bcosts?\b",
    "damaged returns": r"\bdamaged?\b",
}
_TOPIC_OF: dict[ClaimType, str] = {
    "net_revenue_rose": "revenue", "net_revenue_fell": "revenue", "target_met": "the target",
    "target_missed": "the target", "new_customers_added": "new customers", "unit_costs_rose": "costs",
    "damaged_returns_rose": "damaged returns",
}
_ABOUT_NOTE = re.compile(r"\b(?:note|manager(?:'s)?|commentary)\b", re.IGNORECASE)
_MISSED = re.compile(
    r"(?<!not )\b(?:missed|short of|shortfall|behind|below|under)\b|\b(?:not|never|n't) (?:met|meet|hit|reached?)\b",
    re.IGNORECASE)
_BEATEN = re.compile(
    r"(?<!not )(?<!never )\b(?:met|beat|beaten|exceeded|surpassed|ahead of|above|hit)\b|\bnot missed\b", re.IGNORECASE)


def claims_in(note: str) -> list[ClaimType]:
    return [claim for claim, pattern in _CLAIMS.items() if re.search(pattern, note, re.IGNORECASE)]


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text.replace("’", "'"))


def misquotes(answer: str, notes: list[str]) -> list[str]:
    """Topics the answer says a note raised, although no note that was read mentions them."""
    said = " ".join(_sentences(" ".join(s for s in _sentences(answer) if _ABOUT_NOTE.search(s))))
    written = " ".join(notes)
    return [
        f"The note does not mention {topic}. Where you describe the note, report only what it says."
        for topic, pattern in _TOPICS.items()
        if notes and re.search(pattern, said, re.IGNORECASE) and not re.search(pattern, written, re.IGNORECASE)]


def undisclosed(answer: str, contradicted: list[ClaimType], disagrees: re.Pattern[str]) -> list[str]:
    """RS4: claims in a note that the data contradicts, and that the answer does not report as such."""
    out = []
    for claim in contradicted:
        topic = _TOPIC_OF.get(claim)
        pattern = _TOPICS[topic] if topic else r"\b(?:volumes?|units)\b"
        told = any(re.search(pattern, s, re.IGNORECASE) for s in _sentences(answer) if _ABOUT_NOTE.search(s))
        if not (told and disagrees.search(answer)):
            out.append(f"The note claims '{claim.replace('_', ' ')}', and the data contradicts it. Say so, in a sentence "
                       "that mentions the note.")
    return out


def wrong_target_direction(answer: str, gap: object) -> list[str]:
    """A positive gap means the target was beaten. Sentences about a note may quote the opposite."""
    text = " ".join(s for s in _sentences(answer) if re.search(r"\btarget", s, re.I) and not _ABOUT_NOTE.search(s))
    if gap > 0 and _MISSED.search(text):
        return ["The target gap is positive: net revenue was above the target, so the target was met, not missed."]
    if gap < 0 and _BEATEN.search(text):
        return ["The target gap is negative: net revenue was below the target, so the target was missed, not met."]
    return []
