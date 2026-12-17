"""The real transport class against a local HTTP server that imitates provider replies."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import SecretStr

from app.agents.contracts import AnalyticsTurn, InsightsRequest, Plan, RulesVerdict, ValidationReport
from app.config import ProviderSettings
from app.errors import ModelUnavailableError
from app.llm import OpenAITransport, PermanentFault, QuotaExhausted, RateLimited, TemporaryFault, UnusableReply, strict_schema
from app.runlog import RunLog

MESSAGES = [{"role": "user", "content": "hello"}]


@pytest.fixture
def server(settings):
    """serve(status, body, headers, delay) -> transport that talks to it."""
    started = []

    def serve(status=200, body=None, headers=None, delay=0.0, timeout=5.0, provider="groq"):
        requests = []
        release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["content-length"])
                requests.append((self.path, json.loads(self.rfile.read(length))))
                release.wait(delay)
                try:
                    self.send_response(status)
                    for k, v in (headers or {}).items():
                        self.send_header(k, v)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(body or {}).encode())
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        started.append((http, release))
        own = settings.model_copy(update={provider: ProviderSettings(
            api_key=SecretStr("test"), base_url=f"http://127.0.0.1:{http.server_port}")})
        transport = OpenAITransport(own, provider, timeout_s=timeout)
        transport.requests = requests
        return transport

    yield serve
    for http, release in started:
        release.set()
        http.shutdown()
        http.server_close()


def ask(transport):
    return transport("some-model", MESSAGES, "Plan", strict_schema(Plan))


def completion(text="{}", finish="stop"):
    return {"id": "x", "object": "chat.completion", "created": 1, "model": "some-model",
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}}


@pytest.mark.parametrize("provider, path", [
    ("groq", "/openai/v1/chat/completions"), ("gemini", "/v1beta/openai/chat/completions")])
def test_success(server, provider, path):
    transport = server(body=completion('{"a": 1}'), provider=provider)
    reply = ask(transport)
    assert (reply.text, reply.prompt_tokens, reply.completion_tokens) == ('{"a": 1}', 7, 3)
    sent_path, sent = transport.requests[0]
    assert sent_path == path
    assert sent["response_format"]["json_schema"]["strict"] is True and sent["max_completion_tokens"] > 0


@pytest.mark.parametrize("status, code, error", [
    (401, "invalid_api_key", PermanentFault), (404, "model_not_found", PermanentFault),
    (500, None, TemporaryFault), (503, None, TemporaryFault),
    (400, "json_validate_failed", UnusableReply), (400, "output_parse_failed", UnusableReply)])
def test_error_kinds(server, status, code, error):
    transport = server(status, {"error": {"message": "account detail org_123", "code": code}})
    with pytest.raises(error) as caught:
        ask(transport)
    assert "org_123" not in str(caught.value)
    assert len(transport.requests) == 1, "the SDK must not retry by itself: every attempt has to be logged"


def test_rate_limit_carries_the_wait(server):
    with pytest.raises(RateLimited) as caught:
        ask(server(429, {"error": {"message": "slow down"}}, {"retry-after": "12"}))
    assert caught.value.retry_after == 12.0


GEMINI_429 = {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}


@pytest.mark.parametrize("provider, body, headers, error, wait", [
    ("groq", {"error": {"message": "Limit reached on requests per day (RPD): Limit 100"}}, {"retry-after": "864"},
     QuotaExhausted, 864.0),
    ("groq", {"error": {"message": "Limit reached"}}, {"retry-after": "9", "x-ratelimit-remaining-requests": "0"},
     QuotaExhausted, 9.0),
    ("groq", {"error": {"message": "Limit reached on tokens per minute (TPM): Limit 8000"}},
     {"retry-after": "9", "x-ratelimit-remaining-requests": "40"}, RateLimited, 9.0),
    ("gemini", [{"error": {**GEMINI_429, "details": [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}], {}, QuotaExhausted, None),
    ("gemini", [{"error": {**GEMINI_429, "details": [
        {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
        {"retryDelay": "23s"}]}}], {}, RateLimited, 23.0),
    ("gemini", "not an error object", {}, RateLimited, None)])
def test_daily_quota_is_told_apart_from_a_short_limit(server, provider, body, headers, error, wait):
    with pytest.raises(error) as caught:
        ask(server(429, body, headers, provider=provider))
    assert caught.value.retry_after == wait


def test_requests_left_today_are_read(server):
    assert ask(server(body=completion(), headers={"x-ratelimit-remaining-requests": "42"})).daily_requests_left == 42


def test_timeout(server):
    with pytest.raises(TemporaryFault):
        ask(server(body=completion(), delay=3.0, timeout=0.3))


def test_missing_key_is_reported_without_a_call(settings):
    empty = settings.model_copy(update={"groq": ProviderSettings(api_key=SecretStr(""), base_url="")})
    with pytest.raises(ModelUnavailableError, match="GROQ_API_KEY"):
        OpenAITransport(empty, "groq")


@pytest.mark.parametrize("contract", [Plan, RulesVerdict, AnalyticsTurn, InsightsRequest, ValidationReport])
def test_schemas_are_strict(contract):
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(strict_schema(contract))


def test_log_removes_configured_keys_of_any_shape(tmp_path):
    log = RunLog(tmp_path / "log.jsonl", "t", "c", ["plain-secret", ""])
    log.add("x", nested={"list": ["has plain-secret inside"]}, shaped="gsk_abcdefgh12345")
    text = log.path.read_text("utf-8")
    assert "plain-secret" not in text and "gsk_abc" not in text and text.count("[removed]") == 2
