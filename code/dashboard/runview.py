"""Reads what a run recorded (result, trace, report) and arranges it for display.

Nothing here calculates a business figure or decides an outcome. Prompts and
replies are dropped while reading, and configured keys are removed, so neither
can reach the page.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.config import CODE_DIR, Settings
from app.data.database import Database
from app.errors import AppError
from app.finance.metrics import figure_id
from app.paths import safe_identifier, safe_join
from app.render import format_figure
from app.tools.catalogue import Catalogue
from app.tools.documents import Documents
from app.trace import QueryTrace

EVALUATION_DIR = CODE_DIR / "docs" / "evaluation"
AGENTS = {
    "finance_rules": "Finance Rules", "data_analytics": "Data Analytics", "business_insights": "Business Insights",
    "validation": "Validation",
}
_PRIVATE = ("messages", "reply")
_METRICS = {
    "gross_margin_pct": "Gross margin %", "net_cogs": "Net cost of goods sold", "target_gap": "Gap to target",
    "target_gap_pct": "Gap to target, %",
}


# -- figures -----------------------------------------------------------------

@dataclass(frozen=True)
class Fig:
    key: str
    metric: str
    period: str
    scope: dict[str, tuple[str, ...]]
    value: Decimal
    unit: str | None
    """INR, percent, percentage_points or count, as recorded by the run. None if the run recorded none."""

    @property
    def text(self) -> str:
        if self.unit is None:
            return f"{self.value:,.2f}"
        return format_figure(SimpleNamespace(value=self.value, unit=self.unit)).replace("percentage points", "pp")

    def scope_text(self, names: dict[str, str]) -> str:
        return ", ".join(names.get(i, i) for ids in self.scope.values() for i in ids) or "Company"


def metric_name(metric: str) -> str:
    for suffix, words in (("_change_pct", " change, %"), ("_change", " change"), ("_contribution", " contribution")):
        if metric.endswith(suffix):
            return metric_name(metric.removesuffix(suffix)) + words
    if match := re.fullmatch(r".+_effect_(.+)", metric):
        return match.group(1).replace("_", " ").capitalize()
    return _METRICS.get(metric) or metric.replace("_", " ").capitalize()


def recorded_figures(evidence: dict[str, Any]) -> list[Fig]:
    """Every figure the run calculated, with the unit, period and scope it recorded."""
    out = []
    for item in evidence.get("figures", []):
        if item.get("value") is None:
            continue
        scope = item["scope"] if isinstance(item.get("scope"), dict) else {}
        scope = {kind: tuple(ids) if isinstance(ids, list) else (ids,) for kind, ids in scope.items()}
        key = figure_id(item["metric"], item["period"], *(i for ids in scope.values() for i in ids))
        out.append(Fig(key, item["metric"], item["period"], scope, Decimal(item["value"]), item["unit"]))
    return out


def answer_figures(result: dict[str, Any], recorded: list[Fig]) -> list[Fig]:
    """The figures of the result, described by the trace. The value always comes from the result."""
    known = {f.key: f for f in recorded}
    out = []
    for key, number in result.get("figures", {}).items():
        value, found = Decimal(str(number)), known.get(key)
        if found and found.value == value:
            out.append(found)
        else:
            out.append(Fig(key, key, "", {}, value, None))
    return out


# -- trace -------------------------------------------------------------------

@dataclass(frozen=True)
class Trace:
    events: list[dict[str, Any]]
    evidence: dict[str, Any]
    """What the Validation agent was given: figures, tested claims and managers' notes."""

    def of(self, *names: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("event") in names]

    def last(self, name: str) -> dict[str, Any]:
        found = self.of(name)
        return found[-1] if found else {}


@dataclass(frozen=True)
class AgentStep:
    agent: str
    task: str
    reason: str
    status: str
    order: int | None
    """Position in which the agent really started, or None if it did not."""
    seconds: float | None


def clean_text(text: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[removed]")
    return text


def read_trace(path: Path, secrets: Iterable[str] = ()) -> Trace:
    """Read a trace, also one that is still being written."""
    events, evidence = [], {}
    try:
        lines = clean_text(path.read_text(encoding="utf-8"), secrets).splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # the last line may be half written
        if event.get("event") == "model_call" and event.get("agent") == "validation" and event.get("status") == "ok":
            try:
                evidence = json.loads(event["messages"][1]["content"])
            except (KeyError, IndexError, TypeError, ValueError):
                evidence = {}
        events.append({k: v for k, v in event.items() if k not in _PRIVATE})
    return Trace(events, evidence if isinstance(evidence, dict) else {})


def find_live_trace(trace_dir: Path, case_id: str, since: datetime) -> Path | None:
    """The trace of a run that is still going: its name holds an ID that only the run knows."""
    if not trace_dir.is_dir():
        return None
    for path in sorted(trace_dir.glob("run-*.jsonl"), reverse=True):
        if path.stat().st_mtime < since.timestamp() - 5:
            continue
        with path.open(encoding="utf-8") as handle:
            if f'"case_id": "{case_id}"' in handle.readline():
                return path
    return None


def _time(event: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(event["time"])


def plan_steps(trace: Trace) -> list[AgentStep]:
    """The last accepted plan, with what really happened to each step."""
    accepted = [i for i, e in enumerate(trace.events) if e.get("event") == "plan" and e.get("accepted")]
    if not accepted:
        return []
    plan, after = trace.events[accepted[-1]], trace.events[accepted[-1]:]
    starts = [e for e in after if e["event"] == "agent_started"]
    finish = next((e for e in after if e["event"] == "run_finished"), None)
    ends = [*starts[1:], finish]
    steps = []
    for step in plan["selected"]:
        mine = [i for i, e in enumerate(starts) if e["agent"] == step["agent"]]
        status, seconds = "Waiting" if finish is None else "Did not run", None
        if mine:
            latest = mine[-1] == len(starts) - 1
            if finish is None:
                status = "Running" if latest else "Completed"
            else:
                status = "Failed" if latest and finish["outcome"] == "technical_failure" else "Completed"
            if all(ends[i] for i in mine):
                seconds = sum((_time(ends[i]) - _time(starts[i])).total_seconds() for i in mine)
        steps.append(AgentStep(
            step["agent"], step.get("task", ""), step.get("reason", ""), status, mine[0] + 1 if mine else None, seconds))
    return steps


def run_facts(trace: Trace) -> dict[str, Any]:
    calls = trace.of("model_call")
    times = [_time(e) for e in trace.events if "time" in e]
    return {
        "calls": len(calls),
        "failed": sum(c["status"] != "ok" for c in calls),
        "corrections": len(trace.of("rework")),
        "seconds": (times[-1] - times[0]).total_seconds() if times else None,
        "tokens": sum(c.get("prompt_tokens", 0) + c.get("completion_tokens", 0) for c in calls),
        "models": sorted({f"{c['provider']}/{c['model']}" for c in calls if c["status"] == "ok"}),
    }


# -- whole runs --------------------------------------------------------------

OUTCOMES = ("answered", "refused", "technical_failure")
_STATUS_OUTCOME = (("Pending finance controller approval", "answered"), ("Not answered", "refused"),
                   ("Technical failure", "technical_failure"))


@dataclass(frozen=True)
class RunView:
    case_id: str
    question: str
    outcome: str
    approval: str
    """The status line of the saved report."""
    result: dict[str, Any] | None
    report: str | None
    trace: Trace
    figures: list[Fig] = field(default_factory=list)
    recorded: list[Fig] = field(default_factory=list)


@dataclass(frozen=True)
class SavedReport:
    case_id: str
    status: str
    decision: str
    trace_id: str
    modified: datetime


def _header(report: str) -> dict[str, str]:
    """Fields above the question. Text below it can contain anything the user typed."""
    head = report.split("\n## Question", 1)[0]
    return dict(re.findall(r"^\*\*(\w+):\*\* (.*?)\s*$", head, re.MULTILINE))


def _question(report: str) -> str:
    match = re.search(r"^## Question\n\n> (.*)$", report, re.MULTILINE)
    return match.group(1) if match else ""


def read_report(settings: Settings, case_id: str) -> str | None:
    try:
        path = safe_join(settings.mock_system_dir, "report_store", f"{safe_identifier(case_id)}.md")
        return clean_text(path.read_text(encoding="utf-8"), settings.secrets)
    except (OSError, AppError):
        return None


def list_reports(settings: Settings) -> list[SavedReport]:
    """Saved reports, newest first."""
    folder = settings.mock_system_dir / "report_store"
    out = []
    for path in folder.glob("*.md") if folder.is_dir() else ():
        if (report := read_report(settings, path.stem)) is None:
            continue
        head = _header(report)
        out.append(SavedReport(
            path.stem, head.get("Status", "Unknown"), head.get("Decision", ""), head.get("Trace", ""),
            datetime.fromtimestamp(path.stat().st_mtime)))
    return sorted(out, key=lambda r: (r.modified, r.case_id), reverse=True)


def _matching_result(settings: Settings, case_id: str, trace_id: str, folders: Iterable[Path]) -> dict[str, Any] | None:
    for folder in folders:
        try:
            result = json.loads(clean_text((folder / f"{case_id}.json").read_text(encoding="utf-8"), settings.secrets))
        except (OSError, ValueError):
            continue
        if isinstance(result, dict) and result.get("trace_id") == trace_id:
            return result
    return None


def _matching_trace(settings: Settings, case_id: str, trace_id: str) -> Trace:
    try:
        paths = [safe_join(settings.trace_dir, f"{safe_identifier(trace_id)}.jsonl"),
                 EVALUATION_DIR / "traces" / f"{safe_identifier(case_id)}.jsonl"]
    except AppError:
        return Trace([], {})
    for path in paths:
        trace = read_trace(path, settings.secrets)
        if trace.events and trace.events[0].get("trace_id") == trace_id:
            return trace
    return Trace([], {})


def load_run(
    settings: Settings, case_id: str, results_dir: Path, result: dict[str, Any] | None = None,
) -> RunView:
    """Bring together everything recorded about one run. Missing parts stay empty."""
    report = read_report(settings, case_id)
    head = _header(report or "")
    trace_id = result["trace_id"] if result else head.get("Trace", "")
    if report and head.get("Trace") != trace_id:
        report, head = None, {}  # the saved report belongs to another run
    result = result or _matching_result(
        settings, case_id, trace_id, (results_dir, EVALUATION_DIR / "results"))
    trace = _matching_trace(settings, case_id, trace_id)
    approval = head.get("Status", "No saved report was found")
    outcome = trace.last("run_finished").get("outcome") or next(
        (o for text, o in _STATUS_OUTCOME if approval.startswith(text)), "technical_failure")
    recorded = recorded_figures(trace.evidence)
    return RunView(
        case_id=case_id, question=trace.last("run_started").get("question") or _question(report or ""), outcome=outcome,
        approval=approval, result=result, report=report, trace=trace, recorded=recorded,
        figures=answer_figures(result, recorded) if result else [])


# -- sources -----------------------------------------------------------------

def report_queries(report: str | None) -> list[tuple[str, str]]:
    """Title and SQL of the queries behind the figures, as saved in the report."""
    section = (report or "").rpartition("\n## Queries behind the figures\n")[2] if report else ""
    return re.findall(r"^(Q\d+ \([\w ]+\)):\n\n```sql\n(.*?)\n```$", section, re.MULTILINE | re.DOTALL)


def sort_citations(citations: Iterable[str], titles: dict[str, str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {"Definitions and standards": [], "Business documents": [], "Data tables": []}
    for item in citations:
        if re.fullmatch(r"(?:M|RS)\d+", item):
            groups["Definitions and standards"].append(titles.get(item, item))
        elif match := re.fullmatch(r"(\d{4}-\d{2})_(\w+)", item):
            groups["Business documents"].append(f"Manager's note ({match.group(2).capitalize()}, {match.group(1)})")
        elif re.fullmatch(r"PR-\d+", item):
            groups["Business documents"].append(f"Promotion brief {item}")
        elif item in ("metric_definitions", "finance_calendar", "reporting_standards"):
            groups["Business documents"].append(item.replace("_", " ").capitalize())
        else:
            groups["Data tables"].append(item)
    return {name: items for name, items in groups.items() if items}


def reference_names(settings: Settings) -> tuple[dict[str, str], dict[str, str]]:
    """Names of regions, products and so on by ID, and titles of policy sections by code."""
    names: dict[str, str] = {}
    db = Database(settings.database_path, QueryTrace("dashboard", None))
    try:
        catalogue = Catalogue(db)
        for kind in ("region", "product", "customer", "promotion"):
            names |= {e.id: e.name for e in catalogue.entities(kind) if not e.flagged}
    finally:
        db.close()
    return names, Documents(settings.docs_dir).section_titles()


_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+\-.!|~$<>:&])")


def plain(text: str) -> str:
    """Text for a Markdown element, shown exactly as written: no links, images or formatting."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def safe_report(report: str) -> str:
    """A report as Markdown, without links or images, which could load something from elsewhere."""
    return report.replace("![", "!\u200b[").replace("](", "]\u200b(").replace("][", "]\u200b[")
