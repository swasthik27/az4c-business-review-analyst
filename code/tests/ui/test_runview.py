"""Reading recorded runs. Most tests use the recorded evaluation runs."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.config import load_settings
from dashboard.charts import build_charts
from dashboard.runview import (
    EVALUATION_DIR, Fig, answer_figures, list_reports, load_run, metric_name, plain, plan_steps, read_report, read_trace,
    recorded_figures, report_queries, run_facts, safe_report, sort_citations,
)

CASES = sorted(p.stem for p in (EVALUATION_DIR / "results").glob("*.json"))


def recorded(case_id):
    result = json.loads((EVALUATION_DIR / "results" / f"{case_id}.json").read_text("utf-8"))
    return result, read_trace(EVALUATION_DIR / "traces" / f"{case_id}.jsonl")


def fig(metric, value, unit, period="July 2026", **scope):
    return Fig(metric, metric, period, {k: (v,) for k, v in scope.items()}, Decimal(str(value)), unit)


# -- figures and units -------------------------------------------------------

@pytest.mark.parametrize("case_id", CASES)
def test_every_figure_of_every_recorded_run_has_its_unit(case_id):
    result, trace = recorded(case_id)
    figures = answer_figures(result, recorded_figures(trace.evidence))
    assert {f.key: float(f.value) for f in figures} == result["figures"]
    assert all(f.unit for f in figures)
    for f in figures:
        is_points = "gross_margin" in f.metric and ("_change" in f.metric or "_effect_" in f.metric)
        assert (f.unit == "percentage_points") is is_points, f.metric
        assert f.text in result["answer"].replace("percentage points", "pp") or f.value < 0 or f.unit != "INR"


@pytest.mark.parametrize("unit, value, text", [
    ("INR", "1234567.8", "₹12,34,567.80"), ("INR", "-5", "-₹5.00"), ("percent", "34.67", "34.67%"),
    ("percentage_points", "-14.42", "-14.42 pp"), ("count", "8785", "8,785"), (None, "5", "5.00")])
def test_units_look_different(unit, value, text):
    assert fig("x", value, unit).text == text


def test_value_comes_from_the_result_and_an_unknown_unit_is_not_guessed():
    known = fig("net_revenue", 10, "INR")
    [same] = answer_figures({"figures": {"net_revenue": 10.0}}, [known])
    [other] = answer_figures({"figures": {"net_revenue": 11.0}}, [known])
    assert same.unit == "INR" and (other.value, other.unit) == (Decimal("11.0"), None)


@pytest.mark.parametrize("metric, name", [
    ("gross_margin_pct", "Gross margin %"), ("gross_margin_pct_change", "Gross margin % change"),
    ("net_revenue_change_pct", "Net revenue change, %"), ("gross_margin_effect_damaged_returns", "Damaged returns")])
def test_metric_names(metric, name):
    assert metric_name(metric) == name


# -- charts ------------------------------------------------------------------

def bars(chart):
    return chart.spec["data"]["values"]


def test_margin_change_is_a_chain_from_one_level_to_the_other():
    _, trace = recorded("UC2-V01")
    figures = recorded_figures(trace.evidence)
    [chart] = build_charts(figures, {"R2": "South"})
    rows = bars(chart)
    assert "South" in chart.title and rows[0]["kind"] == rows[-1]["kind"] == "Level"
    for before, after in zip(rows[:-2], rows[1:-1]):
        assert after["start"] == pytest.approx(before["end"])
    assert rows[-2]["end"] == pytest.approx(rows[-1]["end"], abs=0.1)
    sizes = [abs(r["end"] - r["start"]) for r in rows[1:-1]]
    assert sizes == sorted(sizes, reverse=True)
    assert all(r["text"].endswith(" pp") for r in rows[1:-1]) and rows[0]["text"].endswith("%")
    assert "unit cost" in chart.note and len(chart.table) == 2 + sum("_effect_" in f.metric for f in figures)


def test_target_and_period_comparisons():
    [target] = build_charts(recorded_figures(recorded("UC2-C03")[1].evidence), {"R4": "West"})
    assert [r["label"] for r in bars(target)] == ["Actual", "Target"] and "West" in target.title
    [periods] = build_charts(recorded_figures(recorded("UC2-C06")[1].evidence), {})
    assert [r["label"] for r in bars(periods)] == ["Q1 FY27", "Q2 FY27"]


def test_ranking_keeps_the_returned_order_and_one_measure():
    figures = [f for i, region in enumerate("CAB") for f in (
        fig("gross_margin_pct", 30 - i, "percent", region=region), fig("net_revenue", 100 + i, "INR", region=region))]
    [chart] = build_charts(figures, {"A": "Alpha", "B": "Beta", "C": "Gamma"})
    assert [r["label"] for r in bars(chart)] == ["Gamma", "Alpha", "Beta"]
    assert all(r["text"].endswith("%") for r in bars(chart))


def test_ranking_names_the_shared_filter_once_and_limits_bars():
    figures = [fig("net_revenue", i, "INR", region="R2", product=f"P{i}") for i in range(20)]
    [chart] = build_charts(figures, {"R2": "South"})
    assert "South" in chart.title and bars(chart)[0]["label"] == "P0"
    assert len(bars(chart)) == 15 and len(chart.table) == 20 and "15 of 20" in chart.note


def test_contributions_show_direction():
    figures = [fig("net_revenue_contribution", v, "INR", period="B vs A", region=r) for r, v in (("N", 5), ("S", -3))]
    [chart] = build_charts(figures, {})
    assert [(r["kind"], r["text"]) for r in bars(chart)] == [("Raises", "+₹5.00"), ("Lowers", "-₹3.00")]


@pytest.mark.parametrize("case_id", ["UC2-S01", "UC2-S05", "UC2-V03"])
def test_no_chart_without_a_comparison(case_id):
    assert build_charts(recorded_figures(recorded(case_id)[1].evidence), {}) == []


# -- plan, facts and sources -------------------------------------------------

def test_plan_shows_what_really_ran():
    _, trace = recorded("UC2-V01")
    steps = plan_steps(trace)
    assert [s.agent for s in steps] == trace.last("run_finished")["specialists_run"]
    assert [s.order for s in steps] == [1, 2, 3] and {s.status for s in steps} == {"Completed"}
    facts, finish = run_facts(trace), trace.last("run_finished")
    assert (facts["calls"], facts["failed"], facts["tokens"]) == (
        finish["model_calls"], finish["failed_model_calls"], finish["tokens"])


def test_plan_of_a_run_in_progress(tmp_path):
    lines = (EVALUATION_DIR / "traces/UC2-V01.jsonl").read_text("utf-8").splitlines()
    cut = next(i for i, line in enumerate(lines) if '"agent": "business_insights"' in line and "agent_started" in line)
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(lines[:cut + 1]) + "\n" + lines[cut + 1][:40], "utf-8")  # last line half written
    assert [s.status for s in plan_steps(read_trace(path))] == ["Completed", "Running", "Waiting"]
    assert plan_steps(read_trace(tmp_path / "missing.jsonl")) == []


def test_sources_are_sorted():
    groups = sort_citations(["orders", "M5", "2026-09_south", "PR-11", "finance_calendar"], {"M5": "M5. Gross margin %"})
    assert groups == {"Definitions and standards": ["M5. Gross margin %"], "Data tables": ["orders"], "Business documents": [
        "Manager's note (South, 2026-09)", "Promotion brief PR-11", "Finance calendar"]}


# -- safety ------------------------------------------------------------------

def test_prompts_replies_and_keys_are_not_kept(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"event": "model_call", "agent": "rules", "status": "ok", "detail": "key-123",
                                "messages": ["prompt"], "reply": "text"}) + "\n", "utf-8")
    [event] = read_trace(path, ["key-123"]).events
    assert event == {"event": "model_call", "agent": "rules", "status": "ok", "detail": "[removed]"}


def test_text_is_shown_as_written():
    shown = plain("![x](http://a/b) **bold** <b> :red[c] $x$")
    assert all(f"\\{c}" in shown for c in "![]()*<>:$") and "![" not in shown
    assert "![" not in safe_report("![x](http://a)") and "](" not in safe_report("[x](http://a)")


def make_report(folder, case_id, trace_id, question="Q?", status="Not answered"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case_id}.md").write_text(
        f"# Business review: {case_id}\n\n**Status:** {status}  \n**Decision:** cannot_answer (X)  \n**Trace:** {trace_id}\n\n"
        f"## Question\n\n> {question}\n\n## Answer\n\n**Status:** Approved\n", "utf-8")


def test_reports_are_read_safely(ui_settings):
    folder = ui_settings.mock_system_dir / "report_store"
    make_report(folder, "A-1", "run-1")
    [report] = list_reports(ui_settings)
    assert (report.status, report.trace_id) == ("Not answered", "run-1"), "the answer cannot change the status"
    (ui_settings.mock_system_dir / "secret.md").write_text("x", "utf-8")
    assert read_report(ui_settings, "../secret") is None


def test_parts_of_another_run_are_not_mixed_in(ui_settings, tmp_path):
    make_report(ui_settings.mock_system_dir / "report_store", "UC2-V01", "run-other")
    view = load_run(ui_settings, "UC2-V01", tmp_path)
    assert view.result is None and view.trace.events == [] and view.outcome == "refused"
    result, _ = recorded("UC2-V01")
    assert load_run(ui_settings, "UC2-V01", tmp_path, result).report is None


def test_saved_queries_are_read_from_the_report():
    report = "## Queries behind the figures\n\nQ1 (read_lines):\n\n```sql\nSELECT 1\n```\n\nQ2 (x):\n\n```sql\nSELECT 2\n```\n"
    assert report_queries("# t\n" + report) == [("Q1 (read_lines)", "SELECT 1"), ("Q2 (x)", "SELECT 2")]
    assert report_queries(None) == []


def test_recorded_runs_open_from_the_repository_alone(tmp_path):
    settings = load_settings({}).model_copy(update={"trace_dir": tmp_path})
    found = {r.case_id: r for r in list_reports(settings)}
    for case_id in set(CASES) & set(found):
        view = load_run(settings, case_id, tmp_path)
        assert view.result and view.trace.events and view.outcome in ("answered", "refused")
