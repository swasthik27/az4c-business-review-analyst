"""The tools agents may use, who may use each one, and the evidence they produce.

Agents never receive a database connection, a file path or free-form SQL. They
name a tool and simple arguments; code checks the permission, the arguments and
the question, then runs the deterministic engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.agents.contracts import InsightsCall, MetricCall, RulesCall
from app.contracts import (
    ChangeBridge, ComparisonRequest, ComparisonResult, Figure, Filters, MetricRequest, MetricResult,
)
from app.data.database import Database
from app.drivers import meaning
from app.errors import AppError, DataNotAvailableError, ToolPermissionError, UnsupportedRequestError
from app.finance.metrics import MetricEngine, figure_id
from app.finance.periods import Period
from app.notes import claims_in
from app.question import QuestionFrame, RequestGrounder
from app.runlog import RunLog
from app.tools.catalogue import Catalogue
from app.tools.documents import CALENDAR_SECTION, Documents
from app.tools.untrusted import for_model, looks_like_instruction

PERMISSIONS: dict[str, frozenset[str]] = {
    "orchestrator": frozenset(),
    "finance_rules": frozenset({"get_policy_section", "get_data_catalogue", "resolve_period"}),
    "data_analytics": frozenset({"query_metric", "compare_periods", "explain_change"}),
    "business_insights": frozenset({"get_commentary", "get_promotions", "test_claim"}),
    "validation": frozenset(),
}
MAX_ROWS_SHOWN = 12


@dataclass(frozen=True)
class TestedClaim:
    claim: str
    region: str
    period: str
    verdict: str
    basis: str
    figures: tuple[str, ...]
    made_in_note: bool


@dataclass
class Evidence:
    """Everything a run has established. Only code adds to it."""

    figures: dict[str, Figure] = field(default_factory=dict)
    results: list[MetricResult | ComparisonResult | ChangeBridge] = field(default_factory=list)
    primary: MetricResult | ComparisonResult | ChangeBridge | None = None
    claims: list[TestedClaim] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    definitions: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    policy_text: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    meanings: dict[str, str] = field(default_factory=dict)
    """What a driver's figure says in words, by figure_id."""
    calculations: list[str] = field(default_factory=list)
    """What the engine did for each request, in words, for the Validation Agent."""
    commentary: dict[str, str] = field(default_factory=dict)
    """Managers' notes read in this run. Untrusted."""
    note_claims: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    """Testable claims that code found in the notes, by region and period."""

    def alias(self, figure: Figure) -> str:
        """Short ID, such as F3, under which agents refer to a figure."""
        for alias, known in self.figures.items():
            if known.figure_id == figure.figure_id:
                return alias
        alias = f"F{len(self.figures) + 1}"
        self.figures[alias] = figure
        return alias

    def cite(self, target: list[str], *items: str) -> None:
        target.extend(i for i in items if i not in target)


class Toolbox:
    def __init__(
        self, db: Database, catalogue: Catalogue, engine: MetricEngine, documents: Documents, frame: QuestionFrame,
        promotions: list[dict], evidence: Evidence, log: RunLog,
    ) -> None:
        self._db = db
        self._catalogue = catalogue
        self._engine = engine
        self._documents = documents
        self._promotions = promotions
        self._log = log
        self.frame = frame
        self.evidence = evidence
        self.allow_supporting_metrics = False
        """Set by the orchestrator for explanations, where other measures may support the one asked about."""
        self._grounder = RequestGrounder(frame, catalogue, promotions)

    def call(self, agent: str, request: RulesCall | MetricCall | InsightsCall) -> dict[str, Any]:
        """Run one tool. Expected errors are logged and raised for the agent's loop to handle."""
        arguments = request.model_dump()
        previous_agent, self._db.trace.agent = self._db.trace.agent, agent
        try:
            if request.tool not in PERMISSIONS.get(agent, frozenset()):
                raise ToolPermissionError(f"{agent} may not use {request.tool}.")
            result = getattr(self, f"_{request.tool}")(request)
        except AppError as exc:
            self._log.add("tool_call", agent=agent, tool=request.tool, arguments=arguments,
                          status="refused" if isinstance(exc, ToolPermissionError) else "error",
                          detail=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._db.trace.agent = previous_agent
        self._log.add("tool_call", agent=agent, tool=request.tool, arguments=arguments, status="ok")
        return result

    def note_agent(self, agent: str) -> None:
        """Record that a specialist really ran, as opposed to being planned."""
        if not any(e["agent"] == agent for e in self._log.of("agent_started")):
            self._log.add("agent_started", agent=agent)

    # -- finance rules -------------------------------------------------------

    def _get_policy_section(self, request: RulesCall) -> dict[str, Any]:
        document, text = self._documents.section(request.argument)
        code = request.argument.strip().upper()
        self.evidence.cite(self.evidence.documents, document)
        if code != CALENDAR_SECTION:
            self.evidence.cite(self.evidence.definitions, code)
        self.evidence.policy_text[code] = text
        return {"section": code, "document": document, "text": text}

    def _get_data_catalogue(self, _request: RulesCall) -> dict[str, Any]:
        calendar = self._catalogue.calendar
        text = {
            "tables": {t.table: [c for c in t.columns if c != "is_synthetic"] for t in self._catalogue.tables()},
            "sales_data_from": calendar.data_start.isoformat(), "sales_data_to": calendar.data_end.isoformat(),
        }
        self.evidence.policy_text["DATA"] = str(text)
        return text

    def _resolve_period(self, request: RulesCall) -> dict[str, Any]:
        found = self._catalogue.calendar.resolve(request.argument)
        self.evidence.cite(self.evidence.documents, "finance_calendar")
        out = {
            "status": found.status, "period": found.period.label if found.period else None,
            "could_mean": [c.label for c in found.candidates], "note": found.note,
        }
        self.evidence.policy_text[f"PERIOD {request.argument}"] = str(out)
        return out

    # -- data analytics ------------------------------------------------------

    def _query_metric(self, request: MetricCall) -> dict[str, Any]:
        wanted = self._grounder.metric_request(request, self._must_match_question())
        result = self._engine.compute(wanted)
        if result.status == "no_data":
            raise DataNotAvailableError(result.notes[-1])
        self._record(result, result.tables, result.definitions, result.notes)
        if wanted.group_by:
            count = f"the {wanted.limit} {wanted.order}" if wanted.limit else "all"
            self.evidence.cite(self.evidence.calculations, (
                f"Calculated {wanted.metric} in {result.period.label} for every {' and '.join(wanted.group_by)} in scope, "
                f"ranked all of them {wanted.order} first, and returned {count}."))
        rows = [
            {**{k: for_model(v) for k, v in row.group.items()}, "figures": [self._show(f) for f in row.figures]}
            for row in result.rows[:MAX_ROWS_SHOWN]
        ]
        out = {"rows": rows, "notes": result.notes}
        if len(result.rows) > MAX_ROWS_SHOWN:
            out["not_shown"] = len(result.rows) - MAX_ROWS_SHOWN
        return out

    def _compare_periods(self, request: MetricCall) -> dict[str, Any]:
        result = self._engine.compare(self._grounder.comparison_request(request, self._must_match_question()))
        self._record(result, result.tables, result.definitions, result.notes)
        return self._show_comparison(result)

    def _explain_change(self, request: MetricCall) -> dict[str, Any]:
        wanted = self._grounder.comparison_request(request, self._must_match_question())
        bridge = self._engine.change_bridge(wanted.metric, wanted.period, wanted.baseline, wanted.filters)
        result = bridge.comparison
        tables = (*result.tables, *(("promotions",) if wanted.metric != "contribution_margin" else ()))
        self._record(bridge, tables, result.definitions, (*result.notes, *bridge.assumptions))
        self.evidence.cite(self.evidence.calculations, (
            f"The effects add up exactly to the change in {wanted.metric} before rounding. After rounding, their total "
            f"may differ slightly; here the difference is {bridge.rounding_difference}."))
        self._explain_drivers(bridge)
        out = self._show_comparison(result)
        out["effects_that_add_up_to_the_change"] = {
            e.driver: self._show(e.figure) for e in sorted(bridge.effects, key=lambda e: -abs(e.figure.value))}
        return out

    def _explain_drivers(self, bridge: ChangeBridge) -> None:
        self.evidence.meanings.update({e.figure.figure_id: meaning(e) for e in bridge.effects})

    def _must_match_question(self) -> bool:
        return self.evidence.primary is None or not self.allow_supporting_metrics

    def _record(self, result, tables, definitions, notes) -> None:
        self.evidence.results.append(result)
        if self.evidence.primary is None:
            self.evidence.primary = result
        self.evidence.cite(self.evidence.tables, *tables)
        self.evidence.cite(self.evidence.definitions, *definitions)
        self.evidence.cite(self.evidence.documents, "metric_definitions", "finance_calendar")
        self.evidence.cite(self.evidence.notes, *notes)

    def _show(self, figure: Figure) -> dict[str, Any]:
        out = {
            "id": self.evidence.alias(figure), "metric": figure.metric, "period": figure.period,
            "scope": {k: [for_model(i) for i in v] for k, v in figure.scope.items()} or "company",
            "value": None if figure.value is None else str(figure.value), "unit": figure.unit,
        }
        if figure.figure_id in self.evidence.meanings:
            out["meaning"] = self.evidence.meanings[figure.figure_id]
        elif figure.value and figure.metric.startswith("target_gap"):
            out["meaning"] = "above target: target met" if figure.value > 0 else "below target: target missed"
        elif figure.value and figure.metric.endswith(("_change", "_change_pct")):
            out["meaning"] = "rose" if figure.value > 0 else "fell"
        if figure.note:
            out["note"] = figure.note
        return out

    def _show_comparison(self, result: ComparisonResult) -> dict[str, Any]:
        figures = [result.current, result.previous, result.change, *([result.change_pct] if result.change_pct else [])]
        out: dict[str, Any] = {"figures": [self._show(f) for f in figures], "notes": result.notes}
        if result.contributions:
            out["contributions"] = [self._show(r.figures[0]) for r in result.contributions[:MAX_ROWS_SHOWN]]
        return out

    def show_all(self) -> list[dict[str, Any]]:
        return [self._show(f) for f in list(self.evidence.figures.values())]

    # -- business insights ---------------------------------------------------

    def allowed_periods(self) -> list[Period]:
        """Periods the insights agent may look at: those analysed, or those in the question."""
        primary = self.evidence.primary
        comparison = primary.comparison if isinstance(primary, ChangeBridge) else primary
        if isinstance(comparison, ComparisonResult):
            return [comparison.period, comparison.baseline]
        if isinstance(comparison, MetricResult):
            return [comparison.period]
        return list(self.frame.periods)

    def allowed_regions(self) -> list[str]:
        return list(self.frame.mentions.get("region", ())) or [e.id for e in self._catalogue.entities("region")]

    def _insight_scope(self, request: InsightsCall) -> tuple[str, Period]:
        if request.region not in self.allowed_regions():
            raise ToolPermissionError(
                f"Region '{request.region}' is outside this question. Use: {', '.join(self.allowed_regions())}.")
        for period in self.allowed_periods():
            if request.period == period.label:
                return request.region, period
        names = ", ".join(p.label for p in self.allowed_periods())
        raise ToolPermissionError(f"Period '{request.period}' is outside this question. Use: {names}.")

    def _get_commentary(self, request: InsightsCall) -> dict[str, Any]:
        region, period = self._insight_scope(request)
        name = next(e.name for e in self._catalogue.entities("region") if e.id == region)
        notes = []
        for month in period.months()[-3:]:
            try:
                citation, text = self._documents.commentary(name, month)
            except DataNotAvailableError:
                continue
            self.evidence.cite(self.evidence.documents, citation)
            if looks_like_instruction(text):
                self._log.add("untrusted_text", source=citation, detail="instruction-like text withheld from the models")
                self.evidence.cite(self.evidence.notes, (
                    f"The note {citation} contains text that tries to instruct an AI system. It was ignored."))
            self.evidence.commentary[citation] = for_model(text.split("\n*Synthetic")[0])
            notes.append({"source": citation, "untrusted_text": self.evidence.commentary[citation]})
            if len(period.months()) == 1:  # a monthly claim cannot be tested against a longer period
                self.evidence.note_claims[region, period.label] = claims_in(self.evidence.commentary[citation])
        if not notes:
            raise DataNotAvailableError(f"No manager's note is held for {region} in {period.label}.")
        return {"notes": notes, "claims_in_note": self.evidence.note_claims.get((region, period.label), [])}

    def test_remaining_claims(self) -> list[dict[str, Any]]:
        """Test what a note claims and the agent left untested, so that no claim goes unchecked."""
        tested = {(c.region, c.period, c.claim) for c in self.evidence.claims}
        return [
            self.call("business_insights", InsightsCall(tool="test_claim", region=region, period=period, claim=claim))
            for (region, period), claims in self.evidence.note_claims.items() for claim in claims
            if (region, period, claim) not in tested]

    def _get_promotions(self, request: InsightsCall) -> dict[str, Any]:
        region, period = self._insight_scope(request)
        running = [
            p for p in self._promotions if p["region_id"] == region
            and p["start_date"] <= period.end.isoformat() and p["end_date"] >= period.start.isoformat()
        ]
        self.evidence.cite(self.evidence.tables, "promotions")
        out = []
        for p in running:
            self.evidence.cite(self.evidence.documents, p["promo_id"])
            out.append({
                "id": p["promo_id"], "start": p["start_date"], "end": p["end_date"],
                "untrusted_brief": for_model(self._documents.promotion_brief(p["promo_id"]).split("\n*Synthetic")[0]),
            })
        return {"promotions": out}

    def _test_claim(self, request: InsightsCall) -> dict[str, Any]:
        region, period = self._insight_scope(request)
        if request.claim is None:
            raise UnsupportedRequestError("test_claim needs a claim.")
        filters = Filters(region=(region,))
        periods = self.allowed_periods()
        baseline = periods[1].label if len(periods) > 1 and period == periods[0] else "previous"
        verdict, basis, figures = self._assess(request.claim, period, baseline, filters)
        aliases = tuple(self.evidence.alias(f) for f in figures)
        in_note = request.claim in self.evidence.note_claims.get((region, period.label), [])
        tested = TestedClaim(request.claim, region, period.label, verdict, basis, aliases, in_note)
        if tested not in self.evidence.claims:
            self.evidence.claims.append(tested)
        return {
            "claim": request.claim, "region": region, "period": period.label, "verdict": verdict, "basis": basis,
            "made_in_note": in_note, "figures": [self._show(f) for f in figures],
        }

    def _assess(self, claim: str, period: Period, baseline: str, filters: Filters) -> tuple[str, str, list[Figure]]:
        def verdict(value, holds: bool) -> str:
            return "untestable" if value is None else "supported" if holds else "contradicted"

        if claim in ("target_met", "target_missed"):
            result = self._engine.compute(MetricRequest(metric="revenue_vs_target", period=period.label, filters=filters))
            self._support(result)
            gap = result.rows[0].figures[0]
            return verdict(gap.value, (gap.value >= 0) == (claim == "target_met")), "net revenue against target (M7)", list(
                result.rows[0].figures[:2])
        if claim == "new_customers_added":
            figure, earlier = self._new_customers(period, filters)
            if not earlier:
                return "untestable", "there is no earlier data to show who is new", []
            return verdict(figure.value, figure.value > 0), (
                "customers whose first recorded order falls in the period; customers who ordered before are not new"
            ), [figure]
        if claim in ("unit_costs_rose", "promotion_reduced_margin", "damaged_returns_rose"):
            bridge = self._engine.margin_bridge(period.label, baseline, filters)
            self._explain_drivers(bridge)
            self._support(bridge)
            driver = {"unit_costs_rose": "unit_cost", "promotion_reduced_margin": "promotion",
                      "damaged_returns_rose": "damaged_returns"}[claim]
            figure = next(e.figure for e in bridge.effects if e.driver == driver)
            return verdict(figure.value, figure.value < 0), (
                f"effect of {driver.replace('_', ' ')} on gross margin % against {bridge.comparison.baseline.label}"
            ), [figure]
        metric = "units_sold" if claim == "units_sold_rose" else "net_revenue"
        result = self._engine.compare(
            ComparisonRequest(metric=metric, period=period.label, baseline=baseline, filters=filters))
        self._support(result)
        rising = claim != "net_revenue_fell"
        holds = result.change.value > 0 if rising else result.change.value < 0
        return verdict(result.change.value, holds), f"change against {result.baseline.label}", [
            result.change, *([result.change_pct] if result.change_pct else [])]

    def _support(self, result) -> None:
        self.evidence.results.append(result)
        source = result.comparison if isinstance(result, ChangeBridge) else result
        self.evidence.cite(self.evidence.tables, *source.tables)
        self.evidence.cite(self.evidence.definitions, *source.definitions)
        self.evidence.cite(self.evidence.documents, "metric_definitions")

    def _new_customers(self, period: Period, filters: Filters) -> tuple[Figure, bool]:
        region = filters.region[0]
        rows, query_id = self._db.query("new_customers", """
            SELECT COUNT(*) AS n FROM (
                SELECT customer_id, MIN(order_date) AS first_order FROM orders
                WHERE region_id = :region GROUP BY customer_id)
            WHERE first_order BETWEEN :start AND :end""",
            {"region": region, "start": period.start.isoformat(), "end": period.end.isoformat()})
        self.evidence.cite(self.evidence.tables, "orders")
        count = rows[0]["n"]
        figure = Figure(
            figure_id=figure_id("new_customers", period.label, region), metric="new_customers", definition=None,
            kind="descriptive_count", value=count, exact=count, unit="count", period=period.label,
            scope={"region": (region,)}, query_ids=(query_id,))
        return figure, period.start > self._catalogue.calendar.data_start

    # -- names ---------------------------------------------------------------

    def display_name(self, item_id: str) -> str | None:
        """Name for the final text. A name holding instruction-like text is replaced by its ID."""
        for kind in ("region", "channel", "category", "brand", "product", "customer", "promotion"):
            for entity in self._catalogue.entities(kind):
                if entity.id == item_id:
                    if entity.flagged:
                        return f"{kind} {entity.id}" if entity.id != entity.name else kind
                    return entity.name
        return None
