"""Runs one analysis at a time in the background, through the application's own runner.

Streamlit reruns the page on every interaction. The job lives outside the page,
so a rerun, a reload or a second browser tab never repeats a model call.
"""
from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import CODE_DIR, Settings
from app.paths import safe_identifier, safe_join
from app.runner import MAX_QUESTION_LENGTH, run_case

RESULTS_DIR = CODE_DIR / "out" / "ui"


def new_case_id() -> str:
    return safe_identifier(f"UI-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}")


def question_problem(question: str) -> str | None:
    if not question.strip():
        return "Enter a question first."
    if len(question.strip()) > MAX_QUESTION_LENGTH:
        return f"The question is too long. Use at most {MAX_QUESTION_LENGTH} characters."
    return None


@dataclass
class Job:
    case_id: str
    question: str
    started: datetime
    result: dict[str, Any] | None = None
    error: str | None = None
    """Type of an unexpected error. Its text is not kept, because it could hold anything."""
    finished: threading.Event = field(default_factory=threading.Event)

    @property
    def done(self) -> bool:
        return self.finished.is_set()


class AnalysisRunner:
    def __init__(self, run: Callable[..., dict[str, Any]] = run_case, results_dir: Path = RESULTS_DIR) -> None:
        self._run = run
        self._results_dir = results_dir
        self._lock = threading.Lock()
        self.current: Job | None = None

    @property
    def busy(self) -> bool:
        return self.current is not None and not self.current.done

    def start(self, question: str, settings: Settings) -> Job | None:
        """Start a run, or return None if one is still going."""
        if problem := question_problem(question):
            raise ValueError(problem)
        with self._lock:
            if self.busy:
                return None
            job = self.current = Job(new_case_id(), question.strip(), datetime.now(timezone.utc))
        threading.Thread(target=self._work, args=(job, settings), name=job.case_id, daemon=True).start()
        return job

    def _work(self, job: Job, settings: Settings) -> None:
        try:
            result = self._run({"case_id": job.case_id, "input": {"question": job.question}}, settings=settings)
            job.result = result
            path = safe_join(self._results_dir, f"{job.case_id}.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:  # the page must always get an end state
            job.error = type(exc).__name__
        finally:
            job.finished.set()
