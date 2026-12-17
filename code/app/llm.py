"""Model client: one structured reply per call, with bounded retries.

Both providers are reached through their OpenAI-compatible endpoints. Every
attempt, successful or not, is logged and counts against the run's budget.

If a model's daily quota is used up, or it stays unavailable after its retries,
the agent's model at the fallback provider takes over for the rest of the run.
A rejected key or model name is not covered up this way: it ends the run.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, TypeVar

import openai
from pydantic import BaseModel, ValidationError

from app.config import Provider, Settings
from app.errors import ModelBudgetError, ModelOutputError, ModelUnavailableError
from app.quota import QuotaMemory, exhausted_until
from app.runlog import RunLog

Message = dict[str, str]
Reply = TypeVar("Reply", bound=BaseModel)

REQUEST_TIMEOUT_S = 45.0
MAX_OUTPUT_TOKENS = 2000
MAX_RETRIES = 3  # after a rate limit, timeout or server fault
MAX_REPAIRS = 2  # after a reply that breaks its contract
MAX_WAIT_S = 65.0  # one wait
MAX_TOTAL_WAIT_S = 180.0
MAX_RUN_S = 600.0
MAX_CALLS_PER_RUN = 20  # every attempt counts, including rate-limited ones

_API_PATHS = {"groq": "/openai/v1", "gemini": "/v1beta/openai/"}


class RateLimited(Exception):
    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class QuotaExhausted(Exception):
    """The daily allowance is used up, so retrying now cannot help."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TemporaryFault(Exception):
    """Timeout, connection problem or server error."""


class PermanentFault(Exception):
    """A request the provider will not accept, such as a bad key or model name."""


class UnusableReply(Exception):
    """The provider reported that the model could not produce valid JSON."""


@dataclass(frozen=True)
class RawReply:
    text: str
    finish_reason: str = "stop"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    daily_requests_left: int | None = None


class Transport(Protocol):
    def __call__(self, model: str, messages: list[Message], name: str, schema: dict[str, Any]) -> RawReply: ...


_DROPPED = {"title", "default", "description", "minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum",
            "pattern"}


def strict_schema(reply_type: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the strict form providers accept. Pydantic still enforces the dropped limits."""

    def tidy(node: Any, inside_properties: bool = False) -> Any:
        if isinstance(node, list):
            return [tidy(item) for item in node]
        if not isinstance(node, dict):
            return node
        out = {k: tidy(v, k in ("properties", "$defs")) for k, v in node.items() if inside_properties or k not in _DROPPED}
        if not inside_properties and node.get("type") == "object":
            out["additionalProperties"] = False
            out["required"] = list(node.get("properties", {}))
        return out

    return tidy(reply_type.model_json_schema())


class OpenAITransport:
    def __init__(self, settings: Settings, name: Provider, timeout_s: float = REQUEST_TIMEOUT_S) -> None:
        provider = settings.provider(name)
        if not provider.configured:
            raise ModelUnavailableError(f"{name.upper()}_API_KEY and {name.upper()}_BASE_URL must be set in code/.env.")
        self._client = openai.OpenAI(
            api_key=provider.api_key.get_secret_value(), base_url=provider.base_url + _API_PATHS[name],
            timeout=timeout_s, max_retries=0,
        )

    def __call__(self, model: str, messages: list[Message], name: str, schema: dict[str, Any]) -> RawReply:
        try:
            response = self._client.chat.completions.with_raw_response.create(
                model=model, messages=messages, temperature=0, reasoning_effort="low",
                max_completion_tokens=MAX_OUTPUT_TOKENS,
                response_format={"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
            )
        except openai.RateLimitError as exc:
            kind = QuotaExhausted if _is_daily(exc) else RateLimited
            raise kind(_describe(exc), _retry_after(exc)) from exc
        except (openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError) as exc:
            raise TemporaryFault(_describe(exc)) from exc
        except openai.APIStatusError as exc:
            if getattr(exc, "code", None) in ("json_validate_failed", "output_parse_failed"):
                raise UnusableReply("the reply was not valid JSON for the schema") from exc
            raise PermanentFault(_describe(exc)) from exc
        reply = response.parse()
        if not reply.choices:
            raise UnusableReply("the reply was empty")
        choice, usage = reply.choices[0], reply.usage
        return RawReply(
            text=choice.message.content or "", finish_reason=choice.finish_reason or "",
            prompt_tokens=usage.prompt_tokens if usage else 0, completion_tokens=usage.completion_tokens if usage else 0,
            daily_requests_left=_whole(response.headers.get("x-ratelimit-remaining-requests")),
        )


def _describe(exc: Exception) -> str:
    """Type and status only: provider messages can echo account details."""
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    return " ".join(str(part) for part in (type(exc).__name__, status, code) if part)


def _whole(text: str | None) -> int | None:
    return int(text) if text and text.isdigit() else None


def _error_details(exc: openai.APIStatusError) -> dict[str, Any]:
    """The provider's error object. Gemini wraps it in a list, which the SDK does not unpack."""
    try:
        body = exc.response.json()
        body = body[0] if isinstance(body, list) else body
        return dict(body["error"])
    except (ValueError, KeyError, IndexError, TypeError):
        return {}


def _is_daily(exc: openai.APIStatusError) -> bool:
    if exc.response.headers.get("x-ratelimit-remaining-requests") == "0":
        return True  # Groq: this header always counts requests per day
    return bool(re.search(r"per ?day|\b(?:RPD|TPD)\b", str(_error_details(exc)), re.IGNORECASE))


def _retry_after(exc: openai.APIStatusError) -> float | None:
    """The wait the provider asks for: a header at Groq, a RetryInfo entry at Gemini."""
    waits = [exc.response.headers.get("retry-after")]
    details = _error_details(exc).get("details")
    waits += [d.get("retryDelay") for d in details or [] if isinstance(d, dict)]
    for wait in waits:
        if wait and re.fullmatch(r"\d+(?:\.\d+)?s?", str(wait)):
            return float(str(wait).rstrip("s"))
    return None


class _RouteDown(Exception):
    """This provider cannot serve the request now."""


class ModelClient:
    def __init__(
        self, settings: Settings, log: RunLog, transports: dict[str, Transport] | None = None,
        max_calls: int = MAX_CALLS_PER_RUN, sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._log = log
        self._transports = dict(transports or {})
        self._max_calls = max_calls
        self._sleep = sleep
        self._quota = QuotaMemory(settings.quota_file)
        self._down: dict[tuple[str, str], str] = {}
        self._waited = 0.0
        self._started = time.monotonic()
        self.calls = 0

    def ask(self, agent: str, purpose: str, messages: list[Message], reply_type: type[Reply]) -> Reply:
        reasons = []
        for provider, model in self._settings.routes(agent):
            try:
                return self._ask_route(provider, model, agent, purpose, list(messages), reply_type)
            except _RouteDown as exc:
                if (provider, model) not in self._down:
                    self._down[provider, model] = str(exc)
                    self._log.add("provider_down", agent=agent, provider=provider, model=model, reason=str(exc))
                reasons.append(f"{provider}: {exc}")
        raise ModelUnavailableError(f"No model service is available ({'; '.join(reasons)}).")

    def _ask_route(
        self, provider: Provider, model: str, agent: str, purpose: str, messages: list[Message], reply_type: type[Reply],
    ) -> Reply:
        if (provider, model) in self._down:
            raise _RouteDown(self._down[provider, model])
        if until := self._quota.blocked_until(provider, model, _now()):
            raise _RouteDown(f"daily quota used up; next attempt after {until:%Y-%m-%d %H:%M} UTC")
        if provider not in self._transports:
            self._transports[provider] = OpenAITransport(self._settings, provider)
        schema = strict_schema(reply_type)
        retries = repairs = attempt = 0
        while True:
            if self.calls >= self._max_calls:
                raise ModelBudgetError(f"The run reached its limit of {self._max_calls} model calls.")
            if time.monotonic() - self._started > MAX_RUN_S:
                raise ModelBudgetError(f"The run reached its time limit of {MAX_RUN_S:.0f} seconds.")
            self.calls += 1
            attempt += 1
            started = time.monotonic()
            raw: RawReply | None = None

            def log(status: str, detail: str = "") -> None:
                self._log.add(
                    "model_call", agent=agent, purpose=purpose, provider=provider, model=model,
                    call=self.calls, attempt=attempt, status=status, detail=detail,
                    duration_ms=round((time.monotonic() - started) * 1000),
                    prompt_tokens=raw.prompt_tokens if raw else 0, completion_tokens=raw.completion_tokens if raw else 0,
                    daily_requests_left=raw.daily_requests_left if raw else None,
                    messages=messages, reply=raw.text if raw else None,
                )

            try:
                raw = self._transports[provider](model, messages, reply_type.__name__, schema)
                if raw.finish_reason == "length":
                    raise UnusableReply("the reply was cut off at the token limit; be shorter")
                parsed = reply_type.model_validate_json(raw.text)
            except PermanentFault as exc:
                log("failed", str(exc))
                raise ModelUnavailableError(f"The model service refused the request: {exc}") from exc
            except QuotaExhausted as exc:
                log("quota_exhausted", str(exc))
                self._quota.block(provider, model, exhausted_until(provider, exc.retry_after, _now()))
                raise _RouteDown("daily quota used up") from exc
            except (RateLimited, TemporaryFault) as exc:
                limited = isinstance(exc, RateLimited)
                log("rate_limited" if limited else "failed", str(exc))
                wait = exc.retry_after if limited and exc.retry_after is not None else 3.0 * 3**retries
                if retries >= MAX_RETRIES or wait > MAX_WAIT_S or self._waited + wait > MAX_TOTAL_WAIT_S:
                    raise _RouteDown(str(exc)) from exc
                retries += 1
                self._waited += wait
                self._sleep(wait)
            except (ValidationError, UnusableReply) as exc:
                problem = _problem(exc)
                log("invalid_reply", problem)
                if repairs >= MAX_REPAIRS:
                    raise ModelOutputError(f"The {agent} model gave {repairs + 1} invalid replies.") from exc
                repairs += 1
                if raw and raw.text:
                    messages.append({"role": "assistant", "content": raw.text[:2000]})
                messages.append({"role": "user", "content": f"That reply was not accepted: {problem}. Reply again."})
            else:
                log("ok")
                return parsed


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _problem(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'reply'}: {e['msg']}" for e in exc.errors()[:4])
    return str(exc)
