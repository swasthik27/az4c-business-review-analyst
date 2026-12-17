"""Finance Rules Agent: definitions, calendar, missing data, ambiguity and requests to change data."""
from __future__ import annotations

from app.agents.base import Agent, as_data
from app.agents.contracts import RulesRequest, RulesVerdict
from app.errors import AppError, ModelOutputError

MAX_ROUNDS = 2


class FinanceRulesAgent(Agent):
    name = "finance_rules"
    model_role = "rules"

    def run(self, task: str, section_titles: dict[str, str], findings: list[str], feedback: list[str]) -> RulesVerdict:
        messages = self._start(
            "shared", "finance_rules", question=self._toolbox.frame.text, task=task, sections=section_titles,
            facts_from_code=findings, fix_these_problems=feedback)
        for _ in range(MAX_ROUNDS):
            results, succeeded = [], False
            for call in self._ask("request rules", messages, RulesRequest).calls:
                try:
                    results.append(self._toolbox.call(self.name, call))
                    succeeded = True
                except AppError as exc:
                    results.append({"tool": call.tool, "error": str(exc)})
            messages.append({"role": "user", "content": as_data(
                tool_results=results, next="Give the verdict." if succeeded else "Correct the requests.")})
            if succeeded:
                return self._ask("give verdict", messages, RulesVerdict)
        raise ModelOutputError("The Finance Rules Agent made no valid request within its allowed rounds.")
