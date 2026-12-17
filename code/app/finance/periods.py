"""Finance calendar: turns period wording into dates.

Follows docs/finance_calendar.md: calendar months; a financial year from
1 April to 31 March named after the year it ends; quarters Q1 (April to June)
to Q4 (January to March). Wording the calendar does not define is never
guessed: it is reported as ambiguous.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.errors import AmbiguousQuestionError, DataNotAvailableError

_MONTH_NUMBER = {calendar.month_name[n].lower(): n for n in range(1, 13)}
_MONTH_NUMBER |= {calendar.month_abbr[n].lower(): n for n in range(1, 13)} | {"sept": 9}
_M = "(" + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True)) + r")\.?"
_Y = r"(\d{4}|'\d{2})"
_ISO = r"(\d{4}-\d{2}-\d{2})"
_TO = r"\s*(?:to|until|through|and|-)\s*"
_FY = r"(?:fy|financial year|fiscal year)\s*'?(\d{4}|\d{2})(?:\s*[-/]\s*(\d{4}|\d{2}))?"
_YTD = r"(?:ytd|year[- ]to[- ]date|to date|so far)"
_QUARTER_WORDS = {"first quarter": "q1", "second quarter": "q2", "third quarter": "q3", "fourth quarter": "q4"}

PeriodKind = Literal["month", "quarter", "financial_year", "year_to_date", "range"]
PeriodStatus = Literal["resolved", "ambiguous", "incomplete", "outside_coverage"]


class Period(BaseModel):
    model_config = ConfigDict(frozen=True)

    start: date
    end: date
    label: str
    kind: PeriodKind

    @property
    def whole_months(self) -> bool:
        return self.start.day == 1 and self.end == month_end(self.end)

    def months(self) -> list[str]:
        out, year, month = [], self.start.year, self.start.month
        while (year, month) <= (self.end.year, self.end.month):
            out.append(f"{year}-{month:02d}")
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return out


class PeriodResolution(BaseModel):
    """Outcome of reading one period expression."""

    model_config = ConfigDict(frozen=True)

    text: str
    status: PeriodStatus
    period: Period | None = None
    candidates: tuple[Period, ...] = ()
    note: str = ""

    def require(self) -> Period:
        """Return the period, or raise the error matching the schema's reason code."""
        if self.status == "resolved" and self.period:
            return self.period
        error = AmbiguousQuestionError if self.status == "ambiguous" else DataNotAvailableError
        raise error(self.note)


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def month_period(year: int, month: int) -> Period:
    start = date(year, month, 1)
    return Period(start=start, end=month_end(start), label=f"{calendar.month_name[month]} {year}", kind="month")


def financial_year(ending: int) -> Period:
    return Period(
        start=date(ending - 1, 4, 1), end=date(ending, 3, 31), label=f"FY{ending % 100:02d}", kind="financial_year"
    )


def quarter_period(quarter: int, ending: int) -> Period:
    first = 1 if quarter == 4 else 1 + 3 * quarter
    start = date(ending if quarter == 4 else ending - 1, first, 1)
    return Period(
        start=start, end=month_end(start.replace(month=first + 2)), label=f"Q{quarter} FY{ending % 100:02d}",
        kind="quarter",
    )


def financial_year_of(day: date) -> int:
    """Calendar year in which the financial year containing this day ends."""
    return day.year + 1 if day.month >= 4 else day.year


def _range(start: date, end: date) -> Period:
    if start.day == 1 and end == month_end(end):
        if (start.year, start.month) == (end.year, end.month):
            return month_period(start.year, start.month)
        label = f"{calendar.month_name[start.month]} {start.year} to {calendar.month_name[end.month]} {end.year}"
    else:
        label = start.isoformat() if start == end else f"{start.isoformat()} to {end.isoformat()}"
    return Period(start=start, end=end, label=label, kind="range")


def _year(text: str) -> int:
    return 2000 + int(text[1:]) if text.startswith("'") else int(text)


def _fy_ending(first: str, second: str | None) -> int | None:
    """FY27 and FY2027 end in 2027; so does the paired form FY2026-27."""
    start = int(first) if len(first) == 4 else 2000 + int(first)
    if second is None:
        return start
    end = int(second) if len(second) == 4 else 2000 + int(second)
    return end if end == start + 1 else None


class FinanceCalendar:
    """Reads period wording against the dates for which data exists."""

    def __init__(self, data_start: date, data_end: date) -> None:
        self.data_start = data_start
        self.data_end = data_end

    # -- public --------------------------------------------------------------

    def resolve(self, text: str) -> PeriodResolution:
        try:
            return self._resolve(text, self._normalise(text))
        except ValueError as exc:
            return self._ambiguous(text, f"'{text.strip()}' is not a valid date or period: {exc}.")

    def previous(self, period: Period) -> Period:
        """The period of the same kind immediately before."""
        before = period.start - timedelta(days=1)
        if period.kind == "month":
            return month_period(before.year, before.month)
        if period.kind == "quarter":
            return quarter_period(4 if before.month <= 3 else (before.month - 1) // 3, financial_year_of(before))
        if period.kind == "financial_year":
            return financial_year(before.year)
        raise AmbiguousQuestionError(f"State what to compare {period.label} with: it has no single previous period.")

    def same_period_last_year(self, period: Period) -> Period:
        if period.kind == "financial_year":
            return financial_year(period.end.year - 1)
        if period.kind == "quarter":
            return quarter_period(int(period.label[1]), financial_year_of(period.start) - 1)

        def back(day: date) -> date:
            return day.replace(year=day.year - 1, day=min(day.day, calendar.monthrange(day.year - 1, day.month)[1]))

        end = month_end(back(period.end)) if period.whole_months else back(period.end)
        return _range(back(period.start), end)

    def check(self, text: str, period: Period, note: str = "") -> PeriodResolution:
        """Compare a period with the dates that have data."""
        held = f"Sales data covers {self.data_start.isoformat()} to {self.data_end.isoformat()}"
        if period.start > self.data_end or period.end < self.data_start:
            return PeriodResolution(
                text=text, status="outside_coverage", period=period, note=f"{held}; there is none for {period.label}."
            )
        if period.start < self.data_start or period.end > self.data_end:
            part = _range(max(period.start, self.data_start), min(period.end, self.data_end))
            return PeriodResolution(
                text=text, status="incomplete", period=period, candidates=(part,),
                note=f"{held}, so {period.label} is incomplete. Data is held for {part.label}.",
            )
        return PeriodResolution(text=text, status="resolved", period=period, note=note)

    # -- parsing -------------------------------------------------------------

    @staticmethod
    def _normalise(text: str) -> str:
        value = " ".join(text.lower().replace("–", "-").replace("—", "-").replace("’", "'").split())
        value = value.strip(" .,?")
        value = re.sub(r"^(?:in|for|during|over|of)\s+", "", value)
        value = re.sub(r"^the\s+", "", value)
        for words, code in _QUARTER_WORDS.items():
            value = value.replace(words, code)
        return value

    @staticmethod
    def _ambiguous(text: str, note: str, candidates: tuple[Period, ...] = ()) -> PeriodResolution:
        return PeriodResolution(text=text, status="ambiguous", candidates=candidates, note=note)

    def _choose(self, text: str, options: list[Period]) -> PeriodResolution:
        """For wording without a year: use it only if exactly one matching period has data."""
        held = [p for p in options if p.start <= self.data_end and p.end >= self.data_start]
        if len(held) == 1:
            return self.check(text, held[0], f"Read as {held[0].label}, the only matching period with data.")
        if not held:
            return PeriodResolution(text=text, status="outside_coverage", note=f"No data is held for '{text.strip()}'.")
        names = " or ".join(p.label for p in held)
        return self._ambiguous(text, f"'{text.strip()}' could mean {names}. State which one.", tuple(held))

    def _resolve(self, text: str, value: str) -> PeriodResolution:
        fiscal_years = range(financial_year_of(self.data_start), financial_year_of(self.data_end) + 1)

        if m := re.fullmatch(rf"(?:from |between )?{_ISO}(?:{_TO}{_ISO})?", value):
            start = date.fromisoformat(m[1])
            end = date.fromisoformat(m[2]) if m[2] else start
            if end < start:
                return self._ambiguous(text, f"'{text.strip()}' ends before it starts.")
            return self.check(text, _range(start, end))

        if m := re.fullmatch(r"(\d{4})-(\d{2})", value):
            return self.check(text, month_period(int(m[1]), int(m[2])))

        if m := re.fullmatch(rf"{_M}[\s,-]*{_Y}", value):
            return self.check(text, month_period(_year(m[2]), _MONTH_NUMBER[m[1]]))

        if m := re.fullmatch(_M, value):
            years = range(self.data_start.year, self.data_end.year + 1)
            return self._choose(text, [month_period(y, _MONTH_NUMBER[m[1]]) for y in years])

        if m := re.fullmatch(rf"(?:from |between )?{_M}\s*{_Y}?{_TO}{_M}\s*{_Y}", value):
            first, last, end_year = _MONTH_NUMBER[m[1]], _MONTH_NUMBER[m[3]], _year(m[4])
            start_year = _year(m[2]) if m[2] else end_year - (first > last)
            start, end = date(start_year, first, 1), month_end(date(end_year, last, 1))
            if end < start:
                return self._ambiguous(text, f"'{text.strip()}' ends before it starts.")
            return self.check(text, _range(start, end))

        named = re.fullmatch(rf"q(?P<q>[1-4])\s*(?:of|in|,)?\s*{_FY}", value)
        if m := named or re.fullmatch(rf"{_FY}\s*,?\s*q(?P<q>[1-4])", value):
            first, second = (m[2], m[3]) if named else (m[1], m[2])
            ending = _fy_ending(first, second)
            if ending is None:
                return self._ambiguous(text, f"'{text.strip()}' does not name one financial year.")
            return self.check(text, quarter_period(int(m["q"]), ending))

        if m := re.fullmatch(r"q([1-4])", value):
            return self._choose(text, [quarter_period(int(m[1]), y) for y in fiscal_years])

        if m := re.fullmatch(r"q([1-4])\s*(?:of|in|,)?\s*(\d{4})", value):
            # The calendar names years only as FY, so a bare year can point at two of them.
            number, year = int(m[1]), int(m[2])
            by_name = quarter_period(number, year)
            by_date = by_name if number == 4 else quarter_period(number, year + 1)
            if by_name == by_date:
                return self.check(text, by_name)
            return self._ambiguous(
                text, f"'{text.strip()}' could mean {by_name.label} or {by_date.label}. State the financial year.",
                (by_name, by_date),
            )

        if m := re.fullmatch(_FY, value):
            ending = _fy_ending(m[1], m[2])
            if ending is None:
                return self._ambiguous(text, f"'{text.strip()}' does not name one financial year.")
            return self.check(text, financial_year(ending))

        if m := re.fullmatch(rf"{_FY}\s*\(?{_YTD}\)?", value) or re.fullmatch(
            rf"{_YTD}\s*(?:in|for|of|,)?\s*{_FY}", value
        ):
            return self._year_to_date(text, _fy_ending(m[1], m[2]))
        if re.fullmatch(rf"(?:this |current )?(?:financial year |fiscal year |fy )?{_YTD}", value):
            return self._year_to_date(text, financial_year_of(self.data_end))

        if m := re.fullmatch(r"(?:calendar year |year )?(\d{4})", value):
            year = int(m[1])
            options = (financial_year(year), _range(date(year, 1, 1), date(year, 12, 31)))
            return self._ambiguous(
                text, f"'{text.strip()}' could mean {options[0].label} or the calendar year. Finance reports by "
                "financial year; state which one.", options,
            )

        return self._ambiguous(
            text, f"'{text.strip()}' does not identify a period in the finance calendar. Name a month, a quarter or "
            "a financial year.",
        )

    def _year_to_date(self, text: str, ending: int | None) -> PeriodResolution:
        if ending is None:
            return self._ambiguous(text, f"'{text.strip()}' does not name one financial year.")
        year = financial_year(ending)
        if year.start > self.data_end or year.end < self.data_start:
            return self.check(text, year)
        if year.end <= self.data_end:
            return self._ambiguous(
                text, f"{year.label} is complete, so 'to date' is unclear. Ask for {year.label} or name the months.",
                (year,),
            )
        held = _range(year.start, self.data_end)
        period = Period(
            start=year.start, end=self.data_end, label=f"{year.label} year to date ({held.label})", kind="year_to_date"
        )
        return self.check(text, period, f"{year.label} is incomplete; this is the year to date only.")
