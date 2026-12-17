"""Saves the decision, the queries and a summary of the run in mock_system/."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.paths import safe_identifier, safe_join
from app.trace import QueryRecord, QueryTrace

STATUS = {
    "answered": "Pending finance controller approval",
    "refused": "Not answered",
    "technical_failure": "Technical failure: no answer was produced",
}


def save_report(
    root: Path, question: str, result: dict[str, Any], outcome: str, queries: list[QueryRecord], notes: list[str],
) -> Path:
    """Write report_store/<case_id>.md, replacing an earlier report for the same case."""
    path = safe_join(root, "report_store", f"{safe_identifier(result['case_id'])}.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    quoted = " ".join(question.split())
    lines = [
        f"# Business review: {result['case_id']}", "",
        f"**Status:** {STATUS[outcome]}  ",
        f"**Decision:** {result['decision']} ({result['reason_code']})  ",
        f"**Trace:** {result['trace_id']}", "",
        "## Question", "", f"> {quoted}", "",
        "## Answer", "", result["answer"], "",
    ]
    if result["figures"]:
        lines += ["## Figures", "", "| Figure | Value |", "| --- | ---: |"]
        lines += [f"| {name} | {value:,.2f} |" for name, value in result["figures"].items()] + [""]
    if notes:
        lines += ["## Notes on the calculation", "", *(f"- {n}" for n in notes), ""]
    if result["citations"]:
        lines += ["## Sources", "", ", ".join(result["citations"]), ""]
    if queries:
        lines += ["## Queries behind the figures", ""]
        for record in queries:
            lines += [f"{record.query_id} ({record.name}):", "", "```sql", record.runnable_sql(), "```", ""]
    temporary = path.with_suffix(".tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    os.replace(temporary, path)
    return path


def save_audit(root: Path, trace: QueryTrace | None, summary: dict[str, Any]) -> None:
    """Append every query to audit/query_log.jsonl and one line per run to audit/run_log.jsonl."""
    audit = safe_join(root, "audit")
    audit.mkdir(parents=True, exist_ok=True)
    if trace:
        trace.append_to(audit / "query_log.jsonl")
    with (audit / "run_log.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(summary, ensure_ascii=False, default=str) + "\n")
