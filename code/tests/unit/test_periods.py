from __future__ import annotations

from datetime import date

import pytest

from app.errors import AmbiguousQuestionError, DataNotAvailableError
from app.finance.periods import FinanceCalendar, quarter_period

CAL = FinanceCalendar(date(2025, 4, 1), date(2026, 9, 30))


@pytest.mark.parametrize("text, start, end, label", [
    ("August 2026", "2026-08-01", "2026-08-31", "August 2026"),
    ("in Sept 2026?", "2026-09-01", "2026-09-30", "September 2026"),
    ("2026-02", "2026-02-01", "2026-02-28", "February 2026"),
    ("Q1 FY27", "2026-04-01", "2026-06-30", "Q1 FY27"),
    ("Q2 FY27", "2026-07-01", "2026-09-30", "Q2 FY27"),
    ("Q4 of FY26", "2026-01-01", "2026-03-31", "Q4 FY26"),
    ("FY27 Q1", "2026-04-01", "2026-06-30", "Q1 FY27"),
    ("the first quarter of FY2027", "2026-04-01", "2026-06-30", "Q1 FY27"),
    ("FY26", "2025-04-01", "2026-03-31", "FY26"),
    ("FY2025-26", "2025-04-01", "2026-03-31", "FY26"),
    ("Q4 2026", "2026-01-01", "2026-03-31", "Q4 FY26"),
    ("April to June 2026", "2026-04-01", "2026-06-30", "April 2026 to June 2026"),
    ("November to January 2026", "2025-11-01", "2026-01-31", "November 2025 to January 2026"),
    ("2026-08-01 to 2026-08-15", "2026-08-01", "2026-08-15", "2026-08-01 to 2026-08-15"),
])
def test_resolved(text, start, end, label):
    period = CAL.resolve(text).require()
    assert (period.start.isoformat(), period.end.isoformat(), period.label) == (start, end, label)


@pytest.mark.parametrize("text, candidates", [
    ("September", ["September 2025", "September 2026"]),
    ("Q2", ["Q2 FY26", "Q2 FY27"]),
    ("Q1 2026", ["Q1 FY26", "Q1 FY27"]),
    ("Q3 2026", ["Q3 FY26", "Q3 FY27"]),
    ("2026", ["FY26", "January 2026 to December 2026"]),
    ("FY26 to date", ["FY26"]),
    ("last month", []),
    ("recently", []),
    ("H1 FY27", []),
    ("", []),
    ("2026-13", []),
    ("FY25-27", []),
    ("2026-08-15 to 2026-08-01", []),
])
def test_ambiguous(text, candidates):
    result = CAL.resolve(text)
    assert result.status == "ambiguous"
    assert [c.label for c in result.candidates] == candidates
    with pytest.raises(AmbiguousQuestionError) as caught:
        result.require()
    assert caught.value.reason_code == "AMBIGUOUS_QUESTION"


@pytest.mark.parametrize("text, label", [("October", "October 2025"), ("March", "March 2026"), ("Q3", "Q3 FY26")])
def test_missing_year_is_used_only_when_one_period_has_data(text, label):
    result = CAL.resolve(text)
    assert result.require().label == label
    assert "only matching period" in result.note


@pytest.mark.parametrize("text, status", [
    ("October 2026", "outside_coverage"),
    ("March 2025", "outside_coverage"),
    ("FY28", "outside_coverage"),
    ("Q3 FY27", "outside_coverage"),
    ("FY28 YTD", "outside_coverage"),
    ("FY27", "incomplete"),
    ("August to October 2026", "incomplete"),
])
def test_data_not_held(text, status):
    result = CAL.resolve(text)
    assert result.status == status
    with pytest.raises(DataNotAvailableError) as caught:
        result.require()
    assert caught.value.reason_code == "DATA_NOT_AVAILABLE"


@pytest.mark.parametrize("text", ["FY27 YTD", "FY27 so far", "year to date", "YTD FY27", "FY2026-27 to date"])
def test_explicit_year_to_date(text):
    period = CAL.resolve(text).require()
    assert (period.start, period.end) == (date(2026, 4, 1), date(2026, 9, 30))
    assert period.label == "FY27 year to date (April 2026 to September 2026)"


def test_previous_periods():
    for text, label in [
        ("April 2026", "March 2026"), ("January 2026", "December 2025"), ("Q1 FY27", "Q4 FY26"),
        ("Q4 FY26", "Q3 FY26"), ("Q3 FY26", "Q2 FY26"), ("FY26", "FY25"),
    ]:
        assert CAL.previous(CAL.resolve(text).period).label == label
    with pytest.raises(AmbiguousQuestionError):
        CAL.previous(CAL.resolve("FY27 YTD").period)


def test_same_period_last_year():
    for text, label in [
        ("August 2026", "August 2025"), ("Q2 FY27", "Q2 FY26"), ("Q4 FY26", "Q4 FY25"),
        ("FY27 YTD", "April 2025 to September 2025"),
    ]:
        assert CAL.same_period_last_year(CAL.resolve(text).period).label == label


def test_quarters_cover_the_year_once():
    days = [(quarter_period(q, 2027).start, quarter_period(q, 2027).end) for q in (1, 2, 3, 4)]
    assert days[0][0] == date(2026, 4, 1) and days[-1][1] == date(2027, 3, 31)
    assert all((b[0] - a[1]).days == 1 for a, b in zip(days, days[1:]))


def test_leap_year_february():
    cal = FinanceCalendar(date(2027, 4, 1), date(2028, 3, 31))
    assert cal.resolve("February 2028").period.end == date(2028, 2, 29)
