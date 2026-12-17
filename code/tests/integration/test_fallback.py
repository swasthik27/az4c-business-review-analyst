"""Switching to the fallback provider, and not calling a model whose daily quota is used up."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import SecretStr

from app.config import ProviderSettings, load_settings
from app.errors import ConfigError
from app.llm import PermanentFault, QuotaExhausted, RateLimited, TemporaryFault
from app.quota import QuotaMemory, exhausted_until
from tests.integration.conftest import PASS, Script, plan
from tests.integration.test_runs import MARGIN_Q, simple_margin

GEMINI = {"fallback_provider": "gemini",
          "gemini": ProviderSettings(api_key=SecretStr("gemini-key"), base_url="http://127.0.0.1:9")}


def statuses(out):
    return [(c["provider"], c["agent"], c["status"]) for c in out.of("model_call")]


def test_exhausted_groq_model_is_replaced_and_the_other_groq_model_still_used(run):
    def exhausted(messages):
        raise QuotaExhausted("RateLimitError 429", 864.0)

    groq = Script(simple_margin(Plan=[exhausted] * 3, ValidationReport=[exhausted] * 3))
    gemini = Script({"Plan": [plan("calculation", "data_analytics", "validation")], "ValidationReport": [PASS]})
    out = run(MARGIN_Q, settings_update=GEMINI, transports={"groq": groq, "gemini": gemini})
    assert out.result["decision"] == "answered"
    assert statuses(out) == [
        ("groq", "orchestrator", "quota_exhausted"), ("gemini", "orchestrator", "ok"), ("groq", "analytics", "ok"),
        ("groq", "analytics", "ok"), ("gemini", "validation", "ok")], "the exhausted model is tried only once"
    assert out.waits == []
    assert len(out.runs[0]["models_used"]) == 2 and len(out.runs[0]["providers_down"]) == 1


def test_later_run_does_not_call_the_exhausted_model(run):
    replies = {"Plan": [QuotaExhausted("RateLimitError 429", 864.0)]}
    run(MARGIN_Q, **replies)
    out = run(MARGIN_Q, case_id="T-2", Plan=[])
    assert out.of("model_call") == []
    assert out.runs[-1]["outcome"] == "technical_failure"
    assert "next attempt after" in out.runs[-1]["technical_failure"]["detail"]


@pytest.mark.parametrize("faults, groq_calls", [
    ([TemporaryFault("503")] * 4, 4), ([RateLimited("429", 5.0)] * 4, 4), ([RateLimited("429", 500.0)], 1)])
def test_fallback_after_bounded_retries(run, faults, groq_calls):
    everything = simple_margin()
    groq = Script({**everything, "Plan": faults, "ValidationReport": []})
    gemini = Script({"Plan": everything["Plan"], "ValidationReport": [PASS]})
    out = run(MARGIN_Q, settings_update=GEMINI, transports={"groq": groq, "gemini": gemini})
    assert out.result["decision"] == "answered"
    assert len([s for s in statuses(out) if s[:2] == ("groq", "orchestrator")]) == groq_calls
    assert ("gemini", "validation", "ok") in statuses(out), "a model that is down is not tried again in the same run"


def test_short_limit_waits_as_asked_and_stays_with_the_provider(run):
    out = run(MARGIN_Q, settings_update=GEMINI, **simple_margin(
        Plan=[RateLimited("429", 11.0), plan("calculation", "data_analytics", "validation")]))
    assert out.waits == [11.0] and {s[0] for s in statuses(out)} == {"groq"}


def test_rejected_key_is_not_hidden_by_the_fallback(run):
    out = run(MARGIN_Q, settings_update=GEMINI,
              transports={"groq": Script({"Plan": [PermanentFault("401")]}), "gemini": Script({})})
    assert statuses(out) == [("groq", "orchestrator", "failed")]
    assert "refused" in out.runs[0]["technical_failure"]["detail"]


def test_both_providers_exhausted_is_a_technical_failure(run):
    dead = {"Plan": [QuotaExhausted("429", None)]}
    out = run(MARGIN_Q, settings_update=GEMINI, transports={"groq": Script(dead), "gemini": Script(dead)})
    assert len(out.of("model_call")) == 2 and out.result["needs_human"] is True
    assert out.runs[0]["outcome"] == "technical_failure" and out.result["figures"] == {}


def test_when_to_try_again():
    noon = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    assert exhausted_until("groq", 864.0, noon) == noon + timedelta(seconds=864)
    assert exhausted_until("gemini", 23.0, noon) == datetime(2026, 12, 18, 8, tzinfo=timezone.utc)


@pytest.mark.parametrize("content", ["", "[]", "broken", '{"groq/m": 5}', '{"groq/m": "soon"}'])
def test_damaged_quota_file_is_ignored(tmp_path, content):
    path = tmp_path / "quota.json"
    path.write_text(content, encoding="utf-8")
    now = datetime.now(timezone.utc)
    memory = QuotaMemory(path)
    assert memory.blocked_until("groq", "m", now) is None
    memory.block("groq", "m", now + timedelta(hours=1))
    assert memory.blocked_until("groq", "m", now) and not memory.blocked_until("groq", "m", now + timedelta(hours=2))
    assert "groq/m" in json.loads(path.read_text("utf-8"))


KEYS = {"GROQ_API_KEY": "a", "GROQ_BASE_URL": "http://g", "GEMINI_API_KEY": "b", "GEMINI_BASE_URL": "http://h"}


@pytest.mark.parametrize("env, providers", [
    ({}, ["gemini"]),
    ({"LLM_PROVIDER": "", "LLM_FALLBACK": ""}, ["gemini"]),  # an .env file made from .env.example
    ({"GROQ_API_KEY": "", "GROQ_BASE_URL": ""}, ["gemini"]),
    ({"LLM_FALLBACK": "groq"}, ["gemini", "groq"]),
    ({"LLM_FALLBACK": "groq", "GROQ_API_KEY": ""}, ["gemini"]),
    ({"LLM_PROVIDER": "groq"}, ["groq"]),
    ({"LLM_PROVIDER": "groq", "LLM_FALLBACK": "gemini"}, ["groq", "gemini"]),
    ({"LLM_PROVIDER": "groq", "LLM_FALLBACK": "groq"}, ["groq"])])
def test_provider_settings(env, providers):
    settings = load_settings(KEYS | env)
    for agent in ("orchestrator", "rules", "analytics", "insights", "validation"):
        assert [p for p, _ in settings.routes(agent)] == providers


def test_default_model_is_the_evaluated_one():
    settings = load_settings(KEYS)
    assert {settings.routes(agent)[0] for agent in settings.models["gemini"]} == {("gemini", "gemini-3.5-flash-lite")}
    assert load_settings(KEYS | {"GEMINI_RULES_MODEL": "x"}).routes("rules") == [("gemini", "x")]


def test_unknown_fallback_is_rejected():
    with pytest.raises(ConfigError):
        load_settings(KEYS | {"LLM_FALLBACK": "other"})


def test_a_gemini_key_alone_answers_a_question(run):
    """Found in review: without LLM_PROVIDER, a missing Groq key used to stop every run."""
    defaults = load_settings({k: v for k, v in KEYS.items() if k.startswith("GEMINI")})
    update = {name: getattr(defaults, name) for name in ("primary_provider", "fallback_provider", "groq", "gemini", "models")}
    out = run(MARGIN_Q, settings_update=update, transports={"gemini": Script(simple_margin())})
    assert out.result["decision"] == "answered"
    assert out.runs[0]["models_used"] == ["gemini/gemini-3.5-flash-lite"] and out.runs[0]["providers_down"] == []
