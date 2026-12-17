"""The approved metrics, exactly as docs/metric_definitions.md (version 3.1) defines them.

Every request passes through here, so the definitions and the finance calendar
apply whichever agents took part in a run.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.contracts import (
    ChangeBridge, ComparisonRequest, ComparisonResult, Dimension, Effect, Figure, FigureKind, Filters, Metric,
    MetricRequest, MetricResult, MetricRow, Unit,
)
from app.data.database import Database
from app.errors import DataIntegrityError, DataNotAvailableError, UnsupportedRequestError
from app.finance.integrity import blocking_problems, run_integrity_checks
from app.finance.periods import Period
from app.finance.sources import TABLES, Components, Key, check_supported, read_components
from app.tools.catalogue import Catalogue

HUNDRED = Decimal(100)
RETURN_REASONS = ("damaged", "unsold", "short expiry")


def ratio_pct(part: Decimal, whole: Decimal) -> Decimal | None:
    """part as a percentage of whole, or None when whole is zero."""
    return None if whole == 0 else part / whole * HUNDRED


def margin_pct(revenue: Decimal, cogs: Decimal) -> Decimal | None:
    """M5: (net revenue - net COGS) / net revenue x 100."""
    return ratio_pct(revenue - cogs, revenue)


def rounded(value: Decimal | None, unit: Unit) -> Decimal | None:
    """RS8: two decimals for rupees, percentages and percentage points."""
    if value is None:
        return None
    # Adding zero turns a rounded "-0.00" into "0.00".
    return value.quantize(Decimal(1) if unit == "count" else Decimal("0.01"), ROUND_HALF_UP) + 0


@dataclass(frozen=True)
class Definition:
    code: str | None
    kind: FigureKind
    unit: Unit
    sources: tuple[str, ...]
    value: Callable[[Components], Decimal | None]
    additive: bool = True
    supporting: tuple[str, ...] = ()


_SALES = ("lines", "returns")
DEFINITIONS: dict[str, Definition] = {
    "gross_sales": Definition("M1", "approved_metric", "INR", ("lines",), lambda c: c.gross),
    "discounts": Definition("M2", "approved_metric", "INR", ("lines",), lambda c: c.discount),
    "net_revenue": Definition("M3", "approved_metric", "INR", _SALES, lambda c: c.net_revenue),
    "net_cogs": Definition("M4", "approved_metric", "INR", _SALES, lambda c: c.net_cogs),
    "gross_margin_pct": Definition(
        "M5", "approved_metric", "percent", _SALES, lambda c: margin_pct(c.net_revenue, c.net_cogs),
        additive=False, supporting=("net_revenue", "net_cogs"),
    ),
    "contribution_margin": Definition(
        "M6", "approved_metric", "INR", (*_SALES, "freight"), lambda c: c.net_revenue - c.net_cogs - c.freight,
        supporting=("net_revenue", "net_cogs", "freight_cost"),
    ),
    "revenue_vs_target": Definition(
        "M7", "approved_metric", "INR", (*_SALES, "targets"), lambda c: c.net_revenue - c.target,
    ),
    "promotion_cost": Definition("M8", "approved_metric", "INR", ("promotions",), lambda c: c.promo_discount),
    "refunds": Definition("M3", "component", "INR", ("returns",), lambda c: c.refunds),
    "freight_cost": Definition("M6", "component", "INR", ("freight",), lambda c: c.freight),
    "order_count": Definition(
        None, "descriptive_count", "count", ("lines",), lambda c: Decimal(c.orders), additive=False
    ),
    "units_sold": Definition(None, "descriptive_count", "count", ("lines",), lambda c: Decimal(c.units)),
    "return_count": Definition(None, "descriptive_count", "count", ("returns",), lambda c: Decimal(c.returns)),
    "units_returned": Definition(
        None, "descriptive_count", "count", ("returns",), lambda c: Decimal(c.units_returned)
    ),
}

PROMOTION_NOTE = (
    "Promotion cost is derived: the data stores one combined discount per line, so the promotional part is gross "
    "sales x the promotion's discount percentage, for orders in its region and dates."
)
COUNT_NOTE = "This is a descriptive count, not an approved financial metric."
BRIDGE_ASSUMPTIONS = (
    "Effects are applied in a fixed order: product mix, list price, unit cost, trade discount, promotion, saleable "
    "returns, damaged returns. Another order would split the same total slightly differently.",
    "Price and cost effects use each product's average list price and unit cost per period. A product not sold in "
    "the earlier period has no earlier price or cost, so its whole effect counts as product mix.",
    "Trade discount is the recorded discount minus the derived promotional part.",
    "The bridge separates arithmetic effects. It does not prove why customers bought or returned goods.",
)


REVENUE_ASSUMPTIONS = (
    "The list price effect uses each product's average list price per period. A product not sold in the earlier period "
    "counts wholly as sales volume and mix.",
    "Trade discount is the recorded discount minus the derived promotional part.",
    "The bridge separates arithmetic effects. It does not prove why customers bought or returned goods.",
)
BRIDGED = ("gross_margin_pct", "net_revenue", "contribution_margin")


def figure_id(*parts: str) -> str:
    """Short, stable, safe identifier that can be used as a placeholder in text."""
    slug = re.sub(r"[^a-z0-9]+", "_", "_".join(p for p in parts if p).lower()).strip("_")
    if len(slug) <= 80:
        return slug
    return f"{slug[:70]}_{hashlib.sha256(slug.encode()).hexdigest()[:8]}"


class MetricEngine:
    def __init__(self, db: Database, catalogue: Catalogue) -> None:
        self._db = db
        self._catalogue = catalogue
        self.calendar = catalogue.calendar
        self.source_checks = run_integrity_checks(db)
        if problems := blocking_problems(self.source_checks):
            raise DataIntegrityError("; ".join(f"{p.name}: {p.detail}" for p in problems))

    # -- single metric -------------------------------------------------------

    def compute(self, request: MetricRequest) -> MetricResult:
        period = self.calendar.resolve(request.period)
        return self._compute(request, period.require(), period.note)

    def _compute(self, request: MetricRequest, period: Period, period_note: str = "") -> MetricResult:
        definition = DEFINITIONS[request.metric]
        self._check_filters(request.filters)
        if len(set(request.group_by)) != len(request.group_by):
            raise UnsupportedRequestError("The same grouping was requested twice.")
        notes = [period_note] if period_note else []
        groups, query_ids = self._read(definition, request.metric, period, request.filters, request.group_by)
        if request.metric == "revenue_vs_target":
            self._check_targets(period, request.filters, request.group_by, groups)
        if request.metric == "promotion_cost":
            notes.append(PROMOTION_NOTE)
        if definition.kind == "descriptive_count":
            notes.append(COUNT_NOTE)

        values = {key: definition.value(parts) for key, parts in groups.items()}
        if request.group_by == ("month",) and request.limit is None:
            keys = sorted(groups)
        else:
            sign = -1 if request.order == "highest" else 1
            keys = sorted(groups, key=lambda k: (values[k] is None, sign * (values[k] or 0), k))
        if request.limit is not None and len(keys) > request.limit:
            last = values[keys[request.limit - 1]]
            if last is not None and values[keys[request.limit]] == last:
                notes.append(f"There is a tie at position {request.limit}; it was broken by ID.")
            keys = keys[: request.limit]
        if not keys:
            notes.append(f"No matching records were found for {period.label}.")

        rows = tuple(
            self._row(request, period, dict(zip(request.group_by, key)), groups[key], query_ids) for key in keys
        )
        return MetricResult(
            request=request, status="ok" if rows else "no_data", period=period, rows=rows,
            tables=self._tables(definition), definitions=self._codes(request.metric), notes=tuple(notes),
        )

    # -- comparison ----------------------------------------------------------

    def compare(self, request: ComparisonRequest) -> ComparisonResult:
        """Change between two periods, optionally split by one dimension."""
        definition = DEFINITIONS[request.metric]
        if request.metric == "revenue_vs_target":
            raise UnsupportedRequestError("M7 compares one period with its target. Compare net revenue instead.")
        if request.contribution_by and (not definition.additive or request.contribution_by == "month"):
            raise UnsupportedRequestError(
                f"A change in {request.metric.replace('_', ' ')} cannot be split by {request.contribution_by}."
            )
        period, baseline, notes = self._periods(request.period, request.baseline)
        current = self._single(request.metric, period, request.filters)
        previous = self._single(request.metric, baseline, request.filters)
        query_ids = (*current.query_ids, *previous.query_ids)

        def figure(suffix: str, value: Decimal | None, unit: Unit, scope: dict, note: str = "") -> Figure:
            return Figure(
                figure_id=figure_id(request.metric, suffix, period.label, "vs", baseline.label, *_flat(scope)),
                metric=f"{request.metric}_{suffix}", definition=definition.code, kind=definition.kind,
                value=rounded(value, unit), exact=value, unit=unit, period=f"{period.label} vs {baseline.label}",
                scope=scope, query_ids=query_ids, note=note,
            )

        scope = request.filters.active()
        difference = None
        if current.exact is not None and previous.exact is not None:
            difference = current.exact - previous.exact
        is_percent = definition.unit == "percent"
        change = figure("change", difference, "percentage_points" if is_percent else definition.unit, scope)
        change_pct = None
        if not is_percent:
            relative = None if difference is None else ratio_pct(difference, abs(previous.exact))
            change_pct = figure(
                "change_pct", relative, "percent", scope,
                "" if relative is not None else "Undefined: the earlier value is zero.",
            )

        contributions: tuple[MetricRow, ...] = ()
        if by := request.contribution_by:
            now, ids_now = self._read(definition, request.metric, period, request.filters, (by,))
            then, ids_then = self._read(definition, request.metric, baseline, request.filters, (by,))
            query_ids = (*query_ids, *ids_now, *ids_then)
            empty = Components()
            parts = {
                key: definition.value(now.get(key, empty)) - definition.value(then.get(key, empty))
                for key in now.keys() | then.keys()
            }
            contributions = tuple(
                MetricRow(
                    group={by: key[0]},
                    figures=(figure("contribution", value, definition.unit, {**scope, by: key}),),
                )
                for key, value in sorted(parts.items(), key=lambda item: (-abs(item[1]), item[0]))
            )
        return ComparisonResult(
            request=request, period=period, baseline=baseline, current=current, previous=previous, change=change,
            change_pct=change_pct, contributions=contributions, tables=self._tables(definition),
            definitions=self._codes(request.metric), notes=notes,
        )

    # -- change bridges ------------------------------------------------------

    def change_bridge(
        self, metric: Metric, period: str, baseline: str = "previous", filters: Filters = Filters()
    ) -> ChangeBridge:
        """Split a change in one of the BRIDGED metrics into effects that add up to it."""
        if metric == "gross_margin_pct":
            return self.margin_bridge(period, baseline, filters)
        if metric not in BRIDGED:
            raise UnsupportedRequestError(f"A change in {metric.replace('_', ' ')} has no approved breakdown by driver.")
        comparison = self.compare(
            ComparisonRequest(metric=metric, period=period, baseline=baseline, filters=filters))
        if metric == "net_revenue":
            effects, query_ids = self._revenue_effects(comparison, filters)
            assumptions = REVENUE_ASSUMPTIONS
        else:
            effects, query_ids = self._contribution_effects(comparison, filters)
            assumptions = ()
        return self._bridge(comparison, effects, query_ids, filters, assumptions)

    def _revenue_effects(self, comparison: ComparisonResult, filters: Filters):
        what = "The revenue bridge"
        now, ids_now = self._change_inputs(comparison.period, filters, what)
        then, ids_then = self._change_inputs(comparison.baseline, filters, what)
        gross_old_prices = Decimal(0)
        for key, part in now.products.items():
            source = then.products.get(key) or part
            gross_old_prices += source.gross / source.units * part.units
        return {
            "sales_volume_and_mix": gross_old_prices - then.total.gross,
            "list_price": now.total.gross - gross_old_prices,
            "trade_discount": then.trade_discount - now.trade_discount,
            "promotion": then.promotion - now.promotion,
            "refunds": then.refunds - now.refunds,
        }, (*ids_now, *ids_then)

    def _contribution_effects(self, comparison: ComparisonResult, filters: Filters):
        definition = DEFINITIONS["contribution_margin"]
        now, ids_now = self._read(definition, "contribution_margin", comparison.period, filters, ())
        then, ids_then = self._read(definition, "contribution_margin", comparison.baseline, filters, ())
        a, b = now[()], then[()]
        return {
            "net_revenue": a.net_revenue - b.net_revenue,
            "net_cogs": b.net_cogs - a.net_cogs,
            "freight": b.freight - a.freight,
        }, (*ids_now, *ids_then)

    def _bridge(
        self, comparison: ComparisonResult, effects: dict[str, Decimal], query_ids: tuple[str, ...], filters: Filters,
        assumptions: tuple[str, ...],
    ) -> ChangeBridge:
        label = f"{comparison.period.label} vs {comparison.baseline.label}"
        metric, unit = comparison.request.metric, comparison.change.unit
        prefix = "gross_margin" if metric == "gross_margin_pct" else metric
        scope = filters.active()
        items = tuple(
            Effect(
                driver=driver,
                figure=Figure(
                    figure_id=figure_id(f"{prefix}_effect", driver, label, *_flat(scope)),
                    metric=f"{prefix}_effect_{driver}", definition=DEFINITIONS[metric].code, kind="component",
                    value=rounded(value, unit), exact=value, unit=unit, period=label, scope=scope,
                    query_ids=query_ids,
                ),
            )
            for driver, value in effects.items()
        )
        return ChangeBridge(
            comparison=comparison, effects=items, assumptions=assumptions,
            rounding_difference=comparison.change.value - sum(e.figure.value for e in items),
        )

    def margin_bridge(self, period: str, baseline: str = "previous", filters: Filters = Filters()) -> ChangeBridge:
        """Split a change in gross margin % into effects that add up to it exactly."""
        comparison = self.compare(
            ComparisonRequest(metric="gross_margin_pct", period=period, baseline=baseline, filters=filters)
        )
        what = "The margin bridge"
        now, ids_now = self._change_inputs(comparison.period, filters, what)
        then, ids_then = self._change_inputs(comparison.baseline, filters, what)

        gross_old_rates = cogs_old_rates = Decimal(0)
        for key, part in now.products.items():
            before = then.products.get(key)
            source = before if before and before.units else part
            gross_old_rates += source.gross / source.units * part.units
            cogs_old_rates += source.line_cogs / source.units * part.units

        steps_now, steps_then = now.margin_steps(), then.margin_steps()
        mix = _margin(gross_old_rates, cogs_old_rates)
        price = _margin(now.total.gross, cogs_old_rates)
        effects = {
            "product_mix": mix - steps_then[0],
            "list_price": price - mix,
            "unit_cost": steps_now[0] - price,
        }
        for i, driver in enumerate(("trade_discount", "promotion", "saleable_returns", "damaged_returns"), start=1):
            effects[driver] = (steps_now[i] - steps_now[i - 1]) - (steps_then[i] - steps_then[i - 1])

        return self._bridge(comparison, effects, (*ids_now, *ids_then), filters, BRIDGE_ASSUMPTIONS)

    def _change_inputs(self, period: Period, filters: Filters, what: str) -> _ChangeInputs:
        products, ids = read_components(self._db, ("lines",), period, filters, ("product",), what)
        promo, promo_ids = read_components(self._db, ("promotions",), period, filters, (), what)
        returns, return_ids = read_components(self._db, ("returns",), period, filters, ("return_reason",), what)
        total = Components()
        for part in products.values():
            total.add(part)
        promotion = promo.get((), Components()).promo_discount
        trade = total.discount - promotion
        damaged = returns.pop(("damaged",), Components())
        saleable = Components()
        for part in returns.values():
            saleable.add(part)
        return _ChangeInputs(products, total, trade, promotion, saleable, damaged), (*ids, *promo_ids, *return_ids)

    # -- helpers -------------------------------------------------------------

    def _read(
        self, definition: Definition, metric: str, period: Period, filters: Filters, group_by: tuple[str, ...]
    ) -> tuple[dict[Key, Components], tuple[str, ...]]:
        what = metric.replace("_", " ").capitalize()
        if "targets" in definition.sources and not period.whole_months:
            raise UnsupportedRequestError("Targets are set by calendar month, so the period must be whole months.")
        return read_components(self._db, definition.sources, period, filters, group_by, what)

    def _single(self, metric: Metric, period: Period, filters: Filters) -> Figure:
        result = self._compute(MetricRequest(metric=metric, period=period.label, filters=filters), period)
        if result.status == "no_data":
            raise DataNotAvailableError(result.notes[-1])
        return result.rows[0].figures[0]

    def _periods(self, period_text: str, baseline_text: str) -> tuple[Period, Period, tuple[str, ...]]:
        resolution = self.calendar.resolve(period_text)
        period = resolution.require()
        wording = baseline_text.strip().lower()
        if wording == "previous":
            base = self.calendar.check(baseline_text, self.calendar.previous(period))
        elif wording in ("same period last year", "last year"):
            base = self.calendar.check(baseline_text, self.calendar.same_period_last_year(period))
        else:
            base = self.calendar.resolve(baseline_text)
        baseline = base.require()
        notes = [n for n in (resolution.note, base.note) if n]
        notes.append(f"{period.label} is compared with {baseline.label}.")
        if len(period.months()) != len(baseline.months()):
            notes.append("The two periods have different lengths.")
        return period, baseline, tuple(notes)

    def _check_filters(self, filters: Filters) -> None:
        for name, values in filters.active().items():
            known = RETURN_REASONS if name == "return_reason" else {e.id for e in self._catalogue.entities(name)}
            if unknown := [v for v in values if v not in known]:
                raise DataNotAvailableError(f"No {name.replace('_', ' ')} has the ID {', '.join(unknown)}.")

    def _check_targets(
        self, period: Period, filters: Filters, group_by: tuple[Dimension, ...], groups: dict[Key, Components]
    ) -> None:
        """Every region and month compared must have a target; a partial target would mislead."""
        regions = filters.region or tuple(e.id for e in self._catalogue.entities("region"))
        needed = (1 if "region" in group_by else len(regions)) * (1 if "month" in group_by else len(period.months()))
        if any(part.target_months != needed for part in groups.values()) or not groups:
            raise DataNotAvailableError(f"Revenue targets are not held for every region and month in {period.label}.")

    def _row(
        self, request: MetricRequest, period: Period, group: dict[str, str], parts: Components,
        query_ids: tuple[str, ...],
    ) -> MetricRow:
        scope = {**request.filters.active(), **{name: (value,) for name, value in group.items()}}

        def figure(name: str, code: str | None, kind: FigureKind, value: Decimal | None, unit: Unit, note: str = ""):
            return Figure(
                figure_id=figure_id(name, period.label, *_flat(scope)), metric=name, definition=code, kind=kind,
                value=rounded(value, unit), exact=value, unit=unit, period=period.label, scope=scope,
                query_ids=query_ids, note=note,
            )

        def defined(name: str) -> Figure:
            d = DEFINITIONS[name]
            value, note = d.value(parts), ""
            if name == "gross_margin_pct" and value is None:
                note = "Undefined: net revenue is zero."
            elif name == "gross_margin_pct" and parts.net_revenue < 0:
                note = "Net revenue is negative, so this percentage is not meaningful on its own."
            return figure(name, d.code, d.kind, value, d.unit, note)

        if request.metric == "revenue_vs_target":
            gap = parts.net_revenue - parts.target
            share = ratio_pct(gap, parts.target)
            return MetricRow(group=group, figures=(
                figure("target_gap", "M7", "approved_metric", gap, "INR"),
                figure("target_gap_pct", "M7", "approved_metric", share, "percent",
                       "" if share is not None else "Undefined: the target is zero."),
                defined("net_revenue"),
                figure("revenue_target", "M7", "component", parts.target, "INR"),
            ))
        names = (request.metric, *DEFINITIONS[request.metric].supporting)
        return MetricRow(group=group, figures=tuple(defined(name) for name in names))

    @staticmethod
    def _tables(definition: Definition) -> tuple[str, ...]:
        return tuple(dict.fromkeys(t for source in definition.sources for t in TABLES[source]))

    @staticmethod
    def _codes(metric: str) -> tuple[str, ...]:
        names = (metric, *DEFINITIONS[metric].supporting, *(("net_revenue",) if metric == "revenue_vs_target" else ()))
        return tuple(dict.fromkeys(c for n in names if (c := DEFINITIONS[n].code)))


@dataclass(frozen=True)
class _ChangeInputs:
    products: dict[Key, Components]
    total: Components
    trade_discount: Decimal
    promotion: Decimal
    saleable: Components
    damaged: Components

    @property
    def refunds(self) -> Decimal:
        return self.saleable.refunds + self.damaged.refunds

    def margin_steps(self) -> list[Decimal]:
        """Margin before discounts, then after each of: trade discount, promotion, saleable and damaged returns."""
        gross, cogs = self.total.gross, self.total.line_cogs
        revenue = self.total.line_revenue
        steps = [_margin(gross, cogs), _margin(gross - self.trade_discount, cogs), _margin(revenue, cogs)]
        for returned in (self.saleable, self.damaged):
            revenue, cogs = revenue - returned.refunds, cogs - returned.cogs_reversed
            steps.append(_margin(revenue, cogs))
        return steps


def _margin(revenue: Decimal, cogs: Decimal) -> Decimal:
    value = margin_pct(revenue, cogs)
    if value is None:
        raise DataNotAvailableError("The margin change cannot be explained: revenue is zero at one of the steps.")
    return value


def _flat(scope: dict[str, tuple[str, ...]]) -> list[str]:
    return [value for values in scope.values() for value in values]
