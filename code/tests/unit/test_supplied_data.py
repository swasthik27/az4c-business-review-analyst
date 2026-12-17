"""The engine on the supplied data pack.

Expected answers come from samples/expected, or from a separate calculation
over the CSV files below. No figure is typed into this file.
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
from collections import defaultdict
from decimal import Decimal as D

import pytest
from tests.conftest import open_all

from app.config import CODE_DIR
from app.contracts import ComparisonRequest, Filters, MetricRequest
from app.errors import UnsupportedRequestError
from app.finance.metrics import DEFINITIONS

SAMPLES = {
    "UC2-S01": MetricRequest(metric="gross_margin_pct", period="August 2026", filters=Filters(region=("R2",))),
    "UC2-S02": MetricRequest(metric="net_revenue", period="July 2026"),
    "UC2-S03": MetricRequest(metric="net_revenue", period="Q1 FY27", group_by=("channel",), limit=1),
    "UC2-S04": MetricRequest(metric="net_revenue", period="September 2026", filters=Filters(region=("R4",))),
}


def expected_file(settings, case_id):
    return json.loads((settings.data_dir / "samples" / "expected" / f"{case_id}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def reference(settings):
    """Region and month totals from the CSV files, sharing no code with the application."""
    def read(name):
        with open(settings.data_dir / "data" / "csv" / f"{name}.csv", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    orders = {o["order_id"]: o for o in read("orders")}
    offers = read("promotions")
    out = defaultdict(lambda: defaultdict(D))
    for o in orders.values():
        out[o["region_id"], o["order_date"][:7]]["freight"] += D(o["freight_cost"])
        out[o["region_id"], o["order_date"][:7]]["orders"] += 1
    for x in read("order_lines"):
        o = orders[x["order_id"]]
        t = out[o["region_id"], o["order_date"][:7]]
        gross = int(x["qty"]) * D(x["list_price"])
        t["gross"] += gross
        t["discount"] += D(x["discount_amount"])
        t["revenue"] += D(x["net_revenue"])
        t["cogs"] += D(x["cogs"])
        t["units"] += int(x["qty"])
        for p in offers:
            if p["region_id"] == o["region_id"] and p["start_date"] <= o["order_date"] <= p["end_date"]:
                t["promo"] += gross * D(p["discount_pct"]) / 100
    for r in read("returns"):
        t = out[orders[r["order_id"]]["region_id"], r["return_date"][:7]]
        t["revenue"] -= D(r["refund_amount"])
        t["cogs"] -= D(r["cogs_reversed"])
        t["refunds"] += D(r["refund_amount"])
    for row in read("targets"):
        out[row["region_id"], row["month"]]["target"] += D(row["revenue_target"])
    return out


@pytest.mark.parametrize("case_id", SAMPLES)
def test_samples(real, settings, case_id):
    result = real.engine.compute(SAMPLES[case_id])
    figure = result.rows[0].figures[0]
    expected = expected_file(settings, case_id)
    for wanted in expected["key_numbers"]:
        print(f"{case_id}: expected {wanted['value']}, calculated {figure.value}")
        assert abs(figure.value - D(str(wanted["value"]))) <= D(str(wanted["tolerance"]))
    assert set(expected["must_cite"]) <= set(result.tables)
    assert all(c.passed for c in real.verifier.metric(result))


def test_sample_without_data(real, settings):
    """S05 asks for margin by salesperson, which no table stores."""
    assert expected_file(settings, "UC2-S05")["reason_code"] == ["DATA_NOT_AVAILABLE"]
    assert UnsupportedRequestError.reason_code == "DATA_NOT_AVAILABLE"
    assert not real.catalogue.has_field("salesperson")


CHECKS = {
    "gross_sales": lambda t: t["gross"],
    "discounts": lambda t: t["discount"],
    "net_revenue": lambda t: t["revenue"],
    "net_cogs": lambda t: t["cogs"],
    "gross_margin_pct": lambda t: (t["revenue"] - t["cogs"]) / t["revenue"] * 100,
    "contribution_margin": lambda t: t["revenue"] - t["cogs"] - t["freight"],
    "revenue_vs_target": lambda t: t["revenue"] - t["target"],
    "promotion_cost": lambda t: t["promo"],
    "refunds": lambda t: t["refunds"],
    "freight_cost": lambda t: t["freight"],
    "order_count": lambda t: t["orders"],
    "units_sold": lambda t: t["units"],
}


@pytest.mark.parametrize("metric", CHECKS)
def test_every_region_and_month_matches_the_csv_files(real, reference, metric):
    """All 90 region-months, for each metric."""
    compared = 0
    for text in ("FY26", "FY27 YTD"):
        result = real.engine.compute(MetricRequest(metric=metric, period=text, group_by=("region", "month")))
        for row in result.rows:
            expected = CHECKS[metric](reference[row.group["region"], row.group["month"]])
            assert abs(row.figures[0].exact - expected) < D("0.001"), row.group
            compared += 1
    if metric == "promotion_cost":
        assert compared == sum(1 for t in reference.values() if t["promo"])
    elif metric == "refunds":
        assert compared == sum(1 for t in reference.values() if t["refunds"])
    else:
        assert compared == 90


@pytest.mark.parametrize("metric", DEFINITIONS)
def test_second_calculation_agrees_for_groups(real, metric):
    groupings = [(), ("region",), ("channel",), ("category", "region"), ("product",), ("month",), ("customer",)]
    checked = 0
    for group_by in groupings:
        for text in ("September 2026", "Q1 FY27", "2026-08-25 to 2026-09-07"):
            try:
                result = real.engine.compute(MetricRequest(metric=metric, period=text, group_by=group_by))
            except UnsupportedRequestError:
                continue
            failed = [c for c in real.verifier.metric(result) if not c.passed]
            assert not failed, failed[:3]
            checked += 1
    assert checked


def test_regions_add_up_to_the_company(real):
    for metric, definition in DEFINITIONS.items():
        if definition.additive:
            for text in ("FY26", "Q2 FY27", "July 2026"):
                check = real.verifier.regions_add_up(metric, text)
                assert check.passed, check


def test_every_monthly_margin_change_reconciles(real):
    months = [f"2025-{m:02d}" for m in range(5, 13)] + [f"2026-{m:02d}" for m in range(1, 10)]
    for region in ("R1", "R2", "R3", "R4", "R5"):
        for month in months:
            bridge = real.engine.margin_bridge(month, filters=Filters(region=(region,)))
            assert abs(sum(e.figure.exact for e in bridge.effects) - bridge.comparison.change.exact) < D("1e-15")
            assert abs(bridge.rounding_difference) <= D("0.1")


def test_revenue_contributions_add_up(real):
    for by in ("region", "channel", "product", "category", "customer"):
        result = real.engine.compare(
            ComparisonRequest(metric="net_revenue", period="Q2 FY27", contribution_by=by))
        assert all(c.passed for c in real.verifier.comparison(result))


def test_supplied_data_passes_every_source_check(real):
    assert [c for c in real.engine.source_checks if not c.passed] == []


def test_answers_follow_the_data(settings, tmp_path):
    """Doubling one region's sales in a copy must double the answer: nothing is hardcoded."""
    copy = tmp_path / "changed.sqlite"
    shutil.copy(settings.database_path, copy)
    con = sqlite3.connect(copy)
    con.execute("""UPDATE order_lines SET list_price = list_price * 2, discount_amount = discount_amount * 2,
        net_revenue = net_revenue * 2 WHERE order_id IN (SELECT order_id FROM orders WHERE region_id = 'R4')""")
    con.execute("""UPDATE returns SET refund_amount = refund_amount * 2
        WHERE order_id IN (SELECT order_id FROM orders WHERE region_id = 'R4')""")
    con.commit()
    con.close()
    request = SAMPLES["UC2-S04"]
    original, changed = open_all(settings.database_path), open_all(copy)
    before = original.engine.compute(request).rows[0].figures[0].value
    after = changed.engine.compute(request).rows[0].figures[0].value
    original.db.close()
    changed.db.close()
    assert abs(after - 2 * before) < D("0.01")


def test_no_expected_answers_or_case_ids_in_runtime_code(settings):
    source = "\n".join(
        p.read_text(encoding="utf-8") for p in (CODE_DIR / "app").rglob("*.py") if p.name != "__main__.py")
    for case_id in (*SAMPLES, "UC2-S05"):
        assert case_id not in source
        for number in expected_file(settings, case_id)["key_numbers"]:
            assert str(number["value"]) not in source
    for known in ("P-101", "PR-11", "Festive Saver"):
        assert known not in source


def test_source_files_are_unchanged(settings, real):
    real.engine.compute(SAMPLES["UC2-S02"])
    listed = json.loads((settings.data_dir / "pack.json").read_text(encoding="utf-8"))["files"]
    changed = [
        name for name, digest in listed.items()
        if hashlib.sha256((settings.data_dir / name).read_bytes()).hexdigest() != digest
    ]
    assert changed == []
