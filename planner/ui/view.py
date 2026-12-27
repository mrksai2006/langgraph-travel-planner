"""View models for the Streamlit panels (architecture §10).

Each function turns planner output (events, itinerary, budget, review history) into plain
display rows so the panel logic is unit-tested without a browser.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol

from planner.config import Settings
from planner.graph.nodes import (
    BUDGET,
    BUDGET_ADJUST,
    DESTINATION_RESEARCH,
    FINALIZE,
    LOGISTICS_PLAN,
    LOGISTICS_PREPARE,
    NODE_AGENT,
    ORCHESTRATOR,
    PARSE_REQUEST,
    REVIEW,
    REVISION_ROUTER,
)
from planner.llm import KNOWN_ROLES, normalize_provider
from planner.observability.events import AgentEvent, AgentStep
from planner.schemas.budget import BudgetBreakdown, CostCategory
from planner.schemas.common import SEVERITY_RANK, ProvenanceKind, Severity, TransportMode
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.logistics import RouteLeg
from planner.schemas.places import Attraction, Restaurant
from planner.schemas.review import ReviewIssue, ReviewReport
from planner.services.logistics import trip_start_date

# ── Agents and nodes ──────────────────────────────────────────────────────

AGENT_LABELS: dict[str, str] = {
    "orchestrator": "Orchestrator",
    "research": "Destination Research",
    "logistics": "Logistics",
    "budget": "Budget",
    "review": "Review",
}

NODE_LABELS: dict[str, str] = {
    PARSE_REQUEST: "Parse request",
    ORCHESTRATOR: "Orchestrator",
    DESTINATION_RESEARCH: "Destination research",
    LOGISTICS_PREPARE: "Logistics prep",
    LOGISTICS_PLAN: "Logistics plan",
    BUDGET: "Budget",
    BUDGET_ADJUST: "Budget adjust",
    REVIEW: "Review",
    REVISION_ROUTER: "Revision router",
    FINALIZE: "Finalize",
}

STEP_MARKERS: dict[AgentStep, str] = {
    AgentStep.START: "▶",
    AgentStep.TOOL_CALL: "⚙",
    AgentStep.OUTPUT: "✓",
    AgentStep.REVISION: "↻",
    AgentStep.END: "■",
}


@dataclass
class TraceStep:
    """One execution of one graph node: its events from ``start`` to ``end``."""

    node: str
    iteration: int
    events: list[AgentEvent] = field(default_factory=list)

    @property
    def agent(self) -> str:
        return NODE_AGENT.get(self.node, self.node)

    @property
    def finished(self) -> bool:
        return any(e.step is AgentStep.END for e in self.events)

    @property
    def revised(self) -> bool:
        return any(e.step is AgentStep.REVISION for e in self.events)

    @property
    def latency_ms(self) -> int | None:
        return next(
            (e.latency_ms for e in reversed(self.events) if e.step is AgentStep.END),
            None,
        )

    @property
    def tool_calls(self) -> list[AgentEvent]:
        return [e for e in self.events if e.step is AgentStep.TOOL_CALL]

    @property
    def details(self) -> list[AgentEvent]:
        """Tool calls, outputs, and revisions: what the step did, minus start/end markers."""
        return [e for e in self.events if e.step not in {AgentStep.START, AgentStep.END}]

    @property
    def headline(self) -> str:
        for event in reversed(self.events):
            if event.step in {AgentStep.REVISION, AgentStep.OUTPUT}:
                return event.summary
        return "finished" if self.finished else "running…"

    @property
    def label(self) -> str:
        marker = "↻ " if self.revised else ""
        timing = f" ({self.latency_ms} ms)" if self.latency_ms is not None else ""
        name = NODE_LABELS.get(self.node, self.node)
        return f"{marker}{name} · iter {self.iteration} — {self.headline}{timing}"


class TraceBuilder:
    """Folds a stream of events into ``TraceStep``s, one per node execution."""

    def __init__(self) -> None:
        self.steps: list[TraceStep] = []
        self._open: dict[str, TraceStep] = {}

    def add(self, event: AgentEvent) -> tuple[TraceStep, bool]:
        """Attach ``event`` to its step. Returns the step and whether it was just created."""
        created = False
        step = self._open.get(event.agent)
        if event.step is AgentStep.START or step is None:
            step = TraceStep(node=event.agent, iteration=event.iteration)
            self.steps.append(step)
            self._open[event.agent] = step
            created = True
        step.events.append(event)
        if event.step is AgentStep.END:
            self._open.pop(event.agent, None)
        return step, created

    @property
    def active_nodes(self) -> list[str]:
        return [s.node for s in self.steps if not s.finished]

    def agent_states(self) -> dict[str, Literal["idle", "active", "done"]]:
        """Status of each of the five agents, for the highlighted agent strip."""
        states: dict[str, Literal["idle", "active", "done"]] = dict.fromkeys(AGENT_LABELS, "idle")
        for step in self.steps:
            if step.agent in states and states[step.agent] != "active":
                states[step.agent] = "done" if step.finished else "active"
        return states


def group_trace(events: Iterable[AgentEvent]) -> list[TraceStep]:
    builder = TraceBuilder()
    for event in events:
        builder.add(event)
    return builder.steps


def event_line(event: AgentEvent) -> str:
    """One readable line for a tool call, output, or revision inside a trace step."""
    marker = STEP_MARKERS.get(event.step, "·")
    clock = event.timestamp.strftime("%H:%M:%S")
    return f"`{clock}` {marker} {event.summary}"


# ── Provenance badges ─────────────────────────────────────────────────────

PROVENANCE_COLORS: dict[ProvenanceKind, str] = {
    ProvenanceKind.VERIFIED: "green",
    ProvenanceKind.API: "blue",
    ProvenanceKind.ESTIMATED: "orange",
}

PROVENANCE_LABELS: dict[ProvenanceKind, str] = {
    ProvenanceKind.VERIFIED: "verified",
    ProvenanceKind.API: "API",
    ProvenanceKind.ESTIMATED: "estimated",
}


def provenance_badge(kind: ProvenanceKind) -> str:
    """Streamlit badge markdown, e.g. ``:green-badge[verified]``."""
    return f":{PROVENANCE_COLORS[kind]}-badge[{PROVENANCE_LABELS[kind]}]"


def aed(amount: Decimal) -> str:
    rounded = amount.quantize(Decimal("0.01"))
    return f"AED {rounded:,.2f}"


# ── Itinerary ─────────────────────────────────────────────────────────────


class PlaceLookup(Protocol):
    def attraction(self, attraction_id: str) -> Attraction: ...

    def restaurant(self, restaurant_id: str) -> Restaurant: ...


MODE_LABELS: dict[TransportMode, str] = {
    TransportMode.WALK: "Walk",
    TransportMode.METRO: "Metro",
    TransportMode.BUS: "Bus",
    TransportMode.TAXI: "Taxi",
}


@dataclass(frozen=True)
class LegRow:
    from_name: str
    to_name: str
    mode: TransportMode
    duration_minutes: int
    distance_km: float
    cost_aed: Decimal
    provenance: ProvenanceKind

    @property
    def summary(self) -> str:
        return (
            f"{MODE_LABELS[self.mode]} · {self.duration_minutes} min · "
            f"{self.distance_km:.1f} km · {aed(self.cost_aed)}"
        )


@dataclass(frozen=True)
class SlotRow:
    start: time
    end: time
    activity_id: str
    name: str
    kind: Literal["attraction", "lunch", "dinner"]
    detail: str
    cost_aed: Decimal | None
    provenance: ProvenanceKind | None
    outdoor: bool = False
    leg_in: LegRow | None = None

    @property
    def window(self) -> str:
        return f"{self.start:%H:%M}–{self.end:%H:%M}"


@dataclass(frozen=True)
class DayCard:
    day: int
    date: date
    theme: str
    slots: list[SlotRow]
    return_leg: LegRow | None

    @property
    def legs(self) -> list[LegRow]:
        legs = [s.leg_in for s in self.slots if s.leg_in is not None]
        return [*legs, self.return_leg] if self.return_leg is not None else legs

    @property
    def travel_minutes(self) -> int:
        return sum(leg.duration_minutes for leg in self.legs)

    @property
    def transport_cost(self) -> Decimal:
        return sum((leg.cost_aed for leg in self.legs), start=Decimal("0"))

    @property
    def title(self) -> str:
        theme = f" · {self.theme}" if self.theme else ""
        return f"Day {self.day} · {self.date:%a %d %b}{theme}"


def _place_name(place_id: str, final: FinalItinerary, lookup: PlaceLookup) -> str:
    if place_id == final.hotel.id:
        return final.hotel.name
    try:
        return lookup.attraction(place_id).name
    except KeyError:
        pass
    try:
        return lookup.restaurant(place_id).name
    except KeyError:
        return place_id


def _leg_row(leg: RouteLeg, final: FinalItinerary, lookup: PlaceLookup) -> LegRow:
    return LegRow(
        from_name=_place_name(leg.from_id, final, lookup),
        to_name=_place_name(leg.to_id, final, lookup),
        mode=leg.mode,
        duration_minutes=leg.duration_minutes,
        distance_km=leg.distance_km,
        cost_aed=leg.cost_aed,
        provenance=leg.source.kind,
    )


def build_day_cards(final: FinalItinerary, lookup: PlaceLookup) -> list[DayCard]:
    """Day-by-day cards: each stop with its inbound leg, cost, and provenance."""
    attraction_costs = {
        item.ref_id: item
        for item in final.budget.items
        if item.category is CostCategory.ACTIVITIES and item.ref_id
    }
    meal_costs = {
        item.label: item for item in final.budget.items if item.category is CostCategory.FOOD
    }
    first_day = trip_start_date(final.request)

    cards: list[DayCard] = []
    for day in final.days:
        unused = list(day.legs)
        slots: list[SlotRow] = []
        for activity in day.activities:
            leg = next((leg for leg in unused if leg.to_id == activity.activity_id), None)
            if leg is not None:
                unused.remove(leg)
            leg_in = _leg_row(leg, final, lookup) if leg is not None else None
            if activity.is_meal and activity.meal_slot is not None:
                cost = meal_costs.get(f"{activity.meal_slot} day {day.day}")
                try:
                    restaurant = lookup.restaurant(activity.activity_id)
                    name = restaurant.name
                    detail = f"{restaurant.cuisine} · {restaurant.neighborhood}"
                except KeyError:
                    name, detail = activity.activity_id, ""
                slots.append(
                    SlotRow(
                        start=activity.start,
                        end=activity.end,
                        activity_id=activity.activity_id,
                        name=name,
                        kind=activity.meal_slot,
                        detail=detail,
                        cost_aed=cost.amount_aed if cost else None,
                        provenance=cost.provenance.kind if cost else None,
                        leg_in=leg_in,
                    )
                )
                continue
            cost = attraction_costs.get(activity.activity_id)
            outdoor = False
            try:
                place = lookup.attraction(activity.activity_id)
                name, outdoor = place.name, place.outdoor
                detail = f"{place.category.replace('_', ' ')} · {place.neighborhood}"
            except KeyError:
                name, detail = activity.activity_id, ""
            slots.append(
                SlotRow(
                    start=activity.start,
                    end=activity.end,
                    activity_id=activity.activity_id,
                    name=name,
                    kind="attraction",
                    detail=detail,
                    cost_aed=cost.amount_aed if cost else None,
                    provenance=cost.provenance.kind if cost else None,
                    outdoor=outdoor,
                    leg_in=leg_in,
                )
            )
        back = next((leg for leg in unused if leg.to_id == final.hotel.id), None)
        cards.append(
            DayCard(
                day=day.day,
                date=first_day + timedelta(days=day.day - 1),
                theme=day.theme,
                slots=slots,
                return_leg=_leg_row(back, final, lookup) if back is not None else None,
            )
        )
    return cards


# ── Budget ────────────────────────────────────────────────────────────────

CATEGORY_LABELS: dict[CostCategory, str] = {
    CostCategory.ACCOMMODATION: "Accommodation",
    CostCategory.FOOD: "Food",
    CostCategory.TRANSPORT: "Transport",
    CostCategory.ACTIVITIES: "Activities",
    CostCategory.BUFFER: "Buffer",
}


@dataclass(frozen=True)
class CategoryRow:
    category: str
    amount_aed: Decimal
    share: float


def category_rows(budget: BudgetBreakdown) -> list[CategoryRow]:
    amounts = {
        CostCategory.ACCOMMODATION: budget.accommodation,
        CostCategory.FOOD: budget.food,
        CostCategory.TRANSPORT: budget.transport,
        CostCategory.ACTIVITIES: budget.activities,
        CostCategory.BUFFER: budget.buffer,
    }
    total = budget.total
    return [
        CategoryRow(
            category=CATEGORY_LABELS[cat],
            amount_aed=amount,
            share=float(amount / total) if total else 0.0,
        )
        for cat, amount in amounts.items()
    ]


@dataclass(frozen=True)
class ProvenanceShare:
    kind: ProvenanceKind
    amount_aed: Decimal
    share: float

    @property
    def label(self) -> str:
        return PROVENANCE_LABELS[self.kind]


def provenance_shares(budget: BudgetBreakdown) -> list[ProvenanceShare]:
    split = budget.by_provenance
    total = budget.total
    return [
        ProvenanceShare(kind=kind, amount_aed=amount, share=float(amount / total) if total else 0.0)
        for kind, amount in (
            (ProvenanceKind.VERIFIED, split.verified),
            (ProvenanceKind.API, split.api),
            (ProvenanceKind.ESTIMATED, split.estimated),
        )
    ]


@dataclass(frozen=True)
class BudgetGauge:
    total_aed: Decimal
    budget_aed: Decimal
    within_budget: bool

    @property
    def headroom_aed(self) -> Decimal:
        return self.budget_aed - self.total_aed

    @property
    def ratio(self) -> float:
        return float(self.total_aed / self.budget_aed) if self.budget_aed else 0.0


def budget_gauge(final: FinalItinerary) -> BudgetGauge:
    return BudgetGauge(
        total_aed=final.budget.total,
        budget_aed=final.request.budget_aed,
        within_budget=final.budget.within_budget,
    )


@dataclass(frozen=True)
class AlternativeRow:
    rank: int
    description: str
    saving_aed: Decimal
    iteration: int


def alternative_rows(
    final: FinalItinerary, events: Sequence[AgentEvent]
) -> tuple[list[AlternativeRow], int | None]:
    """Ranked savings the last over-budget draft offered, else optional savings on the final plan.

    Returns the rows and the iteration of the over-budget draft (``None`` for the final plan).
    """
    over_budget = [
        e
        for e in events
        if e.agent == BUDGET
        and e.step is AgentStep.OUTPUT
        and e.payload
        and e.payload.get("within_budget") is False
    ]
    if over_budget:
        last = over_budget[-1]
        payload: dict[str, Any] = last.payload or {}
        offered = payload.get("alternatives", [])
        if offered:
            rows = [
                AlternativeRow(
                    i, str(alt["description"]), Decimal(str(alt["saving_aed"])), last.iteration
                )
                for i, alt in enumerate(offered, start=1)
            ]
            return rows, last.iteration
    rows = [
        AlternativeRow(i, alt.description, alt.saving_aed, final.metadata.revisions)
        for i, alt in enumerate(final.budget.alternatives, start=1)
    ]
    return rows, None


# ── Review ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RuleGroup:
    rule_id: str
    severity: Severity
    category: str
    issues: list[ReviewIssue]


@dataclass(frozen=True)
class ReviewRound:
    iteration: int
    passed: bool
    groups: list[RuleGroup]

    def count(self, severity: Severity) -> int:
        return sum(len(g.issues) for g in self.groups if g.severity is severity)

    @property
    def title(self) -> str:
        verdict = "passed" if self.passed else "failed"
        return (
            f"Iteration {self.iteration} — {verdict} · "
            f"{self.count(Severity.BLOCKER)} blocker(s), "
            f"{self.count(Severity.WARNING)} warning(s), {self.count(Severity.INFO)} note(s)"
        )


def review_rounds(history: Sequence[ReviewReport]) -> list[ReviewRound]:
    """Each review pass with its issues grouped by rule ID, blockers first."""
    rounds: list[ReviewRound] = []
    for report in history:
        by_rule: dict[str, list[ReviewIssue]] = {}
        for issue in report.issues:
            by_rule.setdefault(issue.rule_id, []).append(issue)
        groups = [
            RuleGroup(
                rule_id=rule_id,
                severity=max((i.severity for i in issues), key=SEVERITY_RANK.__getitem__),
                category=issues[0].category.value,
                issues=issues,
            )
            for rule_id, issues in by_rule.items()
        ]
        groups.sort(key=lambda g: (-SEVERITY_RANK[g.severity], g.rule_id))
        rounds.append(ReviewRound(iteration=report.iteration, passed=report.passed, groups=groups))
    return rounds


SEVERITY_COLORS: dict[Severity, str] = {
    Severity.BLOCKER: "red",
    Severity.WARNING: "orange",
    Severity.INFO: "gray",
}


def severity_badge(severity: Severity) -> str:
    return f":{SEVERITY_COLORS[severity]}-badge[{severity.value}]"


# ── Run outcome and error states ──────────────────────────────────────────

OutcomeLevel = Literal["success", "warning", "error"]


@dataclass(frozen=True)
class Outcome:
    level: OutcomeLevel
    title: str
    message: str
    details: list[str] = field(default_factory=list)


def describe_outcome(status: str, message: str | None, final: FinalItinerary | None) -> Outcome:
    """A readable banner for the run result, including the documented error states."""
    if status == "out_of_scope":
        return Outcome(
            level="warning",
            title="This request is outside what the planner covers",
            message=message or "The request is out of scope.",
            details=[
                "The planner covers Dubai trips of 1 to 7 days, excluding flights.",
                "Try shortening the stay, or pick one of the sample prompts.",
            ],
        )
    if final is None:
        return Outcome(
            level="error",
            title="The planner could not understand the request",
            message=message or "No itinerary was produced.",
            details=[
                "The language model's structured output failed validation after a retry.",
                "Rephrase the request with the number of days and an AED budget, "
                "or switch to the offline fake LLM in the sidebar.",
            ],
        )
    budget = final.budget
    if not budget.within_budget:
        minimum = budget.minimum_feasible_aed
        floor = f" The cheapest feasible plan costs about {aed(minimum)}." if minimum else ""
        return Outcome(
            level="error",
            title="The budget is not feasible",
            message=(
                f"Even after revisions this plan costs {aed(budget.total)} against a budget of "
                f"{aed(final.request.budget_aed)}.{floor}"
            ),
            details=["The cheapest plan found is shown below. Raise the budget or cut days."],
        )
    blockers = [i for i in final.review.issues if i.severity is Severity.BLOCKER]
    if blockers:
        return Outcome(
            level="warning",
            title="Itinerary returned with outstanding issues",
            message=(
                f"The review loop stopped after {final.metadata.revisions} revision(s) "
                "with blockers remaining."
            ),
            details=[f"{i.rule_id} ({i.target}): {i.message}" for i in blockers],
        )
    revisions = final.metadata.revisions
    resolved = ", ".join(final.metadata.issues_resolved)
    fixed = f" Resolved: {resolved}." if resolved else ""
    return Outcome(
        level="success",
        title="Itinerary ready",
        message=f"Passed review after {revisions} revision(s).{fixed}",
    )


def describe_exception(exc: BaseException) -> Outcome:
    return Outcome(
        level="error",
        title="The planner run failed",
        message=f"{type(exc).__name__}: {exc}",
        details=[
            "Check the LLM provider settings and API keys, "
            "or switch to the offline fake LLM in the sidebar."
        ],
    )


# ── Settings for a UI run ─────────────────────────────────────────────────

_PROVIDER_KEYS: dict[str, tuple[str | None, str]] = {
    "groq": ("groq_api_key", "GROQ_API_KEY"),
    "google_genai": ("google_api_key", "GOOGLE_API_KEY"),
    "ollama": ("ollama_api_key", "OLLAMA_API_KEY"),
    "openai": (None, "OPENAI_API_KEY"),
}


def missing_credentials(settings: Settings) -> list[str]:
    """Providers used by some role that have no API key in settings or the environment."""
    if settings.llm_provider.strip().lower() == "fake":
        return []
    providers = {normalize_provider(settings.provider_for_role(r)) for r in KNOWN_ROLES}
    missing: list[str] = []
    for provider in sorted(providers - {"fake"}):
        field_name, env_name = _PROVIDER_KEYS.get(provider, (None, ""))
        has_key = (
            (field_name is not None and getattr(settings, field_name) is not None)
            or settings.llm_api_key is not None
            or bool(env_name and os.environ.get(env_name))
        )
        if not has_key:
            missing.append(provider)
    return missing


def run_settings(base: Settings, *, use_fake_llm: bool, live_weather: bool) -> Settings:
    update: dict[str, Any] = {"enable_weather_api": live_weather}
    if use_fake_llm:
        update["llm_provider"] = "fake"
    return base.model_copy(update=update)
