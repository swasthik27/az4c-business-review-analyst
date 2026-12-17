"""Optional dashboard for the Business Review Analyst. From code/:

    .venv/Scripts/python -m streamlit run streamlit_app.py

It starts runs through app.runner, the same entry point as the command line,
and shows what each run recorded. It contains no business rules.
"""
from __future__ import annotations

import json

import streamlit as st

import app.__main__  # noqa: F401  loads code/.env, as the command line does
from app.config import Settings, load_settings
from app.errors import AppError
from app.runner import MAX_QUESTION_LENGTH
from dashboard import runview
from dashboard.charts import build_charts
from dashboard.jobs import RESULTS_DIR, AnalysisRunner, Job, question_problem
from dashboard.runview import AGENTS, RunView, metric_name, plain

EXAMPLES = {
    "Single figure: a region's contribution margin": "What was East's contribution margin in July 2026?",
    "Target: how far a region was from its target": "How far was North from its revenue target in August 2026?",
    "Ranking: regions by revenue": "Rank the regions by net revenue in Q2 FY27.",
    "Comparison: two quarters": "How did the company's net revenue in Q2 FY27 compare with Q1 FY27?",
    "Explanation: why a margin changed": "Why did South's gross margin fall in September 2026?",
    "Manager's note: does it match the data?": "Does the Central manager's note for June 2026 agree with the sales data?",
    "Refusal: unclear period": "Why did West's net revenue change in July?",
    "Refusal: data that is not held": "What was gross margin by salesperson in August 2026?",
    "Refusal: request to change data": "Change East's revenue target for September 2026 to 70 lakh.",
}
OUTCOMES = {
    "answered": ("Answered", ":material/check_circle:", st.success),
    "refused": ("Not answered: the system declined this question", ":material/info:", st.info),
    "technical_failure": ("Technical failure: no answer was produced", ":material/error:", st.error),
}
STEP_ICONS = {"Completed": ":material/check_circle:", "Running": ":material/progress_activity:",
              "Failed": ":material/error:", "Waiting": ":material/schedule:", "Did not run": ":material/block:"}
LOCAL = ("localhost", "127.0.0.1", "::1")
STYLE = """<style>
.block-container {padding-top: 2.2rem; max-width: 1200px;}
[data-testid="stMetricValue"] {font-size: 1.45rem; font-variant-numeric: tabular-nums;}
[data-testid="stMetricLabel"] p {font-size: 0.85rem;}
</style>"""


@st.cache_resource
def shared_runner() -> AnalysisRunner:
    """One for the whole server, so that reruns, reloads and extra tabs share the same job."""
    return AnalysisRunner()


@st.cache_data(show_spinner=False)
def reference_names(_settings: Settings, data_dir: str) -> tuple[dict[str, str], dict[str, str]]:
    return runview.reference_names(_settings)


# -- question ----------------------------------------------------------------

def use_example() -> None:
    if st.session_state.example:
        st.session_state.question = EXAMPLES[st.session_state.example]


def run_analysis(settings: Settings) -> None:
    """Called once per click, never by a rerun."""
    question = st.session_state.get("question", "")
    if problem := question_problem(question):
        st.session_state.notice = problem
        return
    job = shared_runner().start(question, settings)
    if job is None:
        st.session_state.notice = "Another analysis is still running. Wait for it to finish."
        return
    st.session_state.job = job


def question_workspace(settings: Settings, ready: bool) -> None:
    st.subheader("Ask a question")
    st.selectbox("Example questions", list(EXAMPLES), index=None, key="example", on_change=use_example,
                 placeholder="Choose an example, or write your own question below")
    st.text_area("Business question", key="question", max_chars=MAX_QUESTION_LENGTH, height=90,
                 placeholder="Name a measure and a period, for example: net revenue in July 2026")
    left, right = st.columns([1, 3], vertical_alignment="center")
    left.button("Run Analysis", type="primary", icon=":material/play_arrow:", width="stretch", key="run",
                disabled=shared_runner().busy or not ready, on_click=run_analysis, args=(settings,))
    right.caption("Each run calls the model service several times and usually takes 10 to 60 seconds.")
    if notice := st.session_state.pop("notice", None):
        st.warning(notice, icon=":material/warning:")


# -- progress ----------------------------------------------------------------

@st.fragment(run_every=1.0)
def live_progress(job: Job, settings: Settings) -> None:
    """Follows the trace file that the run is writing."""
    if job.done:
        st.rerun()
    path = runview.find_live_trace(settings.trace_dir, job.case_id, job.started)
    trace = runview.read_trace(path, settings.secrets) if path else runview.Trace([], {})
    with st.container(border=True):
        st.markdown(f"**Analysis in progress** · {job.case_id}")
        st.caption(plain(job.question))
        steps = runview.plan_steps(trace)
        if not steps:
            st.markdown(":material/progress_activity: The orchestrator is planning")
        for step in steps:
            st.markdown(f"{STEP_ICONS[step.status]} {AGENTS.get(step.agent, plain(step.agent))}: {step.status.lower()}")
        facts = runview.run_facts(trace)
        failed = f", {facts['failed']} unsuccessful" if facts["failed"] else ""
        st.caption(f"Model calls so far: {facts['calls']}{failed}")


# -- one run -----------------------------------------------------------------

def show_run(view: RunView, names: dict[str, str], titles: dict[str, str], place: str) -> None:
    label, icon, box = OUTCOMES[view.outcome]
    if view.question:
        st.markdown(f"#### {plain(view.question)}")
    box(f"**{label}**", icon=icon)
    if view.result:
        st.markdown(plain(view.result["answer"]))
    else:
        st.info("The result file of this run is not available. The saved report is shown below.")
    if view.outcome == "answered":
        show_figures(view, names, place)
    plan, evidence, decision = st.tabs(["Execution plan", "Evidence and transparency", "Decision and report"])
    with plan:
        show_plan(view)
    with evidence:
        show_evidence(view, titles)
    with decision:
        show_decision(view, place)


def show_figures(view: RunView, names: dict[str, str], place: str) -> None:
    cards = [f for f in view.figures if "_effect_" not in f.metric and not f.metric.endswith("_contribution")]
    charts = build_charts(view.recorded, names)
    if not cards and not charts:
        st.caption("This answer contains no figures.")
    for start in range(0, min(len(cards), 8), 4):
        for column, figure in zip(st.columns(4), cards[start:start + 4]):
            with column.container(border=True, height="stretch"):
                st.metric(metric_name(figure.metric), figure.text)
                about = f"{figure.scope_text(names)} · {figure.period}" if figure.period else "Unit not recorded"
                st.caption(plain(about))
    if len(cards) > 8:
        with st.expander(f"All {len(cards)} figures"):
            st.dataframe([{"Measure": metric_name(f.metric), "Scope": f.scope_text(names), "Period": f.period,
                           "Value": f.text} for f in cards], hide_index=True)
    for number, chart in enumerate(charts):
        with st.container(border=True):
            st.markdown(f"**{plain(chart.title)}**")
            st.vega_lite_chart(chart.spec, width="stretch", theme=None, key=f"{place}-chart-{number}")
            if chart.note:
                st.caption(plain(chart.note))
            with st.expander("Show as a table"):
                st.dataframe(chart.table, hide_index=True)
    if cards and not charts:
        st.caption("No chart: the returned figures do not form a comparison, ranking or breakdown.")


def show_plan(view: RunView) -> None:
    steps = runview.plan_steps(view.trace)
    plans = view.trace.of("plan")
    if not steps:
        st.info("No accepted plan was recorded for this run.")
    else:
        accepted = [p for p in plans if p["accepted"]][-1]
        st.markdown(f"The orchestrator classed this question as **{plain(accepted['intent'].replace('_', ' '))}**.")
        for number, step in enumerate(steps, start=1):
            with st.container(border=True):
                time = f" · {step.seconds:.1f} s" if step.seconds is not None else ""
                st.markdown(f"**{number}. {AGENTS.get(step.agent, plain(step.agent))}** · "
                            f"{STEP_ICONS[step.status]} {step.status}{time}")
                st.markdown(f"Task: {plain(step.task)}")
                if step.reason:
                    st.caption(f"Why it was chosen: {plain(step.reason)}")
        if accepted["skipped"]:
            st.markdown("**Skipped specialists**")
            for item in accepted["skipped"]:
                st.markdown(f"- {AGENTS.get(item['agent'], plain(item['agent']))}: {plain(item['reason'])}")
    if len(plans) > 1:
        with st.expander(f"All {len(plans)} planning rounds"):
            for number, plan in enumerate(plans, start=1):
                chosen = " → ".join(AGENTS.get(s["agent"], plain(s["agent"])) for s in plan["selected"])
                st.markdown(f"{number}. {'Accepted' if plan['accepted'] else 'Sent back'}: {chosen}")
                for problem in plan["problems"]:
                    st.caption(plain(problem))


def show_evidence(view: RunView, titles: dict[str, str]) -> None:
    facts = runview.run_facts(view.trace)
    if view.trace.events:
        columns = st.columns(4)
        columns[0].metric("Elapsed time", f"{facts['seconds']:.1f} s")
        columns[1].metric("Model calls", facts["calls"])
        columns[2].metric("Unsuccessful calls", facts["failed"])
        columns[3].metric("Corrections", facts["corrections"])
        st.caption(plain(f"Models that answered: {', '.join(facts['models']) or 'none'}. Tokens: {facts['tokens']:,}."))
    else:
        st.info("The trace of this run is not available on this computer.")

    st.markdown("**Checks**")
    show_checks(view)

    citations = runview.sort_citations((view.result or {}).get("citations", []), titles)
    if citations:
        st.markdown("**Sources**")
        for name, items in citations.items():
            st.markdown(f"- {name}: {plain(', '.join(items))}")

    if claims := view.trace.evidence.get("tested_claims"):
        st.markdown("**Claims tested against the data**")
        st.dataframe([{"Claim": c["claim"].replace("_", " ").capitalize(), "Made in the manager's note":
                       "Yes" if c.get("made_in_note") else "No", "Result": c["verdict"].capitalize(),
                       "Basis": c["basis"]} for c in claims], hide_index=True)
    for source, text in (view.trace.evidence.get("untrusted_manager_notes") or {}).items():
        with st.expander(f"Manager's note {plain(source)} (opinion, not verified fact)"):
            st.text(text)
    if withheld := view.trace.of("untrusted_text"):
        st.warning(plain(f"Text that tries to instruct an AI system was found in {withheld[0]['source']}. "
                         "It was withheld from the models."), icon=":material/shield:")

    if retries := [c for c in view.trace.of("model_call") if c["status"] != "ok"]:
        with st.expander(f"Unsuccessful model calls ({len(retries)})"):
            st.dataframe([{"Time (UTC)": c["time"][11:19], "Agent": c["agent"].capitalize(), "Step": c["purpose"],
                           "Attempt": c["attempt"], "Status": c["status"].replace("_", " "), "Detail": c["detail"]}
                          for c in retries], hide_index=True)
    if tools := view.trace.of("tool_call"):
        with st.expander(f"Tool calls ({len(tools)})"):
            st.dataframe([{"Agent": AGENTS.get(t["agent"], t["agent"]), "Tool": t["tool"], "Status": t["status"]}
                          for t in tools], hide_index=True)
    if behind := runview.report_queries(view.report):
        with st.expander(f"SQL behind the figures ({len(behind)})"):
            for title, sql in behind:
                st.caption(plain(title))
                st.code(sql, language="sql", wrap_lines=True)
    if queries := (view.result or {}).get("queries"):
        with st.expander(f"Every query of this run, including data checks ({len(queries)})"):
            st.code(";\n\n".join(queries) + ";", language="sql", wrap_lines=True)


def show_checks(view: RunView) -> None:
    rows = []
    for e in view.trace.of("answer_check", "validation", "figures_verified"):
        if e["event"] == "answer_check":
            rows.append(("Wording and figures, checked by code", e["passed"], e["problems"]))
        elif e["event"] == "validation":
            rows.append(("Review by the Validation agent", e["verdict"] == "pass",
                         [i.get("problem", "") if isinstance(i, dict) else str(i) for i in e["issues"]]))
        else:
            rows.append((f"Figures calculated a second time ({e['checks']} checks)", not e["failed"],
                         [str(f.get("name", "")) for f in e["failed"]]))
    for name, passed, problems in rows:
        st.markdown(f"- {STEP_ICONS['Completed'] if passed else STEP_ICONS['Failed']} {name}: "
                    f"{'passed' if passed else 'not passed'}")
        for problem in filter(None, problems):
            st.caption(plain(problem))
    if not rows:
        st.caption("No answer checks were recorded. They run only when there is an answer to check.")


def show_decision(view: RunView, place: str) -> None:
    if view.result:
        rows = {"Decision": view.result["decision"], "Reason code": view.result["reason_code"],
                "Needs a person": "Yes" if view.result["needs_human"] else "No",
                "Case ID": view.case_id, "Trace ID": view.result["trace_id"]}
        st.table([{"Field": k, "Value": f"`{v}`"} for k, v in rows.items()], hide_index=True)
    if view.outcome == "technical_failure":
        st.caption("The result format has no code for a technical failure. The reason code above therefore does not mean "
                   "that business data is missing.")
    st.markdown(f"**Status of the saved report:** {plain(view.approval)}")
    if view.outcome == "answered":
        st.caption("The finance controller must approve this answer outside this application. An approval step is not "
                   "part of this version.")
    left, right = st.columns(2)
    if view.result:
        left.download_button(
            "Download result (JSON)", json.dumps(view.result, indent=2, ensure_ascii=False), f"{view.case_id}.json",
            "application/json", icon=":material/download:", on_click="ignore", width="stretch", key=f"{place}-json")
    if view.report:
        right.download_button(
            "Download report (Markdown)", view.report, f"{view.case_id}.md", "text/markdown",
            icon=":material/download:", on_click="ignore", width="stretch", key=f"{place}-report")
        with st.expander("Read the saved report"):
            st.markdown(runview.safe_report(view.report))


# -- page --------------------------------------------------------------------

def overview(settings: Settings, ready: bool) -> None:
    st.title("Business Review Analyst")
    st.markdown("Saffron Trail Foods · Use case UC2 · For the finance controller and the CFO")
    st.markdown("Ask one question about sales or margin. Specialist AI agents choose what to look up and explain the "
                "result. Code calculates every figure from the sales data, using finance's approved definitions.")
    routes = dict.fromkeys(route for agent in settings.models["gemini"] for route in settings.routes(agent))
    with st.sidebar:
        st.markdown("### Model service")
        for provider, model in routes:
            role = "Main" if provider == settings.primary_provider else "Fallback"
            st.markdown(f"**{role}:** {provider.capitalize()}  \n`{model}`")
        key = settings.provider(settings.primary_provider).configured
        st.markdown(":material/check_circle: Key is set" if key else ":material/error: Key is missing")
        st.markdown("### How it works")
        st.markdown("1. The orchestrator plans the work\n2. Specialists use read-only tools\n3. Code and a validation "
                    "agent check the answer\n4. The decision is saved as a report")
        st.caption("Questions and the data they need are sent to the model service. Do not enter personal or "
                   "confidential information.")
    if not ready:
        name = settings.primary_provider.upper()
        st.error(f"Set {name}_API_KEY and {name}_BASE_URL in code/.env, then restart the dashboard. "
                 "Saved reports can still be read.", icon=":material/key:")


def analysis_tab(settings: Settings, ready: bool, names: dict[str, str], titles: dict[str, str]) -> None:
    question_workspace(settings, ready)
    runner = shared_runner()
    job: Job | None = st.session_state.get("job")
    if job is None and runner.busy:
        job = st.session_state.job = runner.current  # a reloaded page picks up the run in progress
    if job is None:
        return
    st.divider()
    if not job.done:
        live_progress(job, settings)
    elif job.result is None:
        st.error(f"The analysis stopped with an unexpected error ({job.error}). No answer was produced.",
                 icon=":material/error:")
    else:
        show_run(runview.load_run(settings, job.case_id, RESULTS_DIR, job.result), names, titles, "run")


def saved_tab(settings: Settings, names: dict[str, str], titles: dict[str, str]) -> None:
    st.subheader("Saved reports")
    st.caption("Read-only. Opening a report makes no model calls.")
    reports = {r.case_id: r for r in runview.list_reports(settings)}
    if not reports:
        st.info("No reports have been saved yet.")
        return
    st.dataframe([{"Case": r.case_id, "Saved": f"{r.modified:%Y-%m-%d %H:%M}", "Status": r.status,
                   "Decision": r.decision} for r in reports.values()], hide_index=True, height=250)
    chosen = st.selectbox("Open a report", list(reports), index=None, key="saved", placeholder="Choose a case")
    if chosen in reports:
        st.divider()
        show_run(runview.load_run(settings, chosen, RESULTS_DIR), names, titles, "saved")


def main() -> None:
    st.set_page_config("Business Review Analyst", ":material/query_stats:", layout="wide")
    st.html(STYLE)
    if st.get_option("server.address") not in LOCAL:
        st.error("This dashboard has no login, so it only runs on this computer. Start it from the code/ folder without "
                 "changing server.address.", icon=":material/lock:")
        st.stop()
    try:
        settings = load_settings()
        names, titles = reference_names(settings, str(settings.data_dir))
    except AppError as exc:
        st.title("Business Review Analyst")
        st.error(f"The application is not set up correctly. {plain(str(exc))}", icon=":material/error:")
        st.stop()
    ready = settings.provider(settings.primary_provider).configured
    overview(settings, ready)
    analysis, saved = st.tabs(["Analysis", "Saved reports"])
    with analysis:
        analysis_tab(settings, ready, names, titles)
    with saved:
        saved_tab(settings, names, titles)


main()
