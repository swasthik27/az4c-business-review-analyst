"""Runs the whole application with scripted model replies. No network is used.

These tests show how the code around the models behaves. They do not show that
the live models work; that needs a run with a real key.
"""
from __future__ import annotations

import json
from collections import defaultdict
from types import SimpleNamespace

import jsonschema
import pytest
from pydantic import SecretStr

from app.checks import load_schema
from app.config import REPO_DIR, ProviderSettings
from app.llm import RawReply
from app.runner import run_case

FAKE_KEY = "gsk_FAKEKEYfortests1234567890"


def plan(intent, *agents):
    everyone = ("finance_rules", "data_analytics", "business_insights", "validation")
    return {
        "intent": intent,
        "steps": [{"agent": a, "task": "do it", "reason": "needed"} for a in agents],
        "skipped": [{"agent": a, "reason": "not needed"} for a in everyone if a not in agents],
    }


def metric(tool="query_metric", metric="net_revenue", period="August 2026", baseline=None, filters=(), group_by=(),
           order="highest", limit=None):
    return {"tool": tool, "metric": metric, "period": period, "baseline": baseline,
            "filters": [{"kind": k, "text": t} for k, t in filters], "group_by": list(group_by), "order": order,
            "limit": limit}


def analytics(*calls, cannot_do=None):
    return {"calls": list(calls), "cannot_do": cannot_do}


def rules(*calls):
    return {"calls": [{"tool": t, "argument": a} for t, a in calls]}


def verdict(status, answer="", missing=(), sections=()):
    return {"status": status, "answer": answer, "missing_data": list(missing), "sections": list(sections)}


def insights(*calls):
    return {"calls": [{"tool": t, "region": r, "period": p, "claim": c} for t, r, p, c in calls]}


def draft(answer, disagreements=()):
    return {"answer": answer, "disagreements": list(disagreements)}


PASS = {"verdict": "pass", "issues": []}


class Script:
    """Replies by contract name, in order. A callable receives the messages; an exception is raised."""

    def __init__(self, replies):
        self.replies = {name: list(items) for name, items in replies.items()}
        self.seen = defaultdict(list)
        self.models = defaultdict(set)

    def __call__(self, model, messages, name, schema):
        self.seen[name].append([dict(m) for m in messages])
        self.models[name].add(model)
        queue = self.replies.get(name)
        assert queue, f"unexpected model call for {name}"
        item = queue.pop(0)
        if callable(item):
            item = item(messages)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, RawReply):
            return item
        return RawReply(item if isinstance(item, str) else json.dumps(item), prompt_tokens=10, completion_tokens=5)

    def text(self, name):
        return json.dumps(self.seen[name])


@pytest.fixture
def run(tmp_path, settings):
    """run(question, Plan=[...], ...) -> result, events, report and audit of one case."""
    schema = load_schema(settings.data_dir, REPO_DIR)

    def go(question, case_id="T-1", script=None, settings_update=None, transports=None, **replies):
        script = script or Script(replies)
        own = settings.model_copy(update={
            "mock_system_dir": tmp_path / "mock_system", "trace_dir": tmp_path / "traces",
            "quota_file": tmp_path / "quota.json", "primary_provider": "groq", "fallback_provider": None,
            "groq": ProviderSettings(api_key=SecretStr(FAKE_KEY), base_url="http://127.0.0.1:9"),
            **(settings_update or {})})
        waits = []
        result = run_case({"case_id": case_id, "input": {"question": question}}, settings=own,
                          transports=transports or {"groq": script},
                          sleep=waits.append)
        jsonschema.validate(result, schema)
        trace_file = own.trace_dir / f"{result['trace_id']}.jsonl"
        audit = own.mock_system_dir / "audit"
        read = lambda p: [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
        events = read(trace_file)
        return SimpleNamespace(
            result=result, events=events, script=script, waits=waits,
            of=lambda name: [e for e in events if e["event"] == name],
            report=(own.mock_system_dir / "report_store" / f"{case_id}.md").read_text(encoding="utf-8"),
            runs=read(audit / "run_log.jsonl"), queries=read(audit / "query_log.jsonl"),
            files=[p for p in tmp_path.rglob("*") if p.is_file()])

    return go
