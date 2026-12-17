"""Typed data passed between the metric engine and its callers.

Requests carry period *wording*, never dates, so the finance calendar is always
applied by code. Filters carry stable IDs, never names from the data.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.finance.periods import Period

Metric = Literal[
    # Approved metrics M1 to M8
    "gross_sales", "discounts", "net_revenue", "net_cogs", "gross_margin_pct", "contribution_margin",
    "revenue_vs_target", "promotion_cost",
    # Components named in the approved definitions
    "refunds", "freight_cost",
    # Descriptive counts: not approved financial metrics
    "order_count", "units_sold", "return_count", "units_returned",
]
Dimension = Literal[
    "region", "channel", "category", "brand", "product", "customer", "month", "promotion", "return_reason"
]
Unit = Literal["INR", "percent", "percentage_points", "count"]
FigureKind = Literal["approved_metric", "component", "descriptive_count"]


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Filters(Contract):
    region: tuple[str, ...] = ()
    channel: tuple[str, ...] = ()
    category: tuple[str, ...] = ()
    brand: tuple[str, ...] = ()
    product: tuple[str, ...] = ()
    customer: tuple[str, ...] = ()
    promotion: tuple[str, ...] = ()
    return_reason: tuple[str, ...] = ()

    def active(self) -> dict[str, tuple[str, ...]]:
        return {name: values for name, values in self if values}


class MetricRequest(Contract):
    metric: Metric
    period: str = Field(min_length=1, description="Period wording, such as 'August 2026' or 'Q1 FY27'")
    filters: Filters = Filters()
    group_by: tuple[Dimension, ...] = Field(default=(), max_length=2)
    order: Literal["highest", "lowest"] = "highest"
    limit: int | None = Field(default=None, ge=1, le=100)


class ComparisonRequest(Contract):
    metric: Metric
    period: str = Field(min_length=1)
    baseline: str = Field(
        default="previous", description="'previous', 'same period last year', or period wording"
    )
    filters: Filters = Filters()
    contribution_by: Dimension | None = None


class Figure(Contract):
    figure_id: str
    metric: str
    definition: str | None = Field(description="Section of metric_definitions.md, such as 'M5'")
    kind: FigureKind
    value: Decimal | None = Field(description="Rounded for reporting; None when undefined")
    exact: Decimal | None = Field(description="Before rounding, for checks")
    unit: Unit
    period: str
    scope: dict[str, tuple[str, ...]] = Field(description="Filter and group IDs the figure covers")
    query_ids: tuple[str, ...]
    note: str = ""


class MetricRow(Contract):
    group: dict[str, str]
    figures: tuple[Figure, ...] = Field(description="The requested metric first, then supporting figures")


class MetricResult(Contract):
    request: MetricRequest
    status: Literal["ok", "no_data"]
    period: Period
    rows: tuple[MetricRow, ...]
    tables: tuple[str, ...]
    definitions: tuple[str, ...]
    notes: tuple[str, ...] = ()


class ComparisonResult(Contract):
    request: ComparisonRequest
    period: Period
    baseline: Period
    current: Figure
    previous: Figure
    change: Figure
    change_pct: Figure | None
    contributions: tuple[MetricRow, ...] = ()
    tables: tuple[str, ...]
    definitions: tuple[str, ...]
    notes: tuple[str, ...] = ()


class Effect(Contract):
    driver: Literal[
        # Gross margin %
        "product_mix", "list_price", "unit_cost", "trade_discount", "promotion", "saleable_returns", "damaged_returns",
        # Net revenue, with list_price, trade_discount and promotion from above
        "sales_volume_and_mix", "refunds",
        # Contribution margin
        "net_revenue", "net_cogs", "freight",
    ]
    figure: Figure


class ChangeBridge(Contract):
    """A change split into effects that add up to it."""

    comparison: ComparisonResult
    effects: tuple[Effect, ...]
    rounding_difference: Decimal = Field(description="Rounded change minus the sum of the rounded effects")
    assumptions: tuple[str, ...]


class CheckResult(Contract):
    name: str
    passed: bool
    detail: str
