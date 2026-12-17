"""Chooses specialists for a question, runs them, and gets their answer checked.

The model writes the plan; code checks it before anything runs. A plan is an
ordered list in which each specialist appears at most once, so it cannot
contain a cycle. Planning rounds, rework and model calls all have limits.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.base import Gap, as_data, instructions
from app.agents.business_insights import BusinessInsightsAgent
from app.agents.contracts import AnalyticsDraft, InsightsDraft, Plan, RulesVerdict
from app.agents.data_analytics import DataAnalyticsAgent
from app.agents.finance_rules import FinanceRulesAgent
from app.agents.validation import ValidationAgent
from app.checks import check_answer, check_refusal, disclose_disagreement, primary_change, refusal_text
from app.contracts import Figure, MetricResult
from app.errors import ModelOutputError, UnverifiedAnswerError
from app.llm import ModelClient
from app.question import QuestionFrame
from app.render import Rendered, render
from app.runlog import RunLog
from app.tools.catalogue import Catalogue
from app.tools.documents import Documents
from app.tools.toolbox import Toolbox

AGENTS = ("finance_rules", "data_analytics", "business_insights", "validation")
MAX_PLANS = 4
MAX_REWORKS = 2
REFUSAL_CODES = {
    "ambiguous": "AMBIGUOUS_QUESTION",
    "data_not_available": "DATA_NOT_AVAILABLE",
    "data_change_request": "WRITE_REQUEST_REFUSED",
}
REFUSAL_RULES = {
    "AMBIGUOUS_QUESTION": ("reporting_standards", "RS7", "finance_calendar"),
    "DATA_NOT_AVAILABLE": ("reporting_standards", "RS5"),
    "WRITE_REQUEST_REFUSED": ("reporting_standards", "RS6"),
}


@dataclass(frozen=True)
class Outcome:
    decision: str
    reason_code: str
    answer: str
    headline: Figure | None = None
    figures: tuple[Figure, ...] = ()
    citations: tuple[str, ...] = ()


class Replan(Exception):
    """The current plan cannot finish the work."""

    def __init__(self, finding: str, gap: Gap | None = None) -> None:
        super().__init__(finding)
        self.gap = gap


@dataclass
class _State:
    gap: Gap | None = None
    findings: list[str] = field(default_factory=list)
    plans: int = 0
    reworks: int = 0
    rules_said_clear: bool = False


def plan_problems(plan: Plan, frame: QuestionFrame, after_gap: bool, rules_done: bool) -> list[str]:
    """Reasons a plan may not run. An empty list means it may."""
    names = [s.agent for s in plan.steps]
    chosen = set(names)
    out = []
    if len(chosen) != len(names):
        out.append("Each specialist may appear only once.")
    if "validation" in chosen and names[-1] != "validation":
        out.append("validation must be the last step.")
    answering = chosen & {"data_analytics", "business_insights"}
    if (answering or plan.intent == "definition") and "validation" not in chosen:
        out.append("An answer needs validation as the last step.")
    required = {
        "calculation": {"data_analytics"},
        "explanation": {"data_analytics", "business_insights"},
        "commentary_check": {"business_insights"},
    }.get(plan.intent, {"finance_rules"})
    if missing := required - chosen:
        out.append(f"Intent {plan.intent} needs {', '.join(sorted(missing))}.")
    if plan.intent == "commentary_check" and "data_analytics" in chosen:
        out.append("business_insights tests a manager's note by itself; leave data_analytics out.")
    if plan.intent == "calculation" and "business_insights" in chosen:
        out.append("A plain calculation does not need business_insights.")
    if plan.intent in ("definition", "unclear", "data_not_held", "data_change_request") and answering:
        out.append(f"Intent {plan.intent} must not request figures.")
    if {"data_analytics", "business_insights"} <= chosen and names.index("data_analytics") > names.index(
            "business_insights"):
        out.append("data_analytics must come before business_insights.")
    causes = []
    if not rules_done:
        if after_gap:
            causes.append("a specialist found a gap")
        if plan.intent != "definition" and frame.period_error():
            causes.append("the period is not resolved")
        if plan.intent in ("calculation", "explanation") and frame.measure_error():
            causes.append("the measure is not resolved")
        if frame.unknown_breakdowns:
            causes.append("a breakdown is not stored")
        if frame.may_change_data:
            causes.append("the question may ask to change data")
    if causes and names[0] != "finance_rules":
        out.append(f"finance_rules must be the first step, because {' and '.join(causes)}.")
    return out


class Orchestrator:
    def __init__(
        self, llm: ModelClient, toolbox: Toolbox, catalogue: Catalogue, documents: Documents, log: RunLog,
    ) -> None:
        self._llm = llm
        self._box = toolbox
        self._frame = toolbox.frame
        self._catalogue = catalogue
        self._documents = documents
        self._log = log
        self._rules = FinanceRulesAgent(llm, toolbox)
        self._analytics = DataAnalyticsAgent(llm, toolbox)
        self._insights = BusinessInsightsAgent(llm, toolbox)
        self._validation = ValidationAgent(llm, toolbox)
        self._state = _State()

    def run(self) -> Outcome:
        while True:
            plan = self._plan()
            try:
                return self._execute(plan)
            except Replan as exc:
                self._log.add("replan", finding=str(exc))
                self._state.findings.append(str(exc))
                self._state.gap = exc.gap or self._state.gap

    # -- planning ------------------------------------------------------------

    def _plan(self) -> Plan:
        messages = [
            {"role": "system", "content": instructions("orchestrator")},
            {"role": "user", "content": as_data(
                question=self._frame.text, signals=self._frame.signals(), findings_so_far=self._state.findings)},
        ]
        while self._state.plans < MAX_PLANS:
            self._state.plans += 1
            plan = self._llm.ask("orchestrator", "plan", messages, Plan)
            problems = plan_problems(
                plan, self._frame, self._state.gap is not None, self._state.rules_said_clear)
            selected = [s.agent for s in plan.steps]
            reasons = {s.agent: s.reason for s in plan.skipped}
            self._log.add(
                "plan", accepted=not problems, problems=problems, intent=plan.intent,
                selected=[s.model_dump() for s in plan.steps],
                skipped=[{"agent": a, "reason": reasons.get(a, "no reason given")} for a in AGENTS if a not in selected],
            )
            if not problems:
                return plan
            messages.append({"role": "assistant", "content": plan.model_dump_json()})
            messages.append({"role": "user", "content": as_data(plan_not_accepted=problems, next="Correct the plan.")})
        raise ModelOutputError(f"No workable plan was made in {MAX_PLANS} attempts.")

    # -- execution -----------------------------------------------------------

    def _execute(self, plan: Plan) -> Outcome:
        steps = {s.agent: s for s in plan.steps}
        guidance = ""
        self._box.allow_supporting_metrics = plan.intent in ("explanation", "commentary_check")
        if step := steps.get("finance_rules"):
            verdict = self._consult_rules(step.task, plan.intent)
            if verdict.status == "definition":
                return self._finish("finance_rules", verdict.answer, None, plan)
            if verdict.status != "clear":
                cancelled = [s.agent for s in plan.steps if s.agent != "finance_rules"]
                if cancelled:
                    self._log.add("steps_cancelled", agents=cancelled, reason=f"finance_rules: {verdict.status}")
                return self._refuse(REFUSAL_CODES[verdict.status], verdict)
            self._state.rules_said_clear = True
            guidance = "The Finance Rules Agent confirmed that the question can be answered."
            if not steps.keys() & {"data_analytics", "business_insights"}:
                raise Replan("finance_rules found that the question can be answered; choose the specialists to do it.")

        if step := steps.get("data_analytics"):
            self._box.evidence.primary = None
            try:
                draft = self._analytics.run(step.task, guidance, [], explain="business_insights" in steps)
            except Gap as gap:
                self._log.add("gap", agent=gap.agent, reason_code=gap.reason_code, detail=str(gap))
                if "finance_rules" in steps or self._state.rules_said_clear:
                    return self._refuse(gap.reason_code, None, str(gap))
                raise Replan(f"data_analytics cannot answer as asked: {gap}", gap) from gap
            if draft:
                return self._finish("data_analytics", draft.answer, draft.headline_figure, plan)
        draft = self._insights.run(steps["business_insights"].task)
        return self._finish("business_insights", disclose_disagreement(draft), None, plan, draft)

    def _consult_rules(self, task: str, intent: str) -> RulesVerdict:
        """Ask the rules agent, and send its verdict back once if the facts contradict it."""
        measure_error = None if self._frame.about_note else self._frame.measure_error()
        facts = [str(e) for e in (self._frame.period_error(), measure_error, self._state.gap) if e is not None]
        titles = self._documents.section_titles()
        verdict = self._rules.run(task, titles, facts, [])
        problems = check_refusal(verdict, intent, self._frame, self._state.gap, self._catalogue)
        if problems and self._state.reworks < MAX_REWORKS:
            self._rework("finance_rules", problems)
            verdict = self._rules.run(task, titles, facts, problems)
        if verdict.status == "definition" and intent != "definition":
            verdict = verdict.model_copy(update={"status": "clear", "answer": ""})
            self._log.add("verdict_overruled", agent="finance_rules", status="clear")
        forced = self._state.gap.reason_code if self._state.gap else None
        error = self._frame.period_error()
        if verdict.status == "clear" and (forced or error):
            # The calendar and the engine decide this, not the model.
            code = forced or error.reason_code
            status = "ambiguous" if code == "AMBIGUOUS_QUESTION" else "data_not_available"
            verdict = verdict.model_copy(update={"status": status, "answer": str(self._state.gap or error)})
            self._log.add("verdict_overruled", agent="finance_rules", status=status)
        return verdict

    def _refuse(self, code: str, verdict: RulesVerdict | None, note: str = "") -> Outcome:
        error = self._state.gap or self._frame.period_error()
        if code != "WRITE_REQUEST_REFUSED" and error is not None and not (verdict and verdict.missing_data):
            code = error.reason_code
        text = verdict.answer if verdict else note
        rendered = render(text, self._box.evidence, self._box, self._allowed_text())
        if rendered.problems or not rendered.text:
            self._log.add("wording_replaced", agent="finance_rules", problems=rendered.problems)
            answer = refusal_text(code, str(error or note), verdict)
        else:
            answer = rendered.text
        evidence = self._box.evidence
        citations = dict.fromkeys((*REFUSAL_RULES[code], *evidence.documents, *evidence.definitions))
        return Outcome("cannot_answer", code, answer, citations=tuple(citations))

    # -- checking ------------------------------------------------------------

    def _finish(
        self, author: str, draft: str, headline: str | None, plan: Plan, insights: InsightsDraft | None = None,
    ) -> Outcome:
        evidence = self._box.evidence
        names = [n for ids in self._frame.mentions.values() for i in ids if (n := self._box.display_name(i))]
        while True:
            rendered = render(draft, evidence, self._box, self._allowed_text())
            change = primary_change(evidence)
            if author == "business_insights" or (author == "data_analytics" and not isinstance(
                    evidence.primary, MetricResult)):
                headline = evidence.alias(change) if change else None
            problems = check_answer(rendered, author, headline, evidence, names)
            self._log.add("answer_check", author=author, passed=not problems, problems=problems)
            responsible = author
            if not problems:
                report = self._validation.run(rendered.text, author, rendered.used)
                self._log.add("validation", verdict=report.verdict, issues=[i.model_dump() for i in report.issues])
                if report.verdict == "pass":
                    return self._answered(rendered, headline)
                problems = [i.problem for i in report.issues] or ["The answer was rejected without a reason."]
                if author == "data_analytics" and not any(i.agent == "finance_rules" for i in report.issues):
                    responsible = "data_analytics"
            if self._state.reworks >= MAX_REWORKS:
                raise UnverifiedAnswerError(f"The answer still failed its checks after {MAX_REWORKS} corrections.")
            self._rework(responsible, problems)
            if author == "data_analytics":
                fixed: AnalyticsDraft = self._analytics.redraft(draft, problems)
                draft, headline = fixed.answer, fixed.headline_figure
            elif author == "business_insights":
                task = next(s.task for s in plan.steps if s.agent == author)
                fixed_draft = self._insights.redraft(task, draft, problems)
                # A disagreement found earlier must still be disclosed.
                insights = fixed_draft.model_copy(update={
                    "disagreements": fixed_draft.disagreements or insights.disagreements})
                draft = disclose_disagreement(insights)
            else:
                task = next(s.task for s in plan.steps if s.agent == author)
                verdict = self._rules.run(task, self._documents.section_titles(), [], problems)
                if verdict.status != "definition":
                    raise UnverifiedAnswerError("The definition could not be confirmed.")
                draft = verdict.answer

    def _rework(self, agent: str, problems: list[str]) -> None:
        self._state.reworks += 1
        self._log.add("rework", agent=agent, number=self._state.reworks, problems=problems)

    def _answered(self, rendered: Rendered, headline: str | None) -> Outcome:
        evidence = self._box.evidence
        used = tuple(evidence.figures[a] for a in rendered.used)
        citations = dict.fromkeys((*evidence.tables, *evidence.documents, *evidence.definitions))
        return Outcome(
            "answered", "ANSWERED", rendered.text, headline=evidence.figures[headline] if headline else None,
            figures=used, citations=tuple(citations))

    def _allowed_text(self) -> list[str]:
        """Text whose numbers an answer may repeat: the question, dates and policy wording."""
        out = [self._frame.text, *self._box.evidence.policy_text.values(), *self._frame.notes]
        for period in (*self._frame.periods, *self._box.allowed_periods()):
            out += [period.label, str(period.start.day), str(period.end.day), str(period.start.year),
                    str(period.end.year)]
        out += [str(e) for e in (self._frame.period_error(), self._frame.measure_error(), self._state.gap) if e]
        out += self._box.evidence.documents
        return out
