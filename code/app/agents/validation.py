"""Validation Agent: judges whether an answer fits the question and its evidence."""
from __future__ import annotations

from app.agents.base import Agent
from app.agents.contracts import ValidationReport


class ValidationAgent(Agent):
    name = "validation"
    model_role = "validation"

    def run(self, answer: str, author: str, used: list[str]) -> ValidationReport:
        box = self._toolbox
        evidence = box.evidence
        policy = {k: v for k, v in evidence.policy_text.items() if author == "finance_rules"}
        messages = self._start(
            "validation", question=box.frame.text, proposed_answer=answer, author=author, figures=box.show_all(),
            figures_shown_in_answer=used,
            tested_claims=[vars(c) for c in evidence.claims], policy_text=policy, calculation_notes=evidence.notes, how_code_calculated=evidence.calculations,
            untrusted_manager_notes=evidence.commentary)
        return self._ask("validate answer", messages, ValidationReport)
