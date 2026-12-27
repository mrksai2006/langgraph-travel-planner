"""Thin graph nodes. Each calls a domain service and returns a partial state update."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from planner.config import Settings, get_settings
from planner.data.repository import Repository
from planner.graph.routing import (
    ROUTE_BUDGET_ADJUST,
    ROUTE_DESTINATION_RESEARCH,
    ROUTE_FINALIZE,
    ROUTE_LOGISTICS_PLAN,
    route_after_review,
)
from planner.graph.state import PlannerState
from planner.llm import StructuredCallError, get_chat_model
from planner.observability.metrics import build_run_metadata
from planner.observability.tracer import NodeTracer
from planner.schemas.common import Severity, format_aed
from planner.schemas.draft import DraftItinerary
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.logistics import DayPlan
from planner.services.budget import adjust, compute_budget, phrase_alternatives
from planner.services.logistics import (
    build_transit_baseline,
    choose_hotel,
    explain_hotel_choice,
    plan_days,
    prepare,
)
from planner.services.narrative import write_narrative
from planner.services.parser import parse_request as parse_trip_request
from planner.services.research import justify_candidates, select_candidates
from planner.services.review import run_review
from planner.services.revision import revise_candidates, revise_schedule

PARSE_REQUEST = "parse_request"
ORCHESTRATOR = "orchestrator"
DESTINATION_RESEARCH = "destination_research"
LOGISTICS_PREPARE = "logistics_prepare"
LOGISTICS_PLAN = "logistics_plan"
BUDGET = "budget"
BUDGET_ADJUST = "budget_adjust"
REVIEW = "review"
REVISION_ROUTER = "revision_router"
FINALIZE = "finalize"

# Which of the five agents (architecture §5) owns each node, for UI grouping.
NODE_AGENT: dict[str, str] = {
    PARSE_REQUEST: "orchestrator",
    ORCHESTRATOR: "orchestrator",
    DESTINATION_RESEARCH: "research",
    LOGISTICS_PREPARE: "logistics",
    LOGISTICS_PLAN: "logistics",
    BUDGET: "budget",
    BUDGET_ADJUST: "budget",
    REVIEW: "review",
    REVISION_ROUTER: "orchestrator",
    FINALIZE: "orchestrator",
}

ModelFactory = Callable[[str], BaseChatModel]


@dataclass
class PlannerDeps:
    """Run-scoped dependencies injected into every node."""

    repo: Repository
    settings: Settings
    model_for: ModelFactory
    critique: bool = True
    justify: bool = True
    explain_hotel: bool = True
    _models: dict[str, BaseChatModel] = field(default_factory=dict, repr=False)

    def model(self, role: str) -> BaseChatModel:
        if role not in self._models:
            self._models[role] = self.model_for(role)
        return self._models[role]

    @classmethod
    def default(
        cls,
        *,
        raw_text: str = "",
        settings: Settings | None = None,
        repo: Repository | None = None,
    ) -> PlannerDeps:
        """Real providers from settings; the canned fake LLM when the provider is ``fake``."""
        cfg = settings or get_settings()

        def model_for(role: str) -> BaseChatModel:
            if cfg.provider_for_role(role).strip().lower() == "fake":
                from planner.llm_fake import fake_chat_model_for_request

                return fake_chat_model_for_request(raw_text)
            return get_chat_model(role, cfg)

        return cls(repo=repo or Repository(), settings=cfg, model_for=model_for)


def _blocker_summary(state: PlannerState) -> list[dict[str, str]]:
    review = state.get("review")
    if review is None:
        return []
    return [
        {"rule_id": i.rule_id, "category": i.category.value, "target": i.target}
        for i in review.issues
        if i.severity is Severity.BLOCKER
    ]


def _attraction_ids(days: list[DayPlan]) -> list[str]:
    return [a.activity_id for d in days for a in d.activities if not a.is_meal]


class PlannerNodes:
    """Node callables bound to one set of dependencies."""

    def __init__(self, deps: PlannerDeps) -> None:
        self.deps = deps

    @property
    def settings(self) -> Settings:
        return self.deps.settings

    def _trace(self, state: PlannerState, agent: str) -> NodeTracer:
        return NodeTracer(
            run_id=state.get("run_id", "run"),
            agent=agent,
            iteration=state.get("iteration", 0),
        )

    def _draft(self, state: PlannerState) -> DraftItinerary:
        request = state.get("request")
        hotel = state.get("hotel")
        if request is None or hotel is None:
            raise ValueError("draft needs a parsed request and a chosen hotel")
        return DraftItinerary(
            request=request,
            hotel=hotel,
            days=state.get("day_plans", []),
            budget=state.get("budget"),
            candidates=state.get("candidates"),
            food_tier=state.get("food_tier"),
        )

    # ── Orchestrator ──────────────────────────────────────────────────────

    def parse_request(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, PARSE_REQUEST) as t:
            raw = state.get("raw_request", "")
            try:
                result = parse_trip_request(
                    raw, model=self.deps.model("parser"), settings=self.settings
                )
            except StructuredCallError as exc:
                t.output("Could not parse the request", {"error": str(exc)})
                return t.done({"error": f"Could not understand the request: {exc}"})

            if result.status == "out_of_scope" or result.request is None:
                message = result.message or "Request is out of scope"
                t.output(f"Out of scope: {message}", {"assumptions": result.assumptions})
                return t.done({"refusal": message, "assumptions": result.assumptions})

            request = result.request
            assumptions = list(result.assumptions)
            override = state.get("start_date_override")
            if override is not None and override != request.start_date:
                assumptions.append(f"Start date set to {override.isoformat()} by the user")
                request = request.model_copy(
                    update={"start_date": override, "assumptions": assumptions}
                )
            t.output(
                f"{request.num_days}-day trip, AED {format_aed(request.budget_aed)}, "
                f"interests: {', '.join(request.interests) or 'general'}",
                {"request": request, "assumptions": assumptions},
            )
            return t.done({"request": request, "assumptions": assumptions})

    def orchestrator(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, ORCHESTRATOR) as t:
            request = state.get("request")
            if request is None:
                reason = state.get("refusal") or state.get("error") or "no request"
                t.output(f"Skipping planning: {reason}")
                return t.done({})
            interests = ", ".join(request.interests) or "a mix"
            tasks = [
                f"{DESTINATION_RESEARCH}: rank places for {interests}",
                f"{LOGISTICS_PREPARE}: {request.hotel_preference.value} hotel options",
                f"{LOGISTICS_PLAN}: cluster {request.num_days} days and sequence routes",
                f"{BUDGET}: cost the plan against AED {format_aed(request.budget_aed)}",
                f"{REVIEW}: run rules (strict={state.get('strict', False)})",
            ]
            t.output("Dispatched research and logistics prep in parallel", {"tasks": tasks})
            return t.done({"iteration": 0, "revision_target": None})

    def route_after_orchestrator(self, state: PlannerState) -> list[str] | str:
        if state.get("request") is None:
            return FINALIZE
        return [DESTINATION_RESEARCH, LOGISTICS_PREPARE]

    # ── Research ──────────────────────────────────────────────────────────

    def destination_research(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, DESTINATION_RESEARCH) as t:
            request = state["request"]
            assert request is not None
            existing = state.get("candidates")
            review = state.get("review")
            update: dict[str, Any] = {}
            if (
                state.get("revision_target") == ROUTE_DESTINATION_RESEARCH
                and existing is not None
                and review is not None
            ):
                candidates, notes = revise_candidates(
                    self.deps.repo, request, existing, review.issues, settings=self.settings
                )
                summary = "; ".join(notes) or "re-ranked candidates"
                t.revision(summary, {"changes": notes, "issues": _blocker_summary(state)})
                update["revision_notes"] = [
                    f"iteration {state.get('iteration', 0)}: research — {summary}"
                ]
            else:
                t.tool_call(
                    "search_places",
                    "Scoring curated attractions and restaurants",
                    {"interests": request.interests, "crowd": request.crowd_tolerance.value},
                )
                candidates = select_candidates(self.deps.repo, request, self.settings)
                if self.deps.justify:
                    candidates = justify_candidates(
                        candidates,
                        request,
                        model=self.deps.model("research"),
                        settings=self.settings,
                    )
            t.output(
                f"{len(candidates.attractions)} attractions, "
                f"{len(candidates.restaurants)} restaurants, "
                f"{len(candidates.spare_attractions)} spares",
                {
                    "top_attractions": [
                        {"id": p.item.id, "score": round(p.score, 3), "reason": p.reason}
                        for p in candidates.attractions[:8]
                    ],
                    "top_neighborhoods": [p.item.id for p in candidates.neighborhoods[:3]],
                },
            )
            return t.done({**update, "candidates": candidates})

    # ── Logistics ─────────────────────────────────────────────────────────

    def logistics_prepare(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, LOGISTICS_PREPARE) as t:
            request = state["request"]
            assert request is not None
            t.tool_call(
                "search_hotels",
                f"Looking up {request.hotel_preference.value} hotels",
                {"tier": request.hotel_preference.value, "nights": max(1, request.num_days - 1)},
            )
            prepared = prepare(self.deps.repo, request, self.settings)
            t.output(
                f"{len(prepared.hotel_options)} hotel options",
                {"hotels": [h.id for h in prepared.hotel_options[:10]]},
            )
            return t.done(
                {
                    "hotel_options": prepared.hotel_options,
                    "transit_baseline": prepared.transit_baseline,
                }
            )

    def logistics_plan(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, LOGISTICS_PLAN) as t:
            request = state["request"]
            candidates = state.get("candidates")
            assert request is not None and candidates is not None
            target = state.get("revision_target")

            if target == ROUTE_BUDGET_ADJUST:
                # budget_adjust already re-planned the days it changed; review re-checks them.
                t.output("Keeping the budget-adjusted plan")
                return t.done({})

            if target == ROUTE_LOGISTICS_PLAN:
                hotel = state.get("hotel")
                review = state.get("review")
                assert hotel is not None and review is not None
                days, notes = revise_schedule(
                    self.deps.repo,
                    request,
                    hotel,
                    state.get("day_plans", []),
                    candidates,
                    review.issues,
                    food_tier=state.get("food_tier"),
                    strict=state.get("strict", False),
                    settings=self.settings,
                )
                summary = "; ".join(notes) or "re-sequenced days"
                t.revision(summary, {"changes": notes, "issues": _blocker_summary(state)})
                return t.done(
                    {
                        "day_plans": days,
                        "revision_notes": [
                            f"iteration {state.get('iteration', 0)}: logistics — {summary}"
                        ],
                    }
                )

            locked = state.get("hotel_locked", False) and state.get("hotel") is not None
            if locked:
                hotel = state["hotel"]
                assert hotel is not None
            else:
                options = state.get("hotel_options") or None
                t.tool_call(
                    "compute_route",
                    "Scoring hotels by travel time to top picks",
                    count=len(options or []) * min(len(candidates.attractions), 8),
                )
                hotel = choose_hotel(self.deps.repo, request, candidates, options)
            days = plan_days(self.deps.repo, request, hotel, candidates, self.settings)
            baseline = build_transit_baseline(self.deps.repo, hotel, candidates)
            legs = sum(len(d.legs) for d in days)
            t.tool_call("compute_route", f"Routed {legs} legs across {len(days)} days", count=legs)

            explanation: str | None = None
            if self.deps.explain_hotel and not locked:
                explanation = explain_hotel_choice(
                    hotel, request, model=self.deps.model("logistics"), settings=self.settings
                )
            t.output(
                f"{hotel.name} ({hotel.neighborhood}); {len(days)} days planned",
                {
                    "hotel": hotel.id,
                    "explanation": explanation,
                    "days": [
                        {"day": d.day, "theme": d.theme, "activities": len(d.activities)}
                        for d in days
                    ],
                },
            )
            return t.done(
                {
                    "hotel": hotel,
                    "day_plans": days,
                    "transit_baseline": baseline,
                    "food_tier": state.get("food_tier") or request.hotel_preference,
                }
            )

    # ── Budget ────────────────────────────────────────────────────────────

    def budget(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, BUDGET) as t:
            draft = self._draft(state)
            t.tool_call("estimate_costs", "Pricing hotel, meals, transit, and tickets")
            breakdown = compute_budget(
                self.deps.repo,
                draft.request,
                draft.hotel,
                draft.days,
                food_tier=draft.food_tier,
                settings=self.settings,
                candidates=draft.candidates,
            )
            phrases: list[str] = []
            if not breakdown.within_budget and breakdown.alternatives:
                phrases = phrase_alternatives(
                    breakdown.alternatives[:3],
                    model=self.deps.model("budget"),
                    settings=self.settings,
                )
            verdict = "within" if breakdown.within_budget else "over"
            t.output(
                f"Total AED {format_aed(breakdown.total)} ({verdict} "
                f"AED {format_aed(draft.request.budget_aed)})",
                {
                    "total": breakdown.total,
                    "accommodation": breakdown.accommodation,
                    "food": breakdown.food,
                    "transport": breakdown.transport,
                    "activities": breakdown.activities,
                    "buffer": breakdown.buffer,
                    "within_budget": breakdown.within_budget,
                    "alternatives": [
                        {"description": a.description, "saving_aed": a.saving_aed}
                        for a in breakdown.alternatives[:5]
                    ],
                    "phrased": phrases,
                },
            )
            return t.done({"budget": breakdown})

    def budget_adjust(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, BUDGET_ADJUST) as t:
            before = self._draft(state)
            assert before.budget is not None
            after = adjust(self.deps.repo, before, settings=self.settings)
            assert after.budget is not None

            changes: list[str] = []
            if after.hotel.id != before.hotel.id:
                changes.append(
                    f"hotel {before.hotel.name} ({before.hotel.tier.value}) → "
                    f"{after.hotel.name} ({after.hotel.tier.value})"
                )
            if after.food_tier != before.food_tier and after.food_tier is not None:
                changes.append(f"meals → {after.food_tier.value} tier")
            removed = sorted(set(_attraction_ids(before.days)) - set(_attraction_ids(after.days)))
            added = sorted(set(_attraction_ids(after.days)) - set(_attraction_ids(before.days)))
            if removed or added:
                changes.append(f"attractions -{removed} +{added}")
            before_total = before.budget.total
            after_total = after.budget.total
            changes.append(f"total AED {format_aed(before_total)} → {format_aed(after_total)}")
            if not after.budget.within_budget and after.budget.minimum_feasible_aed is not None:
                changes.append(
                    f"minimum feasible AED {format_aed(after.budget.minimum_feasible_aed)}"
                )
            summary = "; ".join(changes)
            t.revision(
                summary,
                {
                    "before_total": before_total,
                    "after_total": after_total,
                    "hotel_before": before.hotel.id,
                    "hotel_after": after.hotel.id,
                    "within_budget": after.budget.within_budget,
                    "changes": changes,
                },
            )
            return t.done(
                {
                    "hotel": after.hotel,
                    "hotel_locked": True,
                    "day_plans": after.days,
                    "food_tier": after.food_tier,
                    "budget": after.budget,
                    "revision_notes": [
                        f"iteration {state.get('iteration', 0)}: budget_adjust — {summary}"
                    ],
                }
            )

    # ── Review ────────────────────────────────────────────────────────────

    def review(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, REVIEW) as t:
            draft = self._draft(state)
            report = run_review(
                draft,
                self.deps.repo,
                strict=state.get("strict", False),
                iteration=state.get("iteration", 0),
                settings=self.settings,
                critique=self.deps.critique,
                model=self.deps.model("review") if self.deps.critique else None,
            )
            blocker_count = sum(1 for i in report.issues if i.severity is Severity.BLOCKER)
            summary = (
                f"Passed with {len(report.issues)} non-blocking notes"
                if report.passed
                else f"{blocker_count} blocker(s): "
                + ", ".join(
                    sorted({i.rule_id for i in report.issues if i.severity is Severity.BLOCKER})
                )
            )
            t.output(
                summary,
                {
                    "passed": report.passed,
                    "issues": [
                        {
                            "rule_id": i.rule_id,
                            "severity": i.severity.value,
                            "category": i.category.value,
                            "target": i.target,
                            "message": i.message,
                        }
                        for i in report.issues
                    ],
                },
            )
            return t.done({"review": report, "review_history": [report]})

    def route_after_review(self, state: PlannerState) -> str:
        target = route_after_review(state, max_revisions=self.settings.max_revisions)
        return FINALIZE if target == ROUTE_FINALIZE else REVISION_ROUTER

    def revision_router(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, REVISION_ROUTER) as t:
            target = route_after_review(state, max_revisions=self.settings.max_revisions)
            iteration = state.get("iteration", 0) + 1
            rules = sorted({b["rule_id"] for b in _blocker_summary(state)})
            note = f"iteration {iteration}: {', '.join(rules) or 'issues'} → {target}"
            t.revision(note, {"target": target, "issues": _blocker_summary(state)})
            return t.done(
                {"iteration": iteration, "revision_target": target, "revision_notes": [note]}
            )

    def route_after_revision(self, state: PlannerState) -> list[str] | str:
        target = state.get("revision_target") or ROUTE_FINALIZE
        if target == ROUTE_DESTINATION_RESEARCH:
            # The logistics_plan join waits on both branches, so prep must re-run too.
            return [DESTINATION_RESEARCH, LOGISTICS_PREPARE]
        return {
            ROUTE_BUDGET_ADJUST: BUDGET_ADJUST,
            ROUTE_LOGISTICS_PLAN: LOGISTICS_PLAN,
        }.get(target, FINALIZE)

    # ── Finalize ──────────────────────────────────────────────────────────

    def finalize(self, state: PlannerState) -> dict[str, Any]:
        with self._trace(state, FINALIZE) as t:
            if state.get("request") is None or state.get("budget") is None:
                reason = state.get("refusal") or state.get("error") or "no itinerary produced"
                t.output(f"No itinerary: {reason}")
                return t.done({"final": None})

            draft = self._draft(state)
            review = state.get("review")
            assert draft.budget is not None and review is not None
            try:
                narrative = write_narrative(
                    draft, model=self.deps.model("narrative"), settings=self.settings
                )
            except StructuredCallError:
                narrative = ""
            metadata = build_run_metadata(
                run_id=state.get("run_id", "run"),
                started_at=state["started_at"],
                events=[*state.get("events", []), *t.events],
                review_history=state.get("review_history", []),
                iteration=state.get("iteration", 0),
                request=draft.request,
                budget=draft.budget,
            )
            final = FinalItinerary(
                request=draft.request,
                hotel=draft.hotel,
                days=draft.days,
                budget=draft.budget,
                review=review,
                assumptions=state.get("assumptions", []),
                narrative=narrative,
                metadata=metadata,
            )
            outcome = "passed review" if review.passed else "returned with outstanding blockers"
            t.output(
                f"Itinerary ready after {metadata.revisions} revision(s); {outcome}",
                {
                    "passed": review.passed,
                    "revisions": metadata.revisions,
                    "total_aed": draft.budget.total,
                    "outstanding": _blocker_summary(state),
                },
            )
            return t.done({"final": final})
