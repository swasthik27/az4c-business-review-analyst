"""Claims read from managers' notes, and how answers report them."""
from __future__ import annotations

import pytest

from app.checks import _DISAGREES
from app.config import REPO_DIR
from app.notes import claims_in, misquotes, undisclosed, wrong_target_direction

OUTLETS = "Revenue grew strongly this month, thanks to new outlets in the city."


@pytest.mark.parametrize("note, claims", [
    (OUTLETS, {"net_revenue_rose", "new_customers_added"}),
    ("Net revenue was down about 6% on last month. We finished behind target.", {"net_revenue_fell", "target_missed"}),
    ("We finished ahead of target. Two new Modern Trade listings went live.", {"target_met"}),
    ("Pressure came from higher raw material costs. Volumes were strong.", {"unit_costs_rose", "units_sold_rose"}),
    ("We expect costs to ease. There were no new customers. Rains affected deliveries.", set())])
def test_claims_are_read(note, claims):
    assert set(claims_in(note)) == claims


def test_every_supplied_note_with_a_result_yields_a_claim():
    for path in (REPO_DIR / "docs/commentary").glob("*.md"):
        text = path.read_text("utf-8")
        if "target" in text or "revenue" in text.lower():
            assert claims_in(text), path.name


def test_answer_may_not_invent_what_a_note_says():
    assert "does not mention the target" in misquotes("The manager's note claims the target was met.", [OUTLETS])[0]
    assert not misquotes("The note says revenue grew. The target was met.", [OUTLETS])


def test_contradicted_claim_must_be_reported():
    silent = "Revenue rose, which agrees with the note."
    told = "The note credits new outlets, but the data does not support that: no customer was new."
    assert undisclosed(silent, ["new_customers_added"], _DISAGREES)
    assert not undisclosed(told, ["new_customers_added"], _DISAGREES)


@pytest.mark.parametrize("text, gap, wrong", [
    ("The target was missed by a gap of 5.", 5, True), ("The target was beaten by 5.", 5, False),
    ("The target was not met.", 5, True), ("The target was not met.", -5, False),
    ("Revenue was above target by 5.", -5, True), ("Revenue was below target by 5.", -5, False),
    ("The manager's note says the target was missed.", 5, False), ("The target gap was 5.", -5, False)])
def test_target_direction(text, gap, wrong):
    assert bool(wrong_target_direction(text, gap)) is wrong
