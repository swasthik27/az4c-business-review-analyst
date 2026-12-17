"""Chooses charts that the returned figures support, and describes them as Vega-Lite specifications."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from dashboard.runview import Fig, metric_name

BLUE, RED, GREY = "#257de0", "#ec4647", "#8a8f98"
INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
MAX_BARS = 15
_KINDS = {"Level": GREY, "Raises": BLUE, "Lowers": RED}


@dataclass(frozen=True)
class Chart:
    title: str
    note: str
    spec: dict[str, Any]
    table: list[dict[str, str]]
    """The same content as text, for readers who prefer or need a table."""


def build_charts(figures: list[Fig], names: dict[str, str]) -> list[Chart]:
    """At most one chart of each kind. An empty list means the figures do not form a comparison."""
    if chart := _bridge(figures, names):
        return [chart]
    found = (_target(figures, names), _contributions(figures, names), _ranking(figures, names), _periods(figures, names))
    return [c for c in found if c]


def _row(label: str, start: Decimal, end: Decimal, kind: str, text: str) -> dict[str, Any]:
    return {"label": label, "start": float(start), "end": float(end), "kind": kind, "text": text,
            "tip": float(max(start, end))}


def _spec(rows: list[dict[str, Any]], unit: str | None, legend: bool) -> dict[str, Any]:
    axis: dict[str, Any] = {"grid": True, "gridColor": GRID, "domain": False, "ticks": False, "tickCount": 5,
                            "labelColor": MUTED, "titleColor": MUTED, "titleFontWeight": "normal"}
    title = {"percent": "Percent", "percentage_points": "Percentage points", "count": "Count"}.get(unit or "", "Value")
    if unit == "INR":
        axis["labelExpr"], title = "format(datum.value / 100000, ',.1f')", "₹ lakh"
    kinds = [k for k in _KINDS if any(r["kind"] == k for r in rows)]
    y = {"field": "label", "type": "nominal", "sort": None, "title": None,
         "axis": {"labelColor": INK, "domainColor": AXIS, "ticks": False, "labelLimit": 260, "labelPadding": 8}}
    low, high = min(0, *(r["start"] for r in rows), *(r["end"] for r in rows)), max(0, *(r["tip"] for r in rows))
    room = (high - low or 1) * 0.22  # space for the value labels
    return {
        "data": {"values": rows}, "height": max(120, 40 * len(rows)), "config": {"view": {"stroke": None}},
        "layer": [
            {"mark": {"type": "bar", "size": 20, "cornerRadius": 2},
             "encoding": {
                 "y": y,
                 "x": {"field": "start", "type": "quantitative", "title": title, "axis": axis,
                       "scale": {"domain": [low, high + room], "nice": False}},
                 "x2": {"field": "end"},
                 "color": {"field": "kind", "type": "nominal", "title": None,
                           "scale": {"domain": kinds, "range": [_KINDS[k] for k in kinds]},
                           "legend": {"orient": "top", "labelColor": MUTED} if legend else None},
                 "tooltip": [{"field": "label", "title": "Item"}, {"field": "text", "title": "Value"}]}},
            {"mark": {"type": "text", "align": "left", "dx": 6, "color": INK, "fontSize": 12},
             "encoding": {"y": y, "x": {"field": "tip", "type": "quantitative"}, "text": {"field": "text"}}},
        ],
    }


def _table(items: list[tuple[str, Fig]]) -> list[dict[str, str]]:
    return [{"Item": label, "Value": f.text, "Period": f.period} for label, f in items]


def _signed(figure: Fig) -> str:
    return f"+{figure.text}" if figure.value > 0 else figure.text


def _bridge(figures: list[Fig], names: dict[str, str]) -> Chart | None:
    effects = [f for f in figures if "_effect_" in f.metric]
    if not effects:
        return None
    period, _, baseline = effects[0].period.partition(" vs ")
    prefix = effects[0].metric.partition("_effect_")[0]
    metric = {"gross_margin": "gross_margin_pct"}.get(prefix, prefix)
    level = {f.period: f for f in figures if f.metric == metric and f.scope == effects[0].scope}
    if period not in level or baseline not in level:
        return None
    shown = sorted((f for f in effects if f.value), key=lambda f: -abs(f.value))
    unchanged = [metric_name(f.metric).lower() for f in effects if not f.value]
    first, last = level[baseline], level[period]
    rows, position = [_row(baseline, Decimal(0), first.value, "Level", first.text)], first.value
    for f in shown:
        rows.append(_row(metric_name(f.metric), position, position + f.value, "Raises" if f.value > 0 else "Lowers",
                         _signed(f)))
        position += f.value
    rows.append(_row(period, Decimal(0), last.value, "Level", last.text))
    note = f"No effect: {', '.join(unchanged)}. " if unchanged else ""
    if position != last.value:
        note += "The effects are rounded, so their total can differ slightly from the change."
    return Chart(
        f"What changed {metric_name(metric).lower()}: {first.scope_text(names)}, {period} against {baseline}", note.strip(),
        _spec(rows, first.unit, legend=True),
        _table([(baseline, first), *((metric_name(f.metric), f) for f in effects), (period, last)]))


def _target(figures: list[Fig], names: dict[str, str]) -> Chart | None:
    targets = [f for f in figures if f.metric == "revenue_target"]
    if len(targets) != 1:
        return None
    target = targets[0]
    actual = next((f for f in figures
                   if (f.metric, f.period, f.scope) == ("net_revenue", target.period, target.scope)), None)
    if actual is None:
        return None
    rows = [_row("Actual", Decimal(0), actual.value, "Raises", actual.text),
            _row("Target", Decimal(0), target.value, "Level", target.text)]
    return Chart(f"Net revenue against target: {target.scope_text(names)}, {target.period}", "",
                 _spec(rows, "INR", legend=False), _table([("Actual", actual), ("Target", target)]))


def _contributions(figures: list[Fig], names: dict[str, str]) -> Chart | None:
    parts = [f for f in figures if f.metric.endswith("_contribution")]
    if len(parts) < 2:
        return None
    return _bars(parts, names, f"{metric_name(parts[0].metric)} to the change: {parts[0].period}", signed=True)


def _ranking(figures: list[Fig], names: dict[str, str]) -> Chart | None:
    """Several regions, channels and so on, for one measure and period."""
    for lead in figures:
        if lead.metric.endswith("_contribution"):
            continue
        peers = [f for f in figures if (f.metric, f.period) == (lead.metric, lead.period)]
        if len({tuple(f.scope.items()) for f in peers}) >= 2:
            return _bars(peers, names, f"{metric_name(lead.metric)}: {lead.period}", signed=False)
    return None


def _periods(figures: list[Fig], names: dict[str, str]) -> Chart | None:
    """One measure in two periods, earlier one first."""
    for change in figures:
        if not change.metric.endswith("_change"):
            continue
        later, _, earlier = change.period.partition(" vs ")
        metric = change.metric.removesuffix("_change")
        level = {f.period: f for f in figures if f.metric == metric and f.scope == change.scope}
        if earlier in level and later in level:
            pair = [(p, level[p]) for p in (earlier, later)]
            rows = [_row(p, Decimal(0), f.value, "Raises" if f.value >= 0 else "Lowers", f.text) for p, f in pair]
            return Chart(f"{metric_name(metric)}: {change.scope_text(names)}", f"Change: {_signed(change)}",
                         _spec(rows, change.unit if metric != "gross_margin_pct" else "percent", legend=False), _table(pair))
    return None


def _bars(items: list[Fig], names: dict[str, str], title: str, signed: bool) -> Chart:
    shared = set.intersection(*(set(f.scope.items()) for f in items))

    def label(f: Fig) -> str:
        own = [names.get(i, i) for kind, ids in f.scope.items() if (kind, ids) not in shared for i in ids]
        return ", ".join(own) or f.scope_text(names)

    common = ", ".join(names.get(i, i) for _, ids in sorted(shared) for i in ids)
    rows = [_row(label(f), Decimal(0), f.value, "Raises" if f.value >= 0 else "Lowers", _signed(f) if signed else f.text)
            for f in items[:MAX_BARS]]
    note = f"The first {MAX_BARS} of {len(items)} are shown. The table has all of them." if len(items) > MAX_BARS else ""
    return Chart(re.sub(r": ", f": {common}, ", title, count=1) if common else title, note,
                 _spec(rows, items[0].unit, legend=False), _table([(label(f), f) for f in items]))
