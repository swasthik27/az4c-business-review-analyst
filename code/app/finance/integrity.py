"""Checks that the source data supports the calculations.

A blocking problem would make totals wrong, for example a duplicate order ID
that repeats order lines in a join. Other findings are reported, not hidden.
"""
from __future__ import annotations

from app.contracts import CheckResult
from app.data.database import Database

_DUPLICATES = "SELECT COUNT(*) AS n FROM (SELECT 1 FROM {table} GROUP BY {key} HAVING COUNT(*) > 1)"
_UNIQUE = {
    "regions": "region_id", "customers": "customer_id", "products": "product_id", "orders": "order_id",
    "order_lines": "order_id, line_no", "returns": "return_id", "promotions": "promo_id",
    "targets": "region_id, month",
}
_ORPHANS = """
    SELECT COUNT(*) AS n FROM {child} a LEFT JOIN {parent} b ON {on} WHERE b.{key} IS NULL"""

_BLOCKING: dict[str, str] = {
    **{f"unique_{t}": _DUPLICATES.format(table=t, key=k) for t, k in _UNIQUE.items()},
    "lines_have_orders": _ORPHANS.format(
        child="order_lines", parent="orders", on="a.order_id = b.order_id", key="order_id"),
    "lines_have_products": _ORPHANS.format(
        child="order_lines", parent="products", on="a.product_id = b.product_id", key="product_id"),
    "orders_have_customers": _ORPHANS.format(
        child="orders", parent="customers", on="a.customer_id = b.customer_id", key="customer_id"),
    "orders_have_regions": _ORPHANS.format(
        child="orders", parent="regions", on="a.region_id = b.region_id", key="region_id"),
    "returns_have_lines": _ORPHANS.format(
        child="returns", parent="order_lines", on="a.order_id = b.order_id AND a.line_no = b.line_no",
        key="order_id"),
    "line_values_present": """
        SELECT COUNT(*) AS n FROM order_lines WHERE qty IS NULL OR qty <= 0 OR list_price IS NULL
        OR discount_amount IS NULL OR net_revenue IS NULL OR cogs IS NULL""",
    "order_values_present": "SELECT COUNT(*) AS n FROM orders WHERE order_date IS NULL OR freight_cost IS NULL",
    "return_values_present": """
        SELECT COUNT(*) AS n FROM returns WHERE return_date IS NULL OR qty IS NULL OR refund_amount IS NULL
        OR cogs_reversed IS NULL OR return_reason IS NULL""",
}
_REPORTED: dict[str, str] = {
    "line_revenue_is_gross_less_discount": """
        SELECT COUNT(*) AS n FROM order_lines
        WHERE ABS(list_price * qty - discount_amount - net_revenue) > 0.011""",
    "damaged_returns_reverse_no_cost": """
        SELECT COUNT(*) AS n FROM returns WHERE return_reason = 'damaged' AND cogs_reversed <> 0""",
    "returns_not_before_order": """
        SELECT COUNT(*) AS n FROM returns r JOIN orders o ON o.order_id = r.order_id
        WHERE r.return_date < o.order_date""",
    "returned_quantity_within_sold": """
        SELECT COUNT(*) AS n FROM (
            SELECT l.qty AS sold, SUM(r.qty) AS returned FROM returns r
            JOIN order_lines l ON l.order_id = r.order_id AND l.line_no = r.line_no
            GROUP BY r.order_id, r.line_no) WHERE returned > sold""",
    "promotions_do_not_overlap": """
        SELECT COUNT(*) AS n FROM promotions a JOIN promotions b
        ON a.region_id = b.region_id AND a.promo_id < b.promo_id
        AND a.start_date <= b.end_date AND b.start_date <= a.end_date""",
    "promotional_part_within_discount": """
        SELECT COUNT(*) AS n FROM order_lines l JOIN orders o ON o.order_id = l.order_id
        JOIN promotions pr ON pr.region_id = o.region_id AND o.order_date BETWEEN pr.start_date AND pr.end_date
        WHERE l.list_price * l.qty * pr.discount_pct / 100 > l.discount_amount + 0.011""",
}


def run_integrity_checks(db: Database) -> tuple[CheckResult, ...]:
    out = []
    for name, sql in (_BLOCKING | _REPORTED).items():
        rows, _ = db.query(f"integrity_{name}", sql)
        count = rows[0]["n"]
        out.append(CheckResult(name=name, passed=count == 0, detail=f"{count} record(s) break this rule"))
    return tuple(out)


def blocking_problems(checks: tuple[CheckResult, ...]) -> list[CheckResult]:
    return [c for c in checks if not c.passed and c.name in _BLOCKING]
