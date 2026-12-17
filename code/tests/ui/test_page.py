"""The page itself, driven like a browser session, with the real backend behind it."""
from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
import streamlit as st
from pydantic import SecretStr

from app.config import CODE_DIR, ProviderSettings
from app.llm import TemporaryFault
from tests.integration.conftest import plan, rules, verdict
from tests.integration.test_runs import MARGIN_Q, simple_margin
from tests.ui.conftest import SECRET, ask, everything, finish


def metrics(at):
    return {m.label: m.value for m in at.metric}


def test_opening_the_page_runs_nothing(page, backend):
    at = page()
    assert not at.exception and backend.cases == []
    assert at.title[0].value == "Business Review Analyst"
    assert "gemini-3.5-flash-lite" in everything(at)


def test_example_fills_the_question_without_running(page, backend):
    at = page()
    at.selectbox(key="example").select_index(0).run()
    assert at.text_area(key="question").value and backend.cases == []


def test_empty_question_is_explained(page, backend):
    at = ask(page(), "   ")
    assert "Enter a question" in at.warning[0].value and backend.cases == []


def test_answered_run(page, backend):
    backend.replies = simple_margin()
    at = finish(ask(page(), MARGIN_Q))
    assert not at.exception and "Answered" in at.success[0].value
    result = at.session_state["job"].result
    assert metrics(at)["Gross margin %"] == f"{result['amount'] or next(iter(result['figures'].values())):.2f}%"
    shown = everything(at)
    assert result["trace_id"] in shown and "Pending finance controller approval" in shown
    assert "Skipped specialists" in shown and "Completed" in shown and "SELECT" in shown
    assert [b.label for b in at.button] == ["Run Analysis"], "there must be no pretend approval"
    assert {b.label for b in at.get("download_button")} == {"Download result (JSON)", "Download report (Markdown)"}


def test_reruns_do_not_repeat_the_run(page, backend):
    backend.replies = simple_margin()
    at = finish(ask(page(), MARGIN_Q))
    for _ in range(3):
        at.run()
    at.selectbox(key="example").select_index(1).run()
    assert len(backend.cases) == 1 and at.success
    ask(at, MARGIN_Q)
    finish(at)
    assert len({c["case_id"] for c in backend.cases}) == 2, "a new click is a new run with its own ID"


def test_second_start_is_blocked_while_running_also_from_another_tab(page, backend):
    backend.replies = simple_margin()
    backend.gate.clear()
    at = ask(page(), MARGIN_Q)
    assert at.button(key="run").disabled and "Analysis in progress" in everything(at)
    other = page()
    assert other.button(key="run").disabled and other.session_state["job"] is at.session_state["job"]
    backend.gate.set()
    finish(at)
    assert len(backend.cases) == 1 and not at.button(key="run").disabled


def test_refusal(page, backend):
    backend.replies = {
        "Plan": [plan("data_not_held", "finance_rules")], "RulesRequest": [rules(("get_data_catalogue", "all"))] * 2,
        "RulesVerdict": [verdict("data_not_available", "Sales are not recorded by salesperson, so this cannot be shown.", ["salesperson"])]}
    at = finish(ask(page(), "What was gross margin by salesperson in August 2026?"))
    assert not at.exception and not at.success and not at.error
    assert "declined" in at.info[0].value and "DATA_NOT_AVAILABLE" in everything(at)


def test_technical_failure_is_not_shown_as_missing_data(page, backend):
    backend.replies = {"Plan": [TemporaryFault("InternalServerError 503")] * 4}
    at = finish(ask(page(), MARGIN_Q))
    assert not at.exception and not at.success and "Technical failure" in at.error[0].value
    shown = everything(at)
    assert "no code for a technical failure" in shown and metrics(at)["Unsuccessful calls"] == "4"


def test_unexpected_error_is_handled(page, backend, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("private detail")

    monkeypatch.setattr("tests.ui.conftest.run_case", broken)
    at = finish(ask(page(), MARGIN_Q))
    assert not at.exception and not at.success
    assert "unexpected error (RuntimeError)" in at.error[0].value and "private detail" not in everything(at)


def test_secrets_and_prompts_never_reach_the_page(page, backend):
    backend.replies = simple_margin()
    at = finish(ask(page(), f"{MARGIN_Q} {SECRET}"))
    at = page()
    case_id = backend.cases[0]["case_id"]
    at.selectbox(key="saved").select(case_id).run()
    shown = everything(at)
    assert "[removed]" in shown and SECRET not in shown and "You are the" not in shown


def test_missing_key_blocks_runs_but_not_reading(page, backend):
    backend.settings = backend.settings.model_copy(update={
        "gemini": ProviderSettings(api_key=SecretStr(""), base_url="http://x")})
    at = page()
    assert at.button(key="run").disabled and "GEMINI_API_KEY" in at.error[0].value


def test_saved_report_opens_without_a_run(page, backend):
    backend.replies = simple_margin()
    finish(ask(page(), MARGIN_Q))
    at = page()
    case_id = backend.cases[0]["case_id"]
    at.selectbox(key="saved").select(case_id).run()
    assert not at.exception and len(backend.cases) == 1
    assert case_id in everything(at) and at.success


def test_network_access_is_refused(page, backend, monkeypatch):
    original = st.get_option
    monkeypatch.setattr(st, "get_option", lambda name: "0.0.0.0" if name == "server.address" else original(name))
    at = page()
    assert "only runs on this computer" in at.error[0].value and not at.button


def test_supplied_configuration_is_local_and_private():
    config = tomllib.loads((CODE_DIR / ".streamlit/config.toml").read_text("utf-8"))
    assert config["server"]["address"] == "localhost"
    assert config["browser"]["gatherUsageStats"] is False and config["client"]["showErrorDetails"] == "none"


def test_dashboard_holds_no_business_rules():
    """No SQL, no figures of a case, and no agent or model calls of its own."""
    for path in [CODE_DIR / "streamlit_app.py", *Path(CODE_DIR / "dashboard").glob("*.py")]:
        text = path.read_text("utf-8")
        assert "SELECT " not in text and "app.llm" not in text and "app.orchestrator" not in text and "app.agents" not in text
