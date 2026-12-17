"""The custom evaluation cases: format, independence, and agreement with the metric engine.

Expected answers come from tests/independent_answers.py, which reads the CSV
files and does not use the application.
"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from decimal import Decimal

import pytest

from app.config import CODE_DIR, REPO_DIR
from app.contracts import ComparisonRequest, Filters, MetricRequest
from app.question import read_question

TESTS = CODE_DIR / "tests"
CASES = sorted((TESTS / "cases").glob("*.json"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_ten_cases_in_the_sample_format():
    assert len(CASES) == 10
    for path in CASES:
        case, expected = load(path), load(TESTS / "expected" / path.name)
        assert case.keys() == load(REPO_DIR / "samples/UC2-S01.json").keys()
        assert expected.keys() == load(REPO_DIR / "samples/expected/UC2-S01.json").keys()
        assert case["case_id"] == expected["case_id"] == path.stem


def test_expected_answers_match_the_independent_calculation():
    script = TESTS / "independent_answers.py"
    imports = {n.name for node in ast.walk(ast.parse(script.read_text("utf-8"))) if isinstance(node, ast.Import)
               for n in node.names}
    imports |= {node.module for node in ast.walk(ast.parse(script.read_text("utf-8")))
                if isinstance(node, ast.ImportFrom)}
    assert not any(name.split(".")[0] == "app" for name in imports)
    done = subprocess.run([sys.executable, "-I", str(script)], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout


def test_no_case_text_or_answer_is_in_the_application():
    code = "\n".join(p.read_text("utf-8") for p in (CODE_DIR / "app").rglob("*") if p.suffix in (".py", ".md"))
    for path in CASES:
        assert load(path)["input"]["question"] not in code
        for number in load(TESTS / "expected" / path.name)["key_numbers"]:
            assert f"{number['value']:.2f}" not in code


@pytest.mark.parametrize("case_id, request_", [
    ("UC2-C01", MetricRequest(metric="gross_sales", period="June 2026")),
    ("UC2-C02", MetricRequest(metric="contribution_margin", period="August 2026", filters=Filters(region=("R3",)))),
    ("UC2-C03", MetricRequest(metric="revenue_vs_target", period="September 2026", filters=Filters(region=("R4",)))),
    ("UC2-C04", MetricRequest(metric="promotion_cost", period="September 2026", filters=Filters(promotion=("PR-11",)))),
    ("UC2-C05", ComparisonRequest(metric="gross_margin_pct", period="September 2026", filters=Filters(region=("R2",)))),
    ("UC2-C06", ComparisonRequest(metric="net_revenue", period="Q2 FY27", baseline="Q1 FY27")),
    ("UC2-C10", MetricRequest(metric="net_revenue", period="August 2026", filters=Filters(category=("Snacks",))))])
def test_engine_agrees_with_the_independent_numbers(real, case_id, request_):
    if isinstance(request_, MetricRequest):
        values = [f.value for f in real.engine.compute(request_).rows[0].figures]
    else:
        result = real.engine.compare(request_)
        values = [result.current.value, result.previous.value, result.change.value]
    for number in load(TESTS / "expected" / f"{case_id}.json")["key_numbers"]:
        assert any(abs(v - Decimal(str(number["value"]))) <= Decimal("0.01") for v in values), number


def test_unheld_data_is_not_called_merely_unclear(real):
    signals = read_question("What was our marketing spend in Q2 FY27?", real.catalogue, []).signals()
    assert "not held" in signals["measure_problem"]
