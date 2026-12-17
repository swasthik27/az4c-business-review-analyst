"""The command line, run as a separate process. A closed local port stands in for the model service."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import jsonschema
import pytest

from app.checks import load_schema
from app.config import CODE_DIR, REPO_DIR


@pytest.fixture
def cli(tmp_path):
    """Runs `python -m app` from a copy of the code, so that the project's own outputs are untouched."""
    root = tmp_path / "repo"
    shutil.copytree(CODE_DIR / "app", root / "code" / "app", ignore=shutil.ignore_patterns("__pycache__"))
    for folder in ("schema", "data", "docs"):
        shutil.copytree(REPO_DIR / folder, root / folder)

    def run(*args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith(("GROQ", "GEMINI", "LLM", "DATA_DIR"))}
        done = subprocess.run(
            [sys.executable, "-m", "app", *args], cwd=root / "code", capture_output=True, text=True, timeout=120,
            env=base | {"DATA_DIR": str(REPO_DIR), "GEMINI_API_KEY": "test", "GEMINI_BASE_URL": "http://127.0.0.1:9"} | env)
        return done, root

    case = tmp_path / "case.json"
    case.write_text(json.dumps({"case_id": "CLI-1", "input": {"question": "Net revenue in July 2026?"}}), "utf-8")
    run.case, run.out = case, tmp_path / "new" / "out.json"
    return run


@pytest.mark.parametrize("env, stage", [
    ({}, "agents"), ({"GEMINI_API_KEY": ""}, "agents"), ({"LLM_PROVIDER": "other"}, "settings"),
    ({"DATA_DIR": "no-such-folder"}, "settings")])
def test_run_writes_a_valid_result_even_when_it_cannot_work(cli, env, stage):
    done, root = cli("run", "--case", str(cli.case), "--out", str(cli.out), "--auto-approve", **env)
    assert done.returncode == 0, done.stderr
    result = json.loads(cli.out.read_text("utf-8"))
    jsonschema.validate(result, load_schema(REPO_DIR))
    assert result["needs_human"] is True and "technical failure" in result["answer"]
    log = (root / "mock_system/audit/run_log.jsonl").read_text("utf-8")
    failure = json.loads(log)["technical_failure"]
    assert failure["stage"] == stage and "groq" not in failure["detail"].lower().replace("'groq' or 'gemini'", "")


def test_approve_says_it_is_not_built(cli):
    done, _ = cli("approve", "run-1", "--action", "approve")
    assert done.returncode != 0 and "not implemented" in done.stderr
