"""Event log of one run: plans, model calls, tool calls, checks and the outcome.

Events are written as they happen, so a run that stops early still leaves a
record. Configured keys, and text shaped like a key, are removed first.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.trace import utc_now

_KEY_SHAPES = re.compile(
    r"gsk_[A-Za-z0-9]{8,}|AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9_\-]{16,}|(?i:bearer\s+)[A-Za-z0-9._\-]{12,}")


class RunLog:
    def __init__(self, path: Path, trace_id: str, case_id: str, secrets: Iterable[str] = ()) -> None:
        self.path = path
        self.trace_id = trace_id
        self.case_id = case_id
        self._secrets = [s for s in secrets if s]
        self.events: list[dict[str, Any]] = []
        path.parent.mkdir(parents=True, exist_ok=True)

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in self._secrets:
                value = value.replace(secret, "[removed]")
            return _KEY_SHAPES.sub("[removed]", value)
        if isinstance(value, dict):
            return {key: self.clean(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.clean(item) for item in value]
        return value

    def add(self, event: str, **data: Any) -> None:
        record = self.clean(
            {"time": utc_now(), "trace_id": self.trace_id, "case_id": self.case_id, "event": event, **data})
        self.events.append(record)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def of(self, event: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["event"] == event]
