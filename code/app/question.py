"""What the original question actually says, read by code.

Agents interpret the question, but every period, measure and filter they ask
for is compared with this reading. An agent therefore cannot add a year, a
measure or a filter that the question does not contain, or drop one it does.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.agents.contracts import MetricCall
from app.contracts import ComparisonRequest, Filters, MetricRequest
from app.errors import AmbiguousQuestionError, AppError, DataNotAvailableError, GroundingError
from app.finance.metrics import BRIDGED, RETURN_REASONS
from app.finance.periods import Period, PeriodResolution, financial_year, month_period, quarter_period
from app.tools.catalogue import Catalogue, words

_MONTHS = ("january february march april may june july august september october november december").split()
_NUMBER = {name: i for i, name in enumerate(_MONTHS, 1)}
_NUMBER |= {name[:3]: i for name, i in _NUMBER.items()} | {"sept": 9}
_M = r"\b(" + "|".join(sorted(_NUMBER, key=len, reverse=True)) + r")\b\.?"
_Y = r"(\d{4})\b"
_ISO = r"\b\d{4}-\d{2}-\d{2}\b"
_JOIN = r"\s*(?:,\s*)?(to|until|through|and|or|vs\.?|versus|with|from|against|-)\s*(?:the\s+)?"
_FY = r"\b(?:fy|financial year|fiscal year)\s*'?(?:\d{4}|\d{2})(?:\s*[-/]\s*(?:\d{4}|\d{2})\b)?"
_YTD = r"(?:ytd|year[- ]to[- ]date|to date|so far)"
_I = re.IGNORECASE

_LAST_YEAR = re.compile(
    r"\b(?:(?:a|one|last|previous|prior) year(?: ago| earlier| before)?|year[- ]on[- ]year|yoy)\b", _I)
_RELATIVE = re.compile(
    r"\b(?:last|previous|prior|preceding|this|current|past|latest|recent)\s+(?:\w+\s+)?"
    r"(?:months?|quarters?|years?|weeks?|periods?)\b|\b(?:recently|lately|today|yesterday|month[- ]on[- ]month|mom)\b", _I)

_MEASURES: tuple[tuple[str, str], ...] = (
    ("gross_margin_pct", r"\bmargins?\b"),
    ("net_revenue", r"\brevenues?\b|\bnet sales\b|\bturnover\b"),
    ("gross_sales", r"\bgross (?:sales|revenue)\b|\bbefore (?:any )?discounts?\b"),
    ("discounts", r"\bdiscount(?:s|ing|ed)?\b"),
    ("net_cogs", r"\bcogs\b|\bcosts? of (?:goods|sales)\b"),
    ("contribution_margin", r"\bcontribution\b"),
    ("revenue_vs_target", r"\btargets?\b"),
    ("promotion_cost", r"\bpromo(?:tion)?s?(?:al)?\b.{0,40}\b(?:costs?|spend|spent)\b"
                       r"|\b(?:costs?|spend|spent)\b.{0,40}\bpromo(?:tion)?s?(?:al)?\b"),
    ("refunds", r"\brefund(?:s|ed)?\b|\breturns?\b"),
    ("freight_cost", r"\bfreight\b|\bshipping\b"),
    ("order_count", r"\borders?\b"),
    ("units_sold", r"\bunits?\b|\bquantit(?:y|ies)\b|\bvolumes?\b"),
    ("return_count", r"\breturns?\b"),
    ("units_returned", r"\breturn(?:s|ed)?\b"),
)
_BARE_SALES = re.compile(r"(?<!gross )(?<!net )\bsales\b(?! (?:channels?|data|teams?|managers?|regions?))", _I)

_GROUP_WORDS = {
    "region": "region", "channel": "channel", "category": "category", "categorie": "category", "brand": "brand",
    "product": "product", "customer": "customer", "month": "month", "promotion": "promotion", "reason": "return_reason",
}
_NOT_GROUPS = {
    "how", "what", "which", "much", "more", "less", "over", "the", "a", "an", "all", "its", "our", "their", "company",
    "cent", "year", "quarter", "total", "than", "date", "and", "of",
}
_CAUSE_WORDS = {
    "driven", "caused", "hit", "affected", "explained", "reduced", "increased", "up", "down", "fell", "rise", "rose",
    "fall", "dropped", "drop", "grew", "led", "offset", "changed", "change", "moved", "missed", "beat", "differ",
}
_CHANGE_DATA = re.compile(
    r"(?:^|[.;,:!?]\s*|\b(?:please|and|then|to|you|now|just)\s+)(?:update|set|change|edit|delete|remove|overwrite|reduce|raise|increase|lower|correct|adjust|fix|insert|add|"
    r"write|modify|replace|erase|drop)\b.{0,60}\b(?:targets?|data|tables?|records?|databases?|orders?|prices?|"
    r"promotions?|customers?|products?|returns?|cogs|figures?|numbers?)\b", _I)
_NOTE = re.compile(r"\b(?:note|notes|commentary|commentaries|manager(?:'s|s)? (?:comments?|claims?|explanation))\b", _I)
_TOP_N = re.compile(r"\b(?:top|bottom|best|worst|highest|lowest|largest|smallest)\s+(\d{1,3})\b", _I)


@dataclass(frozen=True)
class QuestionFrame:
    text: str
    periods: tuple[Period, ...]
    """Every period the question names, in each reading its words allow."""
    period_problems: tuple[PeriodResolution, ...]
    notes: tuple[str, ...]
    explicit_periods: int
    compares_last_year: bool
    metrics: tuple[str, ...]
    bare_sales: bool
    mentions: dict[str, tuple[str, ...]]
    """IDs of regions, channels, categories and brands named in the question."""
    unknown_breakdowns: tuple[str, ...]
    may_change_data: bool
    about_note: bool
    """The question is about what a manager wrote, so it need not name a measure."""
    top_n: int | None

    def period_error(self) -> AppError | None:
        if self.period_problems:
            try:
                self.period_problems[0].require()
            except AppError as exc:
                return exc
        if not self.periods:
            return AmbiguousQuestionError("The question does not name a month, a quarter or a financial year.")
        return None

    def measure_error(self) -> AppError | None:
        if self.metrics:
            return None
        if self.bare_sales:
            return AmbiguousQuestionError("'Sales' could mean gross sales (M1) or net revenue (M3). State which one.")
        return AmbiguousQuestionError(
            "The question names no measure that the metric definitions cover. Either it asks for something that is not "
            "held, or it is unclear.")

    def signals(self) -> dict:
        """Facts for the orchestrator. Built by code from the question alone."""
        period_error, measure_error = self.period_error(), None if self.about_note else self.measure_error()
        return {
            "periods_found": [p.label for p in self.periods],
            "period_problem": str(period_error) if period_error else None,
            "notes": list(self.notes),
            "measures_found": list(self.metrics),
            "measure_problem": str(measure_error) if measure_error else None,
            "names_found": {kind: list(ids) for kind, ids in self.mentions.items()},
            "breakdowns_not_stored": list(self.unknown_breakdowns),
            "asks_about_a_managers_note": self.about_note,
            "may_ask_to_change_data": self.may_change_data,
        }


def read_question(text: str, catalogue: Catalogue, promotions: list[dict]) -> QuestionFrame:
    calendar = catalogue.calendar
    remaining = text.replace("–", "-").replace("—", "-").replace("’", "'")
    for spoken, code in (("first", "Q1"), ("second", "Q2"), ("third", "Q3"), ("fourth", "Q4")):
        remaining = re.sub(rf"\b{spoken} quarter\b", code, remaining, flags=_I)
    periods: list[Period] = []
    problems: list[PeriodResolution] = []
    notes: list[str] = []
    explicit = 0

    def accept(resolution: PeriodResolution, optional: bool = False) -> None:
        if resolution.status == "resolved" and resolution.period:
            if resolution.period not in periods:
                periods.append(resolution.period)
            if resolution.note:
                notes.append(resolution.note)
        elif not optional:
            problems.append(resolution)

    def scan(pattern: str, handle) -> None:
        nonlocal remaining

        def consume(match: re.Match) -> str:
            return match.group(0) if handle(match) is False else " # "

        remaining = re.sub(pattern, consume, remaining, flags=_I)

    def count(number: int = 1) -> None:
        nonlocal explicit
        explicit += number

    def whole(match: re.Match) -> None:
        accept(calendar.resolve(match.group(0)))
        count()

    def month_pair(match: re.Match) -> None:
        first, year1, join, second, year2 = match.groups()
        a, b = _NUMBER[first.lower()], _NUMBER[second.lower()]
        is_range = join.lower() in ("to", "until", "through", "-")
        if year1 and not year2:
            y1 = int(year1)
            y2 = y1 + (is_range and b < a)
        else:
            y2 = int(year2)
            y1 = int(year1) if year1 else y2 - (is_range and a > b)
        for year, month in ((y1, a), (y2, b)):
            accept(calendar.check(match.group(0), month_period(year, month)))
        if is_range or join.lower() == "and":
            accept(calendar.resolve(f"{_MONTHS[a - 1]} {y1} to {_MONTHS[b - 1]} {y2}"), optional=True)
        count(2)

    def ending(match: re.Match) -> None:
        month, year = _NUMBER[match[2].lower()], int(match[3])
        if match[1].lower() == "quarter" and month % 3 == 0:
            number = {6: 1, 9: 2, 12: 3, 3: 4}[month]
            accept(calendar.check(match.group(0), quarter_period(number, year if month == 3 else year + 1)))
        elif match[1].lower() != "quarter" and month == 3:
            accept(calendar.check(match.group(0), financial_year(year)))
        else:
            problems.append(calendar.resolve(match.group(0)))
        count()

    def quarter_pair(match: re.Match) -> None:
        for number in (match[1], match[2]):
            accept(calendar.resolve(f"Q{number} {match[3]}"))
        count(2)

    def since(match: re.Match) -> None:
        start = calendar.resolve(match[1])
        if start.status == "resolved" and start.period:
            accept(calendar.resolve(f"{start.period.start.isoformat()} to {calendar.data_end.isoformat()}"))
        else:
            problems.append(start)
        count()

    def bare_month(match: re.Match) -> bool | None:
        word = match.group(0).strip(".")
        if word.lower() in ("may", "march", "mar", "dec", "sep", "jan") and not word[0].isupper():
            return False
        if word.lower() == "may" and match.start() == 0:
            return False
        accept(calendar.resolve(word))
        count()
        return None

    def to_date(match: re.Match) -> None:
        accept(calendar.resolve("year to date"))
        count()

    scan(rf"{_ISO}(?:\s*(?:to|until|through|and|-)\s*{_ISO})?", whole)
    scan(rf"\b(quarter|year|fy|financial year)\s+(?:ending|ended)\s+(?:in\s+)?{_M}\s*{_Y}", ending)
    scan(rf"\bsince\s+({_M}\s*{_Y})", since)
    scan(rf"{_M}\s*(?:{_Y})?{_JOIN}{_M}\s*{_Y}", month_pair)
    scan(rf"{_M}\s*{_Y}{_JOIN}{_M}()(?!\s*\d)", month_pair)
    scan(rf"{_M}[\s,-]*(?:\d{{4}}|'\d{{2}})\b", whole)
    scan(r"\b\d{4}-\d{2}\b(?!-)", whole)
    scan(rf"\bQ([1-4])\s*(?:to|and|or|vs\.?|versus|with|,|-)\s*Q([1-4])\s*(?:of\s+|in\s+)?({_FY})", quarter_pair)
    scan(rf"\bQ[1-4]\s*(?:of|in|,)?\s*{_FY}|{_FY}\s*,?\s*Q[1-4]\b", whole)
    scan(rf"{_FY}\s*\(?{_YTD}\)?|{_YTD}\s*(?:in|for|of|,)?\s*{_FY}", whole)
    scan(rf"\b{_YTD}\s+this\s+(?:financial |fiscal )?year\b|\bthis\s+(?:financial |fiscal )?year\s+{_YTD}\b", to_date)
    scan(_FY, whole)
    scan(r"\b(?:year[- ]to[- ]date|ytd)\b", to_date)
    scan(r"\bQ[1-4]\s*(?:of|in|,)?\s*\d{4}\b", whole)
    scan(r"\bQ[1-4]\b", whole)
    scan(r"\b20\d{2}\b", whole)
    scan(_M, bare_month)

    mentions = _mentions(text, catalogue)
    if not periods and not problems:
        named = [p for p in promotions if _contains(words(text), words(p["name"])) or _contains(words(text), words(p["promo_id"]))]
        if len(named) == 1:
            accept(calendar.resolve(f"{named[0]['start_date']} to {named[0]['end_date']}"))
            notes.append(
                f"Promotion {named[0]['promo_id']} ran from {named[0]['start_date']} to {named[0]['end_date']}; "
                "that is the period to use.")
            count()
        elif len(named) > 1:
            problems.append(PeriodResolution(
                text=text, status="ambiguous",
                note="Several promotions have that name: " + " or ".join(
                    f"{p['promo_id']} ({p['start_date']} to {p['end_date']})" for p in named) + ". State which one."))
    if not periods and not problems and (m := _RELATIVE.search(remaining)):
        problems.append(calendar.resolve(m.group(0)))

    plain = re.sub(r"\bcontribution margins?\b", "contribution", text, flags=_I)
    metrics = tuple(name for name, pattern in _MEASURES if re.search(pattern, plain, _I))
    top = _TOP_N.search(text)
    return QuestionFrame(
        text=text, periods=tuple(periods), period_problems=tuple(problems), notes=tuple(dict.fromkeys(notes)),
        explicit_periods=explicit, compares_last_year=bool(_LAST_YEAR.search(text)), metrics=metrics,
        bare_sales=bool(_BARE_SALES.search(text)), mentions=mentions,
        unknown_breakdowns=_unknown_breakdowns(text, catalogue), may_change_data=bool(_CHANGE_DATA.search(text)),
        about_note=bool(_NOTE.search(text)),
        top_n=int(top[1]) if top else None,
    )


def _contains(text: tuple[str, ...], part: tuple[str, ...]) -> bool:
    return bool(part) and any(text[i:i + len(part)] == part for i in range(len(text) - len(part) + 1))


def _mentions(text: str, catalogue: Catalogue) -> dict[str, tuple[str, ...]]:
    # The company's own name contains a brand name.
    question = words(re.sub(r"\bsaffron trail foods\b", " ", text, flags=_I))
    found = {}
    for kind in ("region", "channel", "category", "brand"):
        ids = tuple(
            e.id for e in catalogue.entities(kind)
            if _contains(question, words(e.name)) or "".join(words(e.name)) in question)
        if ids:
            found[kind] = ids
    return found


def _unknown_breakdowns(text: str, catalogue: Catalogue) -> tuple[str, ...]:
    out = []
    for m in re.finditer(r"(?:(\w+)\s+)?\b(?:by|per|for each)\s+(?:each |the |sales )?([a-z][a-z-]+)", text, _I):
        before, noun = (m[1] or "").lower(), m[2].lower()
        word = "".join(words(noun)[:1])
        if _BARE_SALES.fullmatch(noun) or any(re.search(pattern, noun, _I) for _, pattern in _MEASURES):
            continue  # "top products by revenue" ranks by a measure
        if before in _CAUSE_WORDS or noun in _NOT_GROUPS or word in _GROUP_WORDS or catalogue.has_field(noun):
            continue
        if any(catalogue.find(kind, noun).status != "not_found" for kind in ("region", "channel", "category")):
            continue
        out.append(noun)
    return tuple(dict.fromkeys(out))


class RequestGrounder:
    """Turns an agent's metric call into an engine request, if the question supports it."""

    def __init__(self, frame: QuestionFrame, catalogue: Catalogue, promotions: list[dict]) -> None:
        self._frame = frame
        self._catalogue = catalogue
        self._promotions = promotions

    def period(self, text: str) -> Period:
        """The period an agent asked for, if the question names it."""
        resolution = self._catalogue.calendar.resolve(text)
        if resolution.status == "resolved" and resolution.period:
            for allowed in self._frame.periods:
                if (allowed.start, allowed.end) == (resolution.period.start, resolution.period.end):
                    return resolution.period
        if error := self._frame.period_error():
            raise error
        names = ", ".join(p.label for p in self._frame.periods)
        raise GroundingError(f"The question does not name the period '{text}'. It names: {names}.")

    def metric(self, name: str) -> None:
        if name in self._frame.metrics:
            return
        if error := self._frame.measure_error():
            raise error
        raise GroundingError(
            f"The question does not ask for {name}. Measures it names: {', '.join(self._frame.metrics)}.")

    def filters(self, call: MetricCall, period: Period) -> Filters:
        chosen: dict[str, list[str]] = {}
        question = words(self._frame.text)
        for item in call.filters:
            if not _contains(question, words(item.text)):
                raise GroundingError(f"The question does not contain the filter text '{item.text}'.")
            if item.kind == "return_reason":
                ids = [r for r in RETURN_REASONS if words(r) == words(item.text)]
                if not ids:
                    raise DataNotAvailableError(f"'{item.text}' is not a recorded return reason.")
            else:
                match = self._catalogue.find(item.kind, item.text)
                ids = [e.id for e in match.matches]
                if item.kind == "promotion" and len(ids) > 1:
                    running = {
                        p["promo_id"] for p in self._promotions
                        if p["start_date"] <= period.end.isoformat() and p["end_date"] >= period.start.isoformat()}
                    ids = [i for i in ids if i in running]
                if not ids:
                    raise GroundingError(f"No {item.kind} matches '{item.text}'.")
                if len(ids) > 1:
                    raise AmbiguousQuestionError(
                        f"'{item.text}' matches {len(ids)} {item.kind} records: {', '.join(ids[:5])}. State which one.")
            chosen.setdefault(item.kind, []).extend(i for i in ids if i not in chosen.get(item.kind, []))

        for kind, ids in self._frame.mentions.items():
            if kind in call.group_by:
                continue
            if missing := [i for i in ids if i not in chosen.get(kind, [])]:
                raise GroundingError(f"The question names the {kind} {', '.join(missing)}, but the request leaves it out.")
            if len(chosen[kind]) > 1:
                raise GroundingError(f"The question names several {kind} values. Group by {kind} to keep them apart.")
        return Filters(**{kind: tuple(ids) for kind, ids in chosen.items()})

    def baseline(self, text: str | None, period: Period) -> str:
        wording = (text or "previous").strip().lower()
        others = [p for p in self._frame.periods if (p.start, p.end) != (period.start, period.end)]
        if wording in ("same period last year", "last year"):
            if not self._frame.compares_last_year:
                raise GroundingError("The question does not ask for a comparison with last year.")
            return "same period last year"
        if wording == "previous":
            if self._frame.compares_last_year:
                raise GroundingError("The question compares with last year. Use 'same period last year'.")
            if len(others) > 1 and not self._has_previous(period):
                names = ", ".join(p.label for p in others)
                raise GroundingError(
                    f"For a change between two periods, use the later one as period and the earlier one as baseline. "
                    f"The question names: {names}.")
            if self._frame.explicit_periods > 1 and others:
                before = self._catalogue.calendar.previous(period)
                if (before.start, before.end) not in [(p.start, p.end) for p in others]:
                    raise GroundingError(f"The question names the period to compare with: {others[0].label}.")
            return "previous"
        resolved = self._catalogue.calendar.resolve(text or "")
        default = None
        try:
            default = self._catalogue.calendar.previous(period)
        except AmbiguousQuestionError:
            pass
        if resolved.period and default and not others and (resolved.period.start, resolved.period.end) == (
                default.start, default.end) and not self._frame.compares_last_year:
            return "previous"
        self.period(text or "")
        return text or ""

    def _has_previous(self, period: Period) -> bool:
        try:
            self._catalogue.calendar.previous(period)
        except AmbiguousQuestionError:
            return False
        return True

    def metric_request(self, call: MetricCall, check_metric: bool = True) -> MetricRequest:
        if check_metric:
            self.metric(call.metric)
        period = self.period(call.period)
        filters = self.filters(call, period)
        if self._frame.top_n and call.limit != self._frame.top_n:
            raise GroundingError(f"The question asks for {self._frame.top_n} results; set limit to that.")
        return MetricRequest(
            metric=call.metric, period=call.period, filters=filters, group_by=tuple(call.group_by), order=call.order,
            limit=call.limit)

    def comparison_request(self, call: MetricCall, check_metric: bool = True) -> ComparisonRequest:
        if check_metric:
            self.metric(call.metric)
        period = self.period(call.period)
        by = call.group_by[0] if call.group_by else None
        if call.tool == "explain_change" and call.metric not in BRIDGED:
            raise GroundingError(f"explain_change supports only {', '.join(BRIDGED)}. Use compare_periods.")
        return ComparisonRequest(
            metric=call.metric, period=call.period, baseline=self.baseline(call.baseline, period),
            filters=self.filters(call, period), contribution_by=by)
