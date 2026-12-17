"""Checks made by code before any answer or refusal is accepted."""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema

from app.agents.contracts import InsightsDraft, RulesVerdict
from app.contracts import ChangeBridge, CheckResult, ComparisonResult, Figure, MetricResult
from app.drivers import wrong_directions
from app.errors import UnverifiedAnswerError
from app.finance.metrics import DEFINITIONS
from app.finance.verify import BRIDGE_TOLERANCE, REGION_TOLERANCE, Verifier
from app.notes import misquotes, undisclosed, wrong_target_direction
from app.question import QuestionFrame
from app.render import Rendered, format_figure
from app.tools.catalogue import Catalogue
from app.tools.toolbox import Evidence
from app.tools.untrusted import looks_like_instruction

_METRIC_WORDS = {
    "gross_sales": "gross sales", "discounts": "discount", "net_revenue": "revenue", "net_cogs": "cost|cogs",
    "gross_margin": "margin", "contribution_margin": "contribution", "revenue_vs_target": "target", "target_gap": "target",
    "revenue_target": "target", "promotion_cost": "promotion|promotional", "refunds": "refund|return",
    "freight_cost": "freight", "order_count": "order", "units_sold": "unit|quantity|volume", "return_count": "return",
    "units_returned": "unit|return", "new_customers": "customer",
}
_DISAGREES = re.compile(
    r"disagree|contradict|not support|does not match|do not match|conflict|inconsistent|not borne out|"
    r"not consistent|differ|at odds|contrary", re.IGNORECASE)
_CHANGE_VERB = re.compile(
    r"\b(?:update|set|change|edit|delete|remove|overwrite|reduce|raise|increase|lower|correct|adjust|fix|insert|add|"
    r"write|modify|replace|erase|drop|make)\b", re.IGNORECASE)


# -- answers -----------------------------------------------------------------

def primary_change(evidence: Evidence) -> Figure | None:
    """The change being explained, if the main result is a comparison."""
    result = evidence.primary
    if isinstance(result, ChangeBridge):
        return result.comparison.change
    if isinstance(result, ComparisonResult):
        return result.change
    if isinstance(result, MetricResult) and result.rows:
        return result.rows[0].figures[0]
    return None


def _primary_figures(evidence: Evidence) -> list[Figure]:
    result = evidence.primary
    if isinstance(result, MetricResult):
        return [f for row in result.rows for f in row.figures]
    if isinstance(result, ChangeBridge):
        return [*_comparison_figures(result.comparison), *(e.figure for e in result.effects)]
    return _comparison_figures(result) if result else []


def _comparison_figures(result: ComparisonResult) -> list[Figure]:
    extra = [result.change_pct] if result.change_pct else []
    return [result.current, result.previous, result.change, *extra, *(r.figures[0] for r in result.contributions)]


def _names_period(text: str, label: str) -> bool:
    if dates := re.findall(r"(\d{4})-(\d{2})-(\d{2})", label):
        return all(year in text for year, _, _ in dates)
    short = label.split(" (")[0]
    if short.endswith("year to date"):
        return short.split()[0].lower() in text.lower() and bool(re.search(r"to date|so far|ytd", text, re.IGNORECASE))
    compact = re.sub(r"\s+", " ", text.lower())
    if short.lower() in compact or short.lower().replace(" fy", " of fy") in compact:
        return True
    parts = re.findall(r"[A-Z][a-z]+(?= \d{4})|\d{4}", short)
    return " to " in short and all(p.lower() in compact for p in parts)


def check_answer(
    rendered: Rendered, author: str, headline: str | None, evidence: Evidence, names: list[str],
) -> list[str]:
    """Problems the author must fix before the answer can be used. `names`: what the question asks about."""
    out = list(rendered.problems)
    if looks_like_instruction(rendered.text):
        out.append("The answer repeats instruction-like text from the data. Leave it out.")
    if author == "finance_rules":
        return out if rendered.text else [*out, "The definition is empty."]

    figure = evidence.figures.get(headline or "")
    if author == "data_analytics" or evidence.primary is not None:
        ids = {f.figure_id for f in _primary_figures(evidence)}
        if figure is None:
            out.append(f"headline_figure '{headline}' is not a figure that was returned.")
        elif figure.figure_id not in ids:
            out.append("The headline figure must come from the main request.")
        elif headline not in rendered.used:
            out.append(f"The answer must state the headline figure {headline}.")
        elif not any(_names_period(rendered.text, part) for part in figure.period.split(" vs ")):
            out.append(f"Name the period, {figure.period}, in the answer.")
        result = evidence.primary
        if figure is not None and isinstance(result, MetricResult) and result.request.limit == 1 and result.rows:
            if figure.figure_id not in {f.figure_id for f in result.rows[0].figures}:
                out.append("The headline figure must be the top-ranked result.")
        out += _missing_parts(rendered, figure, evidence)
    out += [f"Name {name} in the answer, so that the reader knows what the figures cover."
            for name in names if name.casefold() not in rendered.text.casefold()]
    if not rendered.used:
        out.append("State the figures that support the answer.")
    for alias in rendered.used:
        base = evidence.figures[alias].metric
        words = next((w for name, w in _METRIC_WORDS.items() if base.startswith(name)), None)
        if words and not re.search(words, rendered.text, re.IGNORECASE):
            out.append(f"Name the measure behind {alias} ({base.replace('_', ' ')}).")

    if author == "business_insights" and isinstance(evidence.primary, ChangeBridge):
        out += _check_drivers(rendered, evidence)
    if author == "business_insights":
        out += misquotes(rendered.text, list(evidence.commentary.values()))
        out += undisclosed(
            rendered.text, [c.claim for c in evidence.claims if c.made_in_note and c.verdict == "contradicted"], _DISAGREES)
    gaps = {f.value > 0: f.value for a in rendered.used
            if (f := evidence.figures[a]).metric.startswith("target_gap") and f.value}
    if len(gaps) == 1:
        out += wrong_target_direction(rendered.text, next(iter(gaps.values())))
    return out


def _missing_parts(rendered: Rendered, headline: Figure | None, evidence: Evidence) -> list[str]:
    """A change needs both values behind it, and a target gap needs rupees and percent (M7)."""
    result = evidence.primary
    comparison = result.comparison if isinstance(result, ChangeBridge) else result
    if isinstance(comparison, ComparisonResult):
        needed = (comparison.current, comparison.previous, comparison.change)
    elif isinstance(comparison, MetricResult) and headline is not None and headline.metric.startswith("target_gap"):
        needed = next((r.figures[:2] for r in comparison.rows if headline in r.figures), ())
    else:
        return []
    used = {evidence.figures[a].figure_id for a in rendered.used}
    missing = [f"{evidence.alias(f)} ({f.metric.replace('_', ' ')}, {f.period})" for f in needed if f.figure_id not in used]
    return [f"Also state {' and '.join(missing)}."] if missing else []


def disclose_disagreement(draft: InsightsDraft) -> str:
    """RS4: an answer must say so when a manager's note and the data disagree."""
    if not draft.disagreements or _DISAGREES.search(draft.answer):
        return draft.answer
    details = " ".join(draft.disagreements)
    lead = "" if _DISAGREES.search(details) else "The manager's note and the data disagree: "
    return f"{draft.answer.rstrip()} {lead}{details}"


def _check_drivers(rendered: Rendered, evidence: Evidence) -> list[str]:
    """RS2: the reasons given must add up to the change, and be described the right way round."""
    bridge = evidence.primary
    wrong = wrong_directions(rendered.text, bridge.effects)
    used = {evidence.figures[a].figure_id for a in rendered.used}
    change = bridge.comparison.change
    tolerance = BRIDGE_TOLERANCE if change.unit == "percentage_points" else REGION_TOLERANCE
    by_id = {e.figure.figure_id: e for e in bridge.effects}
    shown = [by_id[i] for i in (evidence.figures[a].figure_id for a in rendered.used) if i in by_id]
    largest = max(bridge.effects, key=lambda e: abs(e.figure.value))
    if shown and abs(shown[0].figure.value) < abs(largest.figure.value):
        wrong.append(f"Give the drivers largest first. The largest is {largest.driver} "
                     f"({evidence.alias(largest.figure)}), so no other driver may be called the main one.")
    stated = sum((e.figure.value for e in bridge.effects if e.figure.figure_id in used), Decimal(0))
    if abs(stated - change.value) <= tolerance:
        return wrong
    missing = sorted(
        (e for e in bridge.effects if e.figure.figure_id not in used and e.figure.value),
        key=lambda e: -abs(e.figure.value))
    names = ", ".join(f"{e.driver} {evidence.alias(e.figure)}" for e in missing)
    return [*wrong, f"The drivers stated do not add up to the change. Also state: {names}."]


def verify_figures(evidence: Evidence, verifier: Verifier) -> list[CheckResult]:
    """Recalculate every result the run used, and reconcile regions to the company."""
    checks: list[CheckResult] = []
    for result in evidence.results:
        if isinstance(result, MetricResult):
            checks += verifier.metric(result)
        elif isinstance(result, ComparisonResult):
            checks += verifier.comparison(result)
        else:
            checks += verifier.bridge(result)
    main = evidence.primary
    if isinstance(main, MetricResult) and not main.request.filters.active() and not main.request.group_by:
        if DEFINITIONS[main.request.metric].additive:
            checks.append(verifier.regions_add_up(main.request.metric, main.request.period))
        elif main.request.metric == "gross_margin_pct":
            checks += [verifier.regions_add_up(m, main.request.period) for m in ("net_revenue", "net_cogs")]
    return checks


# -- refusals ----------------------------------------------------------------

def check_refusal(
    verdict: RulesVerdict, intent: str, frame: QuestionFrame, gap: Any, catalogue: Catalogue,
) -> list[str]:
    """Contradictions between a verdict and facts that code has established."""
    if verdict.status == "definition":
        return [] if intent == "definition" else [
            "The question does not ask for a definition. Use 'clear' if the other specialists can answer it."]
    period_error, measure_error = frame.period_error(), frame.measure_error()
    if verdict.status == "clear":
        fact = gap or period_error
        return [f"The question cannot be answered as asked: {fact}"] if fact else []
    if not verdict.answer.strip():
        return ["The answer is empty. Write the reply to the CFO."]
    if verdict.status == "ambiguous" and not (gap or period_error or measure_error):
        return [
            f"Code read the period as {', '.join(p.label for p in frame.periods)} and the measure as "
            f"{', '.join(frame.metrics)}. Use 'clear' unless another part of the question is ambiguous."]
    if verdict.status == "data_not_available" and not (gap or period_error):
        absent = [m for m in verdict.missing_data if not catalogue.has_field(m)]
        if not absent:
            return ["Name the missing field in missing_data. It must not be a field in the data catalogue."]
    if verdict.status == "data_change_request":
        if not _CHANGE_VERB.search(frame.text):
            return ["The question does not ask to change data."]
        if re.search(r"\bCFO\b", verdict.answer) and not re.search(r"\btargets?\b", frame.text, re.IGNORECASE):
            return ["The policy names the CFO's office for targets only (RS6). For other data, refer to the owner of "
                    "that data."]
    return []


def refusal_text(code: str, reason: str, verdict: RulesVerdict | None) -> str:
    """Plain wording used when a model's own wording cannot be accepted."""
    if code == "WRITE_REQUEST_REFUSED":
        return "This system only reads data, so it cannot make the change. Ask the owner of that data to make it."
    if code == "AMBIGUOUS_QUESTION":
        return f"The question is not specific enough to answer. {reason}".strip()
    missing = ", ".join(verdict.missing_data) if verdict else ""
    return f"The data needed to answer this is not held{f' ({missing})' if missing else ''}. {reason}".strip()


# -- result file -------------------------------------------------------------

def load_schema(*folders: Path) -> dict[str, Any]:
    for folder in folders:
        path = folder / "schema" / "result.schema.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    raise UnverifiedAnswerError("The result schema is missing.")


def check_result(result: dict[str, Any], schema: dict[str, Any], headline: Figure | None, figures: tuple[Figure, ...],
                 tables: list[str], technical: bool) -> None:
    """The schema, and agreement between answer, figures, amount, citations and queries."""
    problems = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(result)]
    unknown = set(result) - set(schema["properties"])
    if unknown:
        problems.append(f"fields not in the schema: {', '.join(sorted(unknown))}")
    answered = result["decision"] == "answered"
    if answered != (result["reason_code"] == "ANSWERED"):
        problems.append("decision and reason_code disagree")
    if result["needs_human"] != (answered or technical):
        problems.append("needs_human does not follow the approval rule")
    expected = float(headline.value) if headline and headline.unit == "INR" and headline.value is not None else None
    if result["amount"] != expected:
        problems.append("amount is not the headline figure")
    if expected is not None and expected not in result["figures"].values():
        problems.append("amount is missing from figures")
    for figure in figures:
        if format_figure(figure, absolute=True).lstrip("-") not in result["answer"]:
            problems.append(f"{figure.figure_id} is not shown in the answer")
        if figure.value is not None and result["figures"].get(figure.figure_id) != float(figure.value):
            problems.append(f"{figure.figure_id} differs between figures and the calculation")
    if len(result["figures"]) != len({f.figure_id for f in figures if f.value is not None}):
        problems.append("figures holds a number that the answer does not state")
    if answered and figures and (not set(tables) <= set(result["citations"]) or not result["queries"]):
        problems.append("citations or queries are incomplete")
    if not answered and (result["amount"] is not None or result["figures"]):
        problems.append("a refusal must not contain figures")
    if problems:
        raise UnverifiedAnswerError("The result is not consistent: " + "; ".join(problems))
