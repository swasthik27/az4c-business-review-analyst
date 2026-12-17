"""What each agent may send back. Anything outside these shapes is rejected."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts import Dimension, Metric

AgentName = Literal["finance_rules", "data_analytics", "business_insights", "validation"]
Intent = Literal[
    "calculation", "explanation", "commentary_check", "definition", "unclear", "data_not_held", "data_change_request"
]


class Reply(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# -- orchestrator ------------------------------------------------------------

class PlanStep(Reply):
    agent: AgentName
    task: str = Field(min_length=1, max_length=400)
    reason: str = Field(min_length=1, max_length=400)


class SkippedAgent(Reply):
    agent: AgentName
    reason: str = Field(min_length=1, max_length=400)


class Plan(Reply):
    intent: Intent
    steps: list[PlanStep] = Field(min_length=1, max_length=4)
    skipped: list[SkippedAgent] = Field(max_length=4)


# -- finance rules -----------------------------------------------------------

class RulesCall(Reply):
    tool: Literal["get_policy_section", "get_data_catalogue", "resolve_period"]
    argument: str = Field(max_length=120)


class RulesRequest(Reply):
    calls: list[RulesCall] = Field(min_length=1, max_length=4)


class RulesVerdict(Reply):
    status: Literal["clear", "definition", "ambiguous", "data_not_available", "data_change_request"]
    answer: str = Field(max_length=1500)
    missing_data: list[str] = Field(max_length=5)
    sections: list[str] = Field(max_length=8)



# -- data analytics ----------------------------------------------------------

class FilterText(Reply):
    kind: Literal["region", "channel", "category", "brand", "product", "customer", "promotion", "return_reason"]
    text: str = Field(min_length=1, max_length=120)


class MetricCall(Reply):
    tool: Literal["query_metric", "compare_periods", "explain_change"]
    metric: Metric
    period: str = Field(min_length=1, max_length=80)
    baseline: str | None = Field(max_length=80)
    filters: list[FilterText] = Field(max_length=6)
    group_by: list[Dimension] = Field(max_length=2)
    order: Literal["highest", "lowest"]
    limit: int | None = Field(ge=1, le=50)


class AnalyticsTurn(Reply):
    calls: list[MetricCall] = Field(max_length=3)
    cannot_do: str | None = Field(max_length=400)


class AnalyticsDraft(Reply):
    headline_figure: str
    answer: str = Field(min_length=1, max_length=1500)


# -- business insights -------------------------------------------------------

ClaimType = Literal[
    "unit_costs_rose", "promotion_reduced_margin", "damaged_returns_rose", "new_customers_added", "units_sold_rose",
    "net_revenue_rose", "net_revenue_fell", "target_met", "target_missed",
]


class InsightsCall(Reply):
    tool: Literal["get_commentary", "get_promotions", "test_claim"]
    region: str = Field(max_length=20)
    period: str = Field(max_length=80)
    claim: ClaimType | None


class InsightsRequest(Reply):
    calls: list[InsightsCall] = Field(max_length=6, description="Empty when the evidence is complete")


class InsightsDraft(Reply):
    answer: str = Field(min_length=1, max_length=2500)
    disagreements: list[str] = Field(max_length=6)


# -- validation --------------------------------------------------------------

class Issue(Reply):
    agent: Literal["finance_rules", "data_analytics", "business_insights"]
    problem: str = Field(min_length=1, max_length=500)


class ValidationReport(Reply):
    verdict: Literal["pass", "fail"]
    issues: list[Issue] = Field(max_length=5)
