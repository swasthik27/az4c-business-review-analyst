"""Data Analytics Agent: turns the question into checked requests to the financial engine."""
from __future__ import annotations

from app.agents.base import Agent, Gap, as_data, instructions
from app.agents.contracts import AnalyticsDraft, AnalyticsTurn
from app.contracts import ChangeBridge
from app.errors import (
    AmbiguousQuestionError, AppError, DataNotAvailableError, GroundingError, ModelOutputError, UnsupportedRequestError,
)
from app.finance.metrics import BRIDGED

MAX_TURNS = 3


class DataAnalyticsAgent(Agent):
    name = "data_analytics"
    model_role = "analytics"

    def run(self, task: str, guidance: str, feedback: list[str], explain: bool) -> AnalyticsDraft | None:
        """Gather figures. Returns a drafted answer, or None when another agent will write it."""
        frame = self._toolbox.frame
        messages = self._start(
            "shared", "data_analytics", question=frame.text, task=task, periods_in_question=[p.label for p in frame.periods],
            notes=frame.notes, guidance=guidance, fix_these_problems=feedback)
        results = self._gather(messages, explain)
        if explain:
            return None
        messages.append({"role": "user", "content": as_data(tool_results=results)})
        messages[0] = {"role": "system", "content": instructions("shared", "data_analytics_draft")}
        return self._ask("draft answer", messages, AnalyticsDraft)

    def redraft(self, answer: str, problems: list[str]) -> AnalyticsDraft:
        messages = self._start(
            "shared", "data_analytics_draft", question=self._toolbox.frame.text, figures=self._toolbox.show_all(),
            previous_answer=answer, fix_these_problems=problems)
        return self._ask("correct answer", messages, AnalyticsDraft)

    def _gather(self, messages: list, explain: bool) -> list[dict]:
        last_error: AppError | None = None
        for _ in range(MAX_TURNS):
            turn = self._ask("request figures", messages, AnalyticsTurn)
            if not turn.calls:
                # Prefer the engine's own reason over the model's wording.
                raise Gap(self.name, last_error if last_error and last_error.reason_code else UnsupportedRequestError(
                    turn.cannot_do or "The financial engine has no tool for this question."))
            results, problems = [], []
            for call in turn.calls:
                try:
                    results.append(self._toolbox.call(self.name, call))
                except AmbiguousQuestionError as exc:
                    raise Gap(self.name, exc) from exc
                except (GroundingError, DataNotAvailableError) as exc:
                    if self._toolbox.frame.period_error():
                        raise Gap(self.name, exc) from exc
                    last_error = exc
                    problems.append(f"{call.tool}: {exc}")
            primary = self._toolbox.evidence.primary
            if explain and not problems and not isinstance(primary, ChangeBridge):
                metric = primary.request.metric if primary else None
                if metric in BRIDGED:
                    self._toolbox.evidence.primary = None
                    problems.append(f"Use explain_change for {metric}, so that the drivers add up to the change.")
            if not problems:
                return results
            messages.append({"role": "user", "content": as_data(
                errors=problems, next="Correct the requests and send all of them again, or use cannot_do.")})
            self._toolbox.evidence.primary = None
        if last_error and last_error.reason_code:
            raise Gap(self.name, last_error)
        raise ModelOutputError("The Data Analytics Agent made no valid request within its allowed turns.")
