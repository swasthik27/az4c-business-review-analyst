"""SQL that reads the building blocks of every metric.

Design rules:
- Order lines, returns, freight and targets are aggregated in separate queries
  and combined afterwards. Joining them in one query would repeat rows: freight
  once per order line, order lines once per return.
- Order lines and freight use the order date. Refunds and reversed COGS use the
  return date, as M3 and M4 require.
- Money is summed as whole paise, so totals are exact.
- SQL text is assembled only from the constants below. Values always travel as
  parameters.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from decimal import Decimal

from app.contracts import Filters
from app.data.database import Database
from app.errors import UnsupportedRequestError
from app.finance.periods import Period

Key = tuple[str, ...]

_ORDER_DIMENSIONS = {
    "region": "o.region_id",
    "channel": "c.channel",
    "customer": "o.customer_id",
}
_LINE_DIMENSIONS = _ORDER_DIMENSIONS | {
    "product": "l.product_id",
    "category": "p.category",
    "brand": "p.brand",
}
_LINE_JOINS = """
    JOIN orders o ON o.order_id = l.order_id
    JOIN customers c ON c.customer_id = o.customer_id
    JOIN products p ON p.product_id = l.product_id"""

DIMENSIONS: dict[str, dict[str, str]] = {
    "lines": _LINE_DIMENSIONS | {"month": "substr(o.order_date, 1, 7)"},
    "returns": _LINE_DIMENSIONS | {"month": "substr(r.return_date, 1, 7)", "return_reason": "r.return_reason"},
    "freight": _ORDER_DIMENSIONS | {"month": "substr(o.order_date, 1, 7)"},
    "promotions": _LINE_DIMENSIONS | {"month": "substr(o.order_date, 1, 7)", "promotion": "pr.promo_id"},
    "targets": {"region": "t.region_id", "month": "t.month"},
}
TABLES = {
    "lines": ("order_lines", "orders", "customers", "products"),
    "returns": ("returns", "order_lines", "orders", "customers", "products"),
    "freight": ("orders", "customers"),
    "promotions": ("order_lines", "orders", "customers", "products", "promotions"),
    "targets": ("targets",),
}


def _paise(expression: str) -> str:
    return f"CAST(ROUND({expression} * 100) AS INTEGER)"


_SQL = {
    "lines": f"""
        SELECT {{keys}} COUNT(*) AS row_count,
               SUM({_paise('l.list_price')} * l.qty) AS gross,
               SUM({_paise('l.discount_amount')}) AS discount,
               SUM({_paise('l.net_revenue')}) AS line_revenue,
               SUM({_paise('l.cogs')}) AS line_cogs,
               SUM(l.qty) AS units,
               COUNT(DISTINCT l.order_id) AS orders
        FROM order_lines l{_LINE_JOINS}
        WHERE o.order_date BETWEEN :start AND :end {{where}} {{group}}""",
    "returns": f"""
        SELECT {{keys}} COUNT(*) AS row_count,
               SUM({_paise('r.refund_amount')}) AS refunds,
               SUM({_paise('r.cogs_reversed')}) AS cogs_reversed,
               SUM(r.qty) AS units_returned
        FROM returns r
        JOIN order_lines l ON l.order_id = r.order_id AND l.line_no = r.line_no{_LINE_JOINS}
        WHERE r.return_date BETWEEN :start AND :end {{where}} {{group}}""",
    "freight": f"""
        SELECT {{keys}} COUNT(*) AS row_count, SUM({_paise('o.freight_cost')}) AS freight
        FROM orders o JOIN customers c ON c.customer_id = o.customer_id
        WHERE o.order_date BETWEEN :start AND :end {{where}} {{group}}""",
    # Percent of paise: divided by 100 twice in Python. Only a sum of each promotion's own part is
    # taken here, so an order inside two promotions could not repeat any other amount.
    "promotions": f"""
        SELECT {{keys}} COUNT(*) AS row_count,
               SUM({_paise('l.list_price')} * l.qty * pr.discount_pct) AS promo_discount
        FROM order_lines l{_LINE_JOINS}
        JOIN promotions pr ON pr.region_id = o.region_id AND o.order_date BETWEEN pr.start_date AND pr.end_date
        WHERE o.order_date BETWEEN :start AND :end {{where}} {{group}}""",
    "targets": f"""
        SELECT {{keys}} COUNT(*) AS row_count, SUM({_paise('t.revenue_target')}) AS target
        FROM targets t WHERE t.month BETWEEN :first_month AND :last_month {{where}} {{group}}""",
}


@dataclass
class Components:
    """Building blocks for one group. Money is in rupees."""

    gross: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)
    line_revenue: Decimal = Decimal(0)
    line_cogs: Decimal = Decimal(0)
    refunds: Decimal = Decimal(0)
    cogs_reversed: Decimal = Decimal(0)
    freight: Decimal = Decimal(0)
    promo_discount: Decimal = Decimal(0)
    target: Decimal = Decimal(0)
    units: int = 0
    orders: int = 0
    returns: int = 0
    units_returned: int = 0
    target_months: int = 0

    @property
    def net_revenue(self) -> Decimal:
        return self.line_revenue - self.refunds

    @property
    def net_cogs(self) -> Decimal:
        return self.line_cogs - self.cogs_reversed

    def add(self, other: Components) -> None:
        for field in fields(self):
            setattr(self, field.name, getattr(self, field.name) + getattr(other, field.name))


def _component(source: str, row: dict) -> Components:
    def money(name: str) -> Decimal:
        return Decimal(str(row[name] or 0)) / 100

    if source == "lines":
        return Components(
            gross=money("gross"), discount=money("discount"), line_revenue=money("line_revenue"),
            line_cogs=money("line_cogs"), units=row["units"], orders=row["orders"],
        )
    if source == "returns":
        return Components(
            refunds=money("refunds"), cogs_reversed=money("cogs_reversed"), returns=row["row_count"],
            units_returned=row["units_returned"],
        )
    if source == "freight":
        return Components(freight=money("freight"))
    if source == "promotions":
        return Components(promo_discount=money("promo_discount") / 100)
    return Components(target=money("target"), target_months=row["row_count"])


def check_supported(source: str, names: list[str], what: str) -> None:
    for name in names:
        if name in DIMENSIONS[source]:
            continue
        reason = {
            "freight": "freight is stored per order, and no approved rule splits it across products",
            "targets": "targets are set only by region and month",
        }.get(source, "the approved definitions and stored fields do not support it")
        raise UnsupportedRequestError(f"{what} cannot be reported by {name.replace('_', ' ')}: {reason}.")


def read_source(
    db: Database, source: str, period: Period, filters: Filters, group_by: tuple[str, ...], what: str
) -> tuple[dict[Key, Components], str]:
    """Read one source, grouped. Groups without rows are absent, never zero."""
    columns = DIMENSIONS[source]
    active = filters.active()
    check_supported(source, [*active, *group_by], what)

    params: dict[str, str] = (
        {"first_month": period.months()[0], "last_month": period.months()[-1]}
        if source == "targets"
        else {"start": period.start.isoformat(), "end": period.end.isoformat()}
    )
    where = ""
    for name, values in active.items():
        marks = []
        for i, value in enumerate(values):
            params[f"{name}_{i}"] = value
            marks.append(f":{name}_{i}")
        where += f" AND {columns[name]} IN ({', '.join(marks)})"
    keys = "".join(f"{columns[name]} AS key_{i}, " for i, name in enumerate(group_by))
    group = "GROUP BY " + ", ".join(columns[name] for name in group_by) if group_by else ""

    rows, query_id = db.query(f"read_{source}", _SQL[source].format(keys=keys, where=where, group=group), params)
    found = {
        tuple(row[f"key_{i}"] for i in range(len(group_by))): _component(source, row)
        for row in rows
        if row["row_count"]
    }
    return found, query_id


def read_components(
    db: Database, sources: tuple[str, ...], period: Period, filters: Filters, group_by: tuple[str, ...], what: str
) -> tuple[dict[Key, Components], tuple[str, ...]]:
    """Read several sources separately and combine them by group."""
    for source in sources:
        check_supported(source, [*filters.active(), *group_by], what)
    combined: dict[Key, Components] = {}
    query_ids = []
    for source in sources:
        found, query_id = read_source(db, source, period, filters, group_by, what)
        query_ids.append(query_id)
        for key, part in found.items():
            combined.setdefault(key, Components()).add(part)
    return combined, tuple(query_ids)
