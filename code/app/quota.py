"""Remembers which models have used up their daily quota.

The note is kept in a small file, so that a later run does not spend requests
on a model that is known to be exhausted.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_PAUSE_S = 900.0


def exhausted_until(provider: str, retry_after: float | None, now: datetime) -> datetime:
    """When to try again. Groq refills through the day; Gemini resets at midnight Pacific time."""
    if provider == "gemini":
        reset = now.replace(hour=8, minute=0, second=0, microsecond=0)  # 00:00 PST; an hour late during PDT
        return reset if reset > now else reset + timedelta(days=1)
    return now + timedelta(seconds=retry_after or DEFAULT_PAUSE_S)


class QuotaMemory:
    def __init__(self, path: Path) -> None:
        self._path = path

    def blocked_until(self, provider: str, model: str, now: datetime) -> datetime | None:
        try:
            until = datetime.fromisoformat(self._read()[f"{provider}/{model}"])
        except (KeyError, TypeError, ValueError):
            return None
        return until if until > now else None

    def block(self, provider: str, model: str, until: datetime) -> None:
        notes = self._read() | {f"{provider}/{model}": until.isoformat()}
        temporary = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(notes, indent=2), encoding="utf-8")
            os.replace(temporary, self._path)
        except OSError:
            pass  # the run still knows; only later runs lose the hint

    def _read(self) -> dict[str, str]:
        try:
            notes = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return notes if isinstance(notes, dict) else {}
