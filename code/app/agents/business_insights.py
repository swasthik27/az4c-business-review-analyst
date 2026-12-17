"""Business Insights Agent: explains changes and tests managers' claims against the data."""
from __future__ import annotations

from app.agents.base import Agent, as_data
from app.agents.contracts import InsightsDraft, InsightsRequest
from app.contracts import ChangeBridge
from app.errors import AppError, ModelOutputError

MAX_ROUNDS = 2


class BusinessInsightsAgent(Agent):
    name = "business_insights"
    model_role = "insights"

    def run(self, task: str) -> InsightsDraft:
        box = self._toolbox
        messages = self._start("shared", "business_insights", **self._facts(task))
        succeeded = False
        for number in range(1, MAX_ROUNDS + 1):
            calls = self._ask("gather evidence", messages, InsightsRequest).calls
            if not calls and succeeded:
                break
            results = []
            for call in calls:
                try:
                    results.append(box.call(self.name, call))
                    succeeded = True
                except AppError as exc:
                    results.append({"tool": call.tool, "error": str(exc)})
            messages.append({"role": "user", "content": as_data(
                tool_results=results, next="Request test_claim for claims not yet tested. If there are none, return "
                "no calls." if number < MAX_ROUNDS else "")})
        if not succeeded:
            raise ModelOutputError("The Business Insights Agent gathered no evidence within its allowed rounds.")
        messages.append({"role": "user", "content": as_data(
            further_claims_tested_by_code=box.test_remaining_claims(), next="Write the draft now.")})
        return self._ask("draft explanation", messages, InsightsDraft)

    def redraft(self, task: str, previous: str, problems: list[str]) -> InsightsDraft:
        """Correct the wording, using the evidence already gathered."""
        messages = self._start(
            "shared", "business_insights", **self._facts(task),
            untrusted_manager_notes=self._toolbox.evidence.commentary, previous_draft=previous,
            fix_these_problems=problems, next="The evidence is complete. Write the corrected draft.")
        return self._ask("correct explanation", messages, InsightsDraft)

    def _facts(self, task: str) -> dict:
        box = self._toolbox
        return {
            "question": box.frame.text, "task": task, "regions": box.allowed_regions(),
            "periods": [p.label for p in box.allowed_periods()], "figures": box.show_all(),
            "drivers_add_up_to_change": isinstance(box.evidence.primary, ChangeBridge) or None,
            "claims_already_tested": [vars(c) for c in box.evidence.claims],
        }
