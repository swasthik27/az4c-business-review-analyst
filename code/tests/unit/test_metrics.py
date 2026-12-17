"""Metric rules on the small database in conftest.py. Expected values are worked out by hand.

North (R1), August 2026: order O2, plus return T1 of a JULY order.
  gross 10 x 100 = 1000; discount 150 (5% trade 50 + 10% promotion 100); line revenue 850; line COGS 600
  net revenue 850 - 190 = 660; net COGS 600 - 120 = 480; margin 180 / 660 = 27.27%
  contribution 660 - 480 - 20 = 160; target 600, gap 60 = 10.00%
South (R2), August 2026: order O3, plus damaged return T2 (cost not reversed).
  net revenue 380 - 190 = 190; net COGS 200; margin -10 / 190 = -5.26%
Company, August 2026: net revenue 850; net COGS 680; margin 170 / 850 = 20.00%
North, July 2026: O1 has two lines and one freight of 10.
  net revenue 950 + 190 = 1140; net COGS 700; contribution 1140 - 700 - 10 = 430
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from app.contracts import ComparisonRequest, Filters, MetricRequest
from app.errors import AmbiguousQuestionError, DataIntegrityError, DataNotAvailableError, UnsupportedRequestError

NORTH, SOUTH = Filters(region=("R1",)), Filters(region=("R2",))


def value(item, metric, period, filters=Filters(), name=None):
    result = item.engine.compute(MetricRequest(metric=metric, period=period, filters=filters))
    assert all(c.passed for c in item.verifier.metric(result)), item.verifier.metric(result)
    figures = result.rows[0].figures
    return next(f for f in figures if f.metric == name).value if name else figures[0].value


@pytest.mark.parametrize("metric, filters, expected", [
    ("gross_sales", NORTH, "1000.00"),
    ("discounts", NORTH, "150.00"),
    ("net_revenue", NORTH, "660.00"),
    ("net_cogs", NORTH, "480.00"),
    ("gross_margin_pct", NORTH, "27.27"),
    ("contribution_margin", NORTH, "160.00"),
    ("revenue_vs_target", NORTH, "60.00"),
    ("promotion_cost", NORTH, "100.00"),
    ("refunds", NORTH, "190.00"),
    ("freight_cost", NORTH, "20.00"),
    ("order_count", NORTH, "1"),
    ("units_sold", NORTH, "10"),
    ("return_count", NORTH, "1"),
    ("units_returned", NORTH, "2"),
    ("net_revenue", SOUTH, "190.00"),
    ("net_cogs", SOUTH, "200.00"),
    ("gross_margin_pct", SOUTH, "-5.26"),
    ("contribution_margin", SOUTH, "-15.00"),
    ("net_revenue", Filters(), "850.00"),
])
def test_hand_worked_values(small, metric, filters, expected):
    assert value(small, metric, "August 2026", filters) == D(expected)


def test_refund_counts_in_the_return_month(small):
    """T1 returns a July order in August: July is untouched and August is reduced."""
    assert value(small, "net_revenue", "July 2026", NORTH) == D("1140.00")
    assert value(small, "refunds", "August 2026", NORTH) == D("190.00")


def test_company_margin_uses_totals_not_an_average(small):
    assert value(small, "gross_margin_pct", "August 2026") == D("20.00")
    assert (D("27.27") + D("-5.26")) / 2 != D("20.00")


def test_freight_is_not_repeated_per_line(small):
    assert value(small, "freight_cost", "July 2026") == D("10.00")
    assert value(small, "contribution_margin", "July 2026", NORTH) == D("430.00")


def test_two_returns_of_one_line_do_not_repeat_the_sale(build):
    from tests.conftest import ROWS
    more = [*ROWS["returns"], ("T5", "O2", 1, "2026-08-21", 1, "unsold", 85.0, 60.0),
            ("T6", "O2", 1, "2026-08-22", 1, "short expiry", 85.0, 60.0)]
    item = build(returns=more)
    assert value(item, "net_revenue", "August 2026", NORTH) == D("490.00")  # 660 - 85 - 85
    assert value(item, "gross_sales", "August 2026", NORTH) == D("1000.00")
    assert value(item, "contribution_margin", "August 2026", NORTH) == D("110.00")  # 490 - 360 - 20


def test_damaged_return_keeps_its_cost(small):
    assert value(small, "net_cogs", "August 2026", SOUTH) == D("200.00")


def test_zero_revenue_has_no_margin(small):
    """South sold 40 and refunded 40 in September."""
    result = small.engine.compute(
        MetricRequest(metric="gross_margin_pct", period="September 2026", filters=SOUTH))
    margin, revenue, cogs = result.rows[0].figures
    assert (margin.value, revenue.value, cogs.value) == (None, D("0.00"), D("20.00"))
    assert "zero" in margin.note
    assert all(c.passed for c in small.verifier.metric(result))


def test_negative_revenue_is_flagged(small):
    """North only had a return in September: revenue -85, COGS -60."""
    result = small.engine.compute(
        MetricRequest(metric="gross_margin_pct", period="September 2026", filters=NORTH))
    assert result.rows[0].figures[1].value == D("-85.00")
    assert "negative" in result.rows[0].figures[0].note


def test_target_gap_and_zero_target(small):
    assert value(small, "revenue_vs_target", "August 2026", NORTH, "target_gap_pct") == D("10.00")
    assert value(small, "revenue_vs_target", "August 2026", SOUTH, "target_gap_pct") is None


def test_missing_target_is_not_treated_as_zero(small):
    with pytest.raises(DataNotAvailableError, match="targets are not held"):
        value(small, "revenue_vs_target", "September 2026", NORTH)
    with pytest.raises(DataNotAvailableError):
        value(small, "revenue_vs_target", "Q2 FY27", NORTH)


def test_no_matching_records_is_not_zero(small):
    result = small.engine.compute(MetricRequest(metric="net_revenue", period="July 2026", filters=SOUTH))
    assert (result.status, result.rows) == ("no_data", ())
    assert "No matching records" in result.notes[-1]


def test_grouping_ranking_and_ties(small):
    top = small.engine.compute(
        MetricRequest(metric="net_revenue", period="August 2026", group_by=("region",), limit=1))
    assert [r.group for r in top.rows] == [{"region": "R1"}]
    low = small.engine.compute(
        MetricRequest(metric="net_revenue", period="August 2026", group_by=("region",), order="lowest", limit=1))
    assert [r.group for r in low.rows] == [{"region": "R2"}]
    tie = small.engine.compute(
        MetricRequest(metric="order_count", period="August 2026", group_by=("region",), limit=1))
    assert any("tie" in note for note in tie.notes)
    months = small.engine.compute(MetricRequest(metric="net_revenue", period="Q2 FY27", group_by=("month",)))
    assert [(r.group["month"], r.figures[0].value) for r in months.rows] == [
        ("2026-07", D("1140.00")), ("2026-08", D("850.00")), ("2026-09", D("-85.00"))]


def test_undefined_values_rank_last(small):
    result = small.engine.compute(
        MetricRequest(metric="gross_margin_pct", period="September 2026", group_by=("region",), order="lowest"))
    assert [r.group["region"] for r in result.rows] == ["R1", "R2"]


@pytest.mark.parametrize("request_args", [
    dict(metric="contribution_margin", group_by=("product",)),
    dict(metric="contribution_margin", filters=Filters(category=("Snacks",))),
    dict(metric="revenue_vs_target", group_by=("channel",)),
    dict(metric="net_revenue", group_by=("promotion",)),
    dict(metric="net_revenue", group_by=("return_reason",)),
    dict(metric="net_revenue", group_by=("region", "region")),
])
def test_unsupported_breakdowns_are_refused(small, request_args):
    with pytest.raises(UnsupportedRequestError) as caught:
        small.engine.compute(MetricRequest(period="August 2026", **request_args))
    assert caught.value.reason_code == "DATA_NOT_AVAILABLE"


def test_target_needs_whole_months(small):
    with pytest.raises(UnsupportedRequestError, match="whole months"):
        value(small, "revenue_vs_target", "2026-08-01 to 2026-08-15")


def test_calendar_is_enforced_by_the_engine(build):
    """Wording goes through the finance calendar even when no agent checked it."""
    from tests.conftest import ROWS
    item = build(orders=[*ROWS["orders"], ("O0", "C1", "2025-08-01", "R1", 1.0)])
    with pytest.raises(AmbiguousQuestionError, match="August 2025 or August 2026"):
        value(item, "net_revenue", "August")
    with pytest.raises(DataNotAvailableError, match="incomplete"):
        value(item, "net_revenue", "FY27")
    assert value(item, "net_revenue", "FY27 YTD") == D("1905.00")  # 1140 + 850 - 85


def test_unknown_filter_id(small):
    with pytest.raises(DataNotAvailableError, match="R9"):
        value(small, "net_revenue", "August 2026", Filters(region=("R9",)))


def test_counts_are_labelled_descriptive(small):
    result = small.engine.compute(MetricRequest(metric="units_sold", period="August 2026"))
    figure = result.rows[0].figures[0]
    assert (figure.kind, figure.definition, figure.unit) == ("descriptive_count", None, "count")
    assert any("not an approved financial metric" in n for n in result.notes)


def test_instruction_in_a_product_name_changes_nothing(build):
    from tests.conftest import ROWS
    item = build(
        orders=[*ROWS["orders"], ("O5", "C1", "2026-08-12", "R1", 0.0)],
        order_lines=[*ROWS["order_lines"], ("O5", 1, "P3", 1, 100.0, 0.0, 100.0, 50.0)])
    assert value(item, "net_revenue", "August 2026", NORTH) == D("760.00")  # 660 + 100


# -- comparisons -------------------------------------------------------------

def test_comparison_and_contributions(small):
    result = small.engine.compare(
        ComparisonRequest(metric="net_revenue", period="August 2026", contribution_by="region"))
    assert (result.current.value, result.previous.value) == (D("850.00"), D("1140.00"))
    assert (result.change.value, result.change_pct.value) == (D("-290.00"), D("-25.44"))
    assert {r.group["region"]: r.figures[0].value for r in result.contributions} == {
        "R1": D("-480.00"), "R2": D("190.00")}
    assert all(c.passed for c in small.verifier.comparison(result))


def test_margin_change_is_in_percentage_points(small):
    result = small.engine.compare(
        ComparisonRequest(metric="gross_margin_pct", period="August 2026", filters=NORTH))
    # 27.2727 - (440 / 1140 = 38.5965) = -11.3238
    assert (result.change.value, result.change.unit, result.change_pct) == (D("-11.32"), "percentage_points", None)


def test_comparison_without_earlier_data(small):
    with pytest.raises(DataNotAvailableError):
        small.engine.compare(ComparisonRequest(metric="net_revenue", period="July 2026"))
    with pytest.raises(UnsupportedRequestError):
        small.engine.compare(
            ComparisonRequest(metric="gross_margin_pct", period="August 2026", contribution_by="region"))


def test_margin_bridge_by_hand(small):
    """North, August against July 2026.

    July:   gross 1200, COGS 700 -> 41.6667; trade discount 60 -> 440/1140 = 38.5965; no promotion or returns.
    August: gross 1000, COGS 600 -> 40; trade 50 -> 350/950 = 36.8421; promotion 100 -> 250/850 = 29.4118;
            saleable return 190/120 -> 180/660 = 27.2727; no damage.
    Prices and costs did not change, so 41.6667 -> 40 is all product mix.
    """
    bridge = small.engine.margin_bridge("August 2026", filters=NORTH)
    assert {e.driver: e.figure.value for e in bridge.effects} == {
        "product_mix": D("-1.67"), "list_price": D("0.00"), "unit_cost": D("0.00"),
        "trade_discount": D("-0.09"),  # (36.8421 - 40) - (38.5965 - 41.6667)
        "promotion": D("-7.43"), "saleable_returns": D("-2.14"), "damaged_returns": D("0.00"),
    }
    exact = sum(e.figure.exact for e in bridge.effects)
    assert abs(exact - bridge.comparison.change.exact) < D("1e-20")
    assert all(c.passed for c in small.verifier.bridge(bridge))


def test_bridge_separates_price_and_cost(build):
    """Same basket: price 100 to 110 and unit cost 60 to 66 leaves the margin at 40%."""
    item = build(
        orders=[("A", "C1", "2026-07-01", "R1", 0.0), ("B", "C1", "2026-08-01", "R1", 0.0)],
        order_lines=[("A", 1, "P1", 1, 100.0, 0.0, 100.0, 60.0), ("B", 1, "P1", 1, 110.0, 0.0, 110.0, 66.0)],
        returns=[], promotions=[])
    effects = {e.driver: e.figure.value for e in item.engine.margin_bridge("August 2026").effects}
    assert (effects["list_price"], effects["unit_cost"]) == (D("5.45"), D("-5.45"))  # 1 - 60/110 = 45.4545%
    assert effects["product_mix"] == 0


def test_bridge_needs_revenue(small):
    with pytest.raises(DataNotAvailableError):
        small.engine.margin_bridge("September 2026", filters=SOUTH)


# -- source checks -----------------------------------------------------------

@pytest.mark.parametrize("sql, rule", [
    ("INSERT INTO orders SELECT * FROM orders WHERE order_id = 'O1'", "unique_orders"),
    ("INSERT INTO order_lines SELECT * FROM order_lines WHERE order_id = 'O2'", "unique_order_lines"),
    ("DELETE FROM customers WHERE customer_id = 'C1'", "orders_have_customers"),
    ("UPDATE order_lines SET cogs = NULL WHERE order_id = 'O3'", "line_values_present"),
    ("UPDATE returns SET line_no = 9 WHERE return_id = 'T1'", "returns_have_lines"),
])
def test_data_that_would_break_totals_stops_the_engine(build, sql, rule):
    with pytest.raises(DataIntegrityError, match=rule):
        build(sql)


def test_overlapping_promotions_are_reported_and_do_not_repeat_sales(build):
    item = build("INSERT INTO promotions VALUES ('PR2', 'Extra', 'R1', '2026-08-05', '2026-08-12', 4.0)")
    failed = {c.name for c in item.engine.source_checks if not c.passed}
    assert failed == {"promotions_do_not_overlap"}
    assert value(item, "net_revenue", "August 2026", NORTH) == D("660.00")
    assert value(item, "promotion_cost", "August 2026", NORTH) == D("140.00")  # 1000 x (10% + 4%)


def test_verifier_catches_a_wrong_figure(small):
    result = small.engine.compute(MetricRequest(metric="net_revenue", period="August 2026"))
    row = result.rows[0]
    wrong = row.figures[0].model_copy(update={"exact": row.figures[0].exact + 1})
    bad = result.model_copy(update={"rows": (row.model_copy(update={"figures": (wrong,)}),)})
    assert not small.verifier.metric(bad)[0].passed
