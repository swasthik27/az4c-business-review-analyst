"""What the specialist agents have in common."""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from app.errors import AmbiguousQuestionError, AppError, DataNotAvailableError
from app.llm import Message, ModelClient
from app.tools.toolbox import Toolbox

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"


@cache
def instructions(*names: str) -> str:
    return "\n".join((PROMPTS / f"{name}.md").read_text(encoding="utf-8").strip() for name in names)


def as_data(**parts: Any) -> str:
    """Input for a model as JSON, so text inside it cannot pass for a message or a tag."""
    return json.dumps({k: v for k, v in parts.items() if v not in (None, [], {}, "")}, ensure_ascii=False, default=str)


class Gap(Exception):
    """An agent found that the question cannot be answered as asked."""

    def __init__(self, agent: str, error: AppError) -> None:
        super().__init__(str(error))
        self.agent = agent
        self.reason_code = error.reason_code or DataNotAvailableError.reason_code
        self.unclear = isinstance(error, AmbiguousQuestionError)


class Agent:
    name: str
    model_role: str

    def __init__(self, llm: ModelClient, toolbox: Toolbox) -> None:
        self._llm = llm
        self._toolbox = toolbox

    def _start(self, *prompts: str, **data: Any) -> list[Message]:
        return [
            {"role": "system", "content": instructions(*prompts)},
            {"role": "user", "content": as_data(**data)},
        ]

    def _ask(self, purpose: str, messages: list[Message], reply_type):
        self._toolbox.note_agent(self.name)
        reply = self._llm.ask(self.model_role, purpose, messages, reply_type)
        messages.append({"role": "assistant", "content": reply.model_dump_json()})
        return reply
