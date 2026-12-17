"""Second calculation of every result, written separately from the engine.

The engine aggregates in SQL. This module reads unaggregated rows and adds them
up in Python, with its own date, filter and promotion logic. It shares no
formula with app/finance/metrics.py, so a mistake in one shows up as a mismatch.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from app.contracts import ChangeBridge, CheckResult, ComparisonResult, Filters, MetricRequest, MetricResult
from app.data.database import Database
from app.finance.metrics import DEFINITIONS, MetricEngine
from app.finance.periods import Period

FIGURE_TOLERANCE = Decimal("0.01")
REGION_TOLERANCE = Decimal("1")  # RS2: within one rupee
BRIDGE_TOLERANCE = Decimal("0.1")  # RS2: within 0.1 percentage points


def _d(value) -> Decimal:
    return Decimal(str(value))


class IndependentCalculator:
    def __init__(self, db: Database) -> None:
        def rows(table: str, columns: str) -> list[dict]:
            return db.query(f"verify_{table}", f"SELECT {columns} FROM {table}")[0]

        channel = {r["customer_id"]: r["channel"] for r in rows("customers", "customer_id, channel")}
        product = {r["product_id"]: r for r in rows("products", "product_id, category, brand")}
        self._orders = {}
        for r in rows("orders", "order_id, customer_id, order_date, region_id, freight_cost"):
            tags = {"region": r["region_id"], "customer": r["customer_id"], "channel": channel[r["customer_id"]]}
            self._orders[r["order_id"]] = (r["order_date"], tags, _d(r["freight_cost"]))
        self._lines = {}
        for r in rows("order_lines", "order_id, line_no, product_id, qty, list_price, discount_amount, cogs"):
            day, tags, _ = self._orders[r["order_id"]]
            item = product[r["product_id"]]
            full = {**tags, "product": r["product_id"], "category": item["category"], "brand": item["brand"]}
            gross = _d(r["list_price"]) * r["qty"]
            self._lines[r["order_id"], r["line_no"]] = (
                day, full, gross, _d(r["discount_amount"]), _d(r["cogs"]), r["qty"], r["order_id"])
        self._returns = [
            (r["return_date"], {**self._lines[r["order_id"], r["line_no"]][1], "return_reason": r["return_reason"]},
             _d(r["refund_amount"]),
             Decimal(0) if r["return_reason"] == "damaged" else _d(r["cogs_reversed"]), r["qty"])
            for r in rows("returns", "order_id, line_no, return_date, return_reason, refund_amount, cogs_reversed, qty")
        ]
        self._promotions = rows("promotions", "promo_id, region_id, start_date, end_date, discount_pct")
        self._targets = rows("targets", "region_id, month, revenue_target")

    def compute(self, metric: str, period: Period, filters: Filters, group_by: tuple[str, ...]) -> dict[tuple, Decimal]:
        """Value per group. A margin whose revenue is zero is left out."""
        start, end = period.start.isoformat(), period.end.isoformat()
        wanted = {name: set(values) for name, values in filters.active().items()}
        totals: dict[tuple, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        order_ids: dict[tuple, set] = defaultdict(set)

        def key(day: str, tags: dict) -> tuple | None:
            tags = {**tags, "month": day[:7]}
            if not start <= day <= end or any(tags.get(n) not in v for n, v in wanted.items()):
                return None
            return tuple(tags.get(name) for name in group_by)

        for day, tags, gross, discount, cogs, qty, order_id in self._lines.values():
            if metric == "promotion_cost":
                for p in self._promotions:
                    if p["region_id"] == tags["region"] and p["start_date"] <= day <= p["end_date"]:
                        if (k := key(day, {**tags, "promotion": p["promo_id"]})) is not None:
                            totals[k]["promo"] += gross * _d(p["discount_pct"]) / 100
            elif (k := key(day, tags)) is not None:
                t = totals[k]
                t["gross"] += gross
                t["discount"] += discount
                t["cogs"] += cogs
                t["units"] += qty
                order_ids[k].add(order_id)
        for day, tags, refund, reversed_cost, qty in self._returns:
            if metric != "promotion_cost" and (k := key(day, tags)) is not None:
                t = totals[k]
                t["refund"] += refund
                t["reversed"] += reversed_cost
                t["back"] += qty
                t["returns"] += 1
        if metric in ("contribution_margin", "freight_cost"):
            for day, tags, freight in self._orders.values():
                if (k := key(day, tags)) is not None:
                    totals[k]["freight"] += freight
        if metric == "revenue_vs_target":
            for row in self._targets:
                if (k := key(row["month"] + "-01", {"region": row["region_id"]})) is not None:
                    totals[k]["target"] += _d(row["revenue_target"])

        out = {}
        for k, t in totals.items():
            revenue = t["gross"] - t["discount"] - t["refund"]
            cost = t["cogs"] - t["reversed"]
            if metric == "gross_margin_pct":
                if revenue:
                    out[k] = 100 - 100 * cost / revenue
                continue
            out[k] = {
                "gross_sales": t["gross"], "discounts": t["discount"], "net_revenue": revenue, "net_cogs": cost,
                "contribution_margin": revenue - cost - t["freight"], "revenue_vs_target": revenue - t["target"],
                "promotion_cost": t["promo"], "refunds": t["refund"], "freight_cost": t["freight"],
                "order_count": Decimal(len(order_ids[k])), "units_sold": t["units"], "return_count": t["returns"],
                "units_returned": t["back"],
            }[metric]
        return out


class Verifier:
    def __init__(self, db: Database, engine: MetricEngine) -> None:
        self._engine = engine
        self._independent = IndependentCalculator(db)

    def metric(self, result: MetricResult) -> list[CheckResult]:
        request = result.request
        expected = self._independent.compute(request.metric, result.period, request.filters, request.group_by)
        checks = []
        for row in result.rows:
            figure = row.figures[0]
            key = tuple(row.group[name] for name in request.group_by)
            checks.append(_compare(f"recalculated {figure.figure_id}", figure.exact, expected.get(key)))
        if not result.rows:
            checks.append(CheckResult(
                name="recalculated empty result", passed=not any(expected.values()),
                detail=f"{len(expected)} group(s) found"))
        return checks

    def comparison(self, result: ComparisonResult) -> list[CheckResult]:
        request = result.request
        checks = []
        for figure, period in ((result.current, result.period), (result.previous, result.baseline)):
            expected = self._independent.compute(request.metric, period, request.filters, ()).get(())
            checks.append(_compare(f"recalculated {figure.figure_id}", figure.exact, expected))
        if result.contributions:
            total = sum(row.figures[0].value for row in result.contributions)
            gap = abs(total - result.change.value)
            checks.append(CheckResult(
                name="contributions add up to the change", passed=gap <= REGION_TOLERANCE, detail=f"difference {gap}"))
        return checks

    def bridge(self, bridge: ChangeBridge) -> list[CheckResult]:
        gap = abs(bridge.rounding_difference)
        in_points = bridge.comparison.change.unit == "percentage_points"
        return [
            *self.comparison(bridge.comparison),
            CheckResult(name="effects add up to the change",
                        passed=gap <= (BRIDGE_TOLERANCE if in_points else REGION_TOLERANCE),
                        detail=f"difference {gap} {bridge.comparison.change.unit}"),
        ]

    def regions_add_up(self, metric: str, period: str) -> CheckResult:
        """RS2: region figures must add up to the company figure, within one rupee."""
        if not DEFINITIONS[metric].additive:
            raise ValueError(f"{metric} cannot be added up across regions")
        company = self._engine.compute(MetricRequest(metric=metric, period=period))
        regions = self._engine.compute(MetricRequest(metric=metric, period=period, group_by=("region",)))
        total = sum(row.figures[0].value for row in regions.rows)
        gap = abs(total - company.rows[0].figures[0].value) if company.rows else abs(total)
        return CheckResult(
            name=f"regions add up to company {metric}", passed=gap <= REGION_TOLERANCE, detail=f"difference {gap}")


def _compare(name: str, actual: Decimal | None, expected: Decimal | None) -> CheckResult:
    if actual is None or expected is None:
        return CheckResult(name=name, passed=actual is expected, detail=f"engine {actual}, recalculated {expected}")
    gap = abs(actual - expected)
    return CheckResult(
        name=name, passed=gap <= FIGURE_TOLERANCE, detail=f"engine {actual:.4f}, recalculated {expected:.4f}")
