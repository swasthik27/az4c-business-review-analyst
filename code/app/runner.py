"""Runs one case from question to saved decision."""
from __future__ import annotations

import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.checks import check_result, load_schema, verify_figures
from app.config import REPO_DIR, Settings, load_settings
from app.data.database import Database
from app.errors import AppError, ConfigError, UnverifiedAnswerError
from app.finance.metrics import MetricEngine
from app.finance.verify import Verifier
from app.llm import ModelClient, Transport
from app.orchestrator import REFUSAL_RULES, Orchestrator, Outcome
from app.paths import safe_identifier
from app.persistence import save_audit, save_report
from app.question import read_question
from app.runlog import RunLog
from app.tools.catalogue import Catalogue
from app.tools.documents import Documents
from app.tools.toolbox import Evidence, Toolbox
from app.trace import QueryTrace

MAX_QUESTION_LENGTH = 2000


@dataclass
class _Failure:
    stage: str
    error: Exception

    def text(self, trace_id: str) -> str:
        return (
            "The system could not complete this analysis because of a technical failure, so it has no answer to give. "
            "This does not mean that the business data is missing. Run the question again, or ask for the log of "
            f"{trace_id}."
        )


def run_case(
    case: dict[str, Any], auto_approve: bool = False, settings: Settings | None = None,
    transports: dict[str, Transport] | None = None, **client_options: Any,
) -> dict[str, Any]:
    """Run one case. Every case with a usable case_id gets a schema-valid, saved result.

    Part A has no approval step, so auto_approve changes nothing: an answer is
    always saved as pending approval.
    """
    case_id = safe_identifier(case.get("case_id"))
    question = case.get("input", {}).get("question") if isinstance(case.get("input"), dict) else None
    question = question.strip() if isinstance(question, str) else ""
    failure: _Failure | None = None
    if settings is None:
        try:
            settings = load_settings()
        except ConfigError as exc:
            # Fall back to the repository's own folders, so that this failure is saved as well.
            settings, failure = load_settings({}), _Failure("settings", exc)
    trace_id = f"run-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
    log = RunLog(settings.trace_dir / f"{trace_id}.jsonl", trace_id, case_id, settings.secrets)
    question = log.clean(question)  # a key pasted into a question must not be sent or saved
    log.add("run_started", question=question, models={
        agent: [f"{p}/{m}" for p, m in settings.routes(agent)] for agent in settings.models[settings.primary_provider]})

    trace = QueryTrace(trace_id, case_id)
    evidence = Evidence()
    outcome: Outcome | None = None
    db: Database | None = None
    stage = "open data"
    try:
        if failure:
            raise failure.error
        schema = load_schema(settings.data_dir, REPO_DIR)
        if not question or len(question) > MAX_QUESTION_LENGTH:
            outcome = Outcome(
                "cannot_answer", "AMBIGUOUS_QUESTION",
                "The case contains no question." if not question else "The question is too long. Ask one question.",
                citations=REFUSAL_RULES["AMBIGUOUS_QUESTION"])
        else:
            db = Database(settings.database_path, trace)
            catalogue = Catalogue(db)
            engine = MetricEngine(db, catalogue)
            documents = Documents(settings.docs_dir)
            promotions, _ = db.query(
                "promotions", "SELECT promo_id, name, region_id, start_date, end_date FROM promotions ORDER BY promo_id")
            frame = read_question(question, catalogue, promotions)
            log.add("question_read", **frame.signals())
            toolbox = Toolbox(db, catalogue, engine, documents, frame, promotions, evidence, log)
            stage = "agents"
            llm = ModelClient(settings, log, transports, **client_options)
            outcome = Orchestrator(llm, toolbox, catalogue, documents, log).run()
            if outcome.decision == "answered" and evidence.results:
                stage = "independent verification"
                trace.agent = "verifier"
                checks = verify_figures(evidence, Verifier(db, engine))
                failed = [c for c in checks if not c.passed]
                log.add("figures_verified", checks=len(checks), failed=[c.model_dump() for c in failed])
                if failed:
                    raise UnverifiedAnswerError(f"{len(failed)} figure check(s) failed, first: {failed[0].name}.")
        stage = "result"
        result = _result(case_id, trace_id, outcome, trace)
        check_result(result, schema, outcome.headline, outcome.figures, evidence.tables if outcome.figures else [], False)
    except Exception as exc:  # any fault must still give a saved, honest result
        failure = failure or _Failure(stage, exc)
    finally:
        if db:
            db.close()
    if failure:
        outcome, result = None, _failed(case_id, trace_id, failure, trace)

    try:
        _save(settings, log, trace, question, result, outcome, failure, evidence)
    except OSError as exc:
        failure = _Failure("save", exc)
        result = _failed(case_id, trace_id, failure, trace)
        print(f"{case_id}: the decision could not be saved: {type(exc).__name__}", file=sys.stderr)
    if failure:
        print(f"{case_id}: technical failure at stage '{failure.stage}'. See {log.path}", file=sys.stderr)
    return result


def _result(case_id: str, trace_id: str, outcome: Outcome, trace: QueryTrace) -> dict[str, Any]:
    headline = outcome.headline
    amount = float(headline.value) if headline and headline.unit == "INR" and headline.value is not None else None
    return {
        "case_id": case_id,
        "decision": outcome.decision,
        "reason_code": outcome.reason_code,
        "amount": amount,
        "citations": list(outcome.citations),
        "needs_human": outcome.decision == "answered",
        "trace_id": trace_id,
        "answer": outcome.answer,
        "figures": {f.figure_id: float(f.value) for f in outcome.figures if f.value is not None},
        "queries": [r.runnable_sql() for r in trace.records],
    }


def _failed(case_id: str, trace_id: str, failure: _Failure, trace: QueryTrace) -> dict[str, Any]:
    """The schema has no code for a technical failure, so the answer says plainly what happened."""
    return {
        "case_id": case_id, "decision": "cannot_answer", "reason_code": "DATA_NOT_AVAILABLE", "amount": None,
        "citations": [], "needs_human": True, "trace_id": trace_id, "answer": failure.text(trace_id), "figures": {},
        "queries": [r.runnable_sql() for r in trace.records],
    }


def _save(
    settings: Settings, log: RunLog, trace: QueryTrace, question: str, result: dict[str, Any], outcome: Outcome | None,
    failure: _Failure | None, evidence: Evidence,
) -> None:
    status = "technical_failure" if failure else "answered" if result["decision"] == "answered" else "refused"
    calls = log.of("model_call")
    plans = [p for p in log.of("plan") if p["accepted"]]
    error = None
    if failure:
        # Unexpected errors can carry arbitrary text, so only their type is kept.
        detail = str(failure.error) if isinstance(failure.error, AppError) else "unexpected error"
        error = {"stage": failure.stage, "type": type(failure.error).__name__, "detail": detail}
    used = {q for f in (outcome.figures if outcome else ()) for q in f.query_ids}
    report = save_report(
        settings.mock_system_dir, question, result, status, [r for r in trace.records if r.query_id in used],
        evidence.notes if outcome and outcome.figures else [])
    summary = {
        "trace_id": result["trace_id"], "case_id": result["case_id"], "outcome": status,
        "decision": result["decision"], "reason_code": result["reason_code"],
        "specialists_planned": list(dict.fromkeys(s["agent"] for p in plans for s in p["selected"])),
        "specialists_run": [e["agent"] for e in log.of("agent_started")],
        "plans": len(log.of("plan")), "reworks": len(log.of("rework")), "model_calls": len(calls),
        "failed_model_calls": sum(c["status"] != "ok" for c in calls),
        "models_used": sorted({f"{c['provider']}/{c['model']}" for c in calls if c["status"] == "ok"}),
        "providers_down": [f"{e['provider']}/{e['model']}: {e['reason']}" for e in log.of("provider_down")],
        "tokens": sum(c["prompt_tokens"] + c["completion_tokens"] for c in calls),
        "queries": len(trace.records), "technical_failure": error,
    }
    save_audit(settings.mock_system_dir, trace, log.clean(summary))
    log.add("run_finished", report=str(report), **{k: v for k, v in summary.items() if k not in ("trace_id", "case_id")})
