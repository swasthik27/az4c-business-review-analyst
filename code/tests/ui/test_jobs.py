"""Starting runs: safe identifiers, one at a time, and an end state for every run."""
from __future__ import annotations

import json
import threading

import pytest

from app.paths import safe_identifier
from app.runner import MAX_QUESTION_LENGTH
from dashboard.jobs import AnalysisRunner, new_case_id, question_problem


def test_case_ids_are_safe_and_unique():
    ids = {new_case_id() for _ in range(500)}
    assert len(ids) == 500 and all(safe_identifier(i) == i for i in ids)


@pytest.mark.parametrize("question, accepted", [
    ("Net revenue in July 2026?", True), ("", False), ("  \n ", False), ("x" * MAX_QUESTION_LENGTH, True),
    ("x" * (MAX_QUESTION_LENGTH + 1), False)])
def test_question_check(question, accepted, tmp_path, ui_settings):
    assert (question_problem(question) is None) is accepted
    if not accepted:
        with pytest.raises(ValueError):
            AnalysisRunner(lambda *a, **k: pytest.fail("must not run"), tmp_path).start(question, ui_settings)


def test_only_one_run_at_a_time_even_with_many_clicks(tmp_path, ui_settings):
    gate, calls = threading.Event(), []

    def run(case, settings):
        calls.append(case["case_id"])
        gate.wait(10)
        return {"case_id": case["case_id"], "trace_id": "t"}

    runner, jobs = AnalysisRunner(run, tmp_path), []
    clicks = [threading.Thread(target=lambda: jobs.append(runner.start("Q?", ui_settings))) for _ in range(20)]
    [c.start() for c in clicks]
    [c.join() for c in clicks]
    started = [j for j in jobs if j]
    assert len(started) == 1 and runner.busy
    gate.set()
    assert started[0].finished.wait(10) and len(calls) == 1 and not runner.busy
    assert json.loads((tmp_path / f"{calls[0]}.json").read_text("utf-8"))["case_id"] == calls[0]
    assert runner.start("Q?", ui_settings).finished.wait(10) and len(set(calls)) == 2


def test_unexpected_error_ends_the_run_without_its_text(tmp_path, ui_settings):
    def run(case, settings):
        raise RuntimeError("secret detail")

    job = AnalysisRunner(run, tmp_path).start("Q?", ui_settings)
    assert job.finished.wait(10)
    assert (job.result, job.error) == (None, "RuntimeError")
