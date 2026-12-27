"""Shared LangGraph state (architecture §6)."""

from __future__ import annotations

import operator
from datetime import UTC, date, datetime
from typing import Annotated, TypedDict

from planner.observability.events import AgentEvent
from planner.schemas.budget import BudgetBreakdown
from planner.schemas.common import HotelTier
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.logistics import DayPlan, TravelMatrix
from planner.schemas.places import CandidateSet, Hotel
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewReport


class PlannerState(TypedDict, total=False):
    """Every node returns a partial update. List fields with reducers are append-only so the
    parallel research and logistics-prep branches can write in the same superstep."""

    run_id: str
    raw_request: str
    strict: bool
    started_at: datetime
    # A start date chosen outside the free text (UI date picker); wins over the parsed one.
    start_date_override: date | None

    request: TripRequest | None
    assumptions: list[str]
    refusal: str | None
    error: str | None

    candidates: CandidateSet | None
    hotel_options: list[Hotel]
    transit_baseline: TravelMatrix | None
    day_plans: list[DayPlan]
    hotel: Hotel | None
    hotel_locked: bool
    food_tier: HotelTier | None
    budget: BudgetBreakdown | None

    review: ReviewReport | None
    review_history: Annotated[list[ReviewReport], operator.add]
    iteration: int
    revision_target: str | None
    revision_notes: Annotated[list[str], operator.add]
    events: Annotated[list[AgentEvent], operator.add]

    final: FinalItinerary | None


def initial_state(
    raw_request: str,
    *,
    run_id: str,
    strict: bool = False,
    start_date: date | None = None,
) -> PlannerState:
    return PlannerState(
        run_id=run_id,
        raw_request=raw_request,
        strict=strict,
        started_at=datetime.now(UTC),
        start_date_override=start_date,
        request=None,
        assumptions=[],
        refusal=None,
        error=None,
        candidates=None,
        hotel_options=[],
        transit_baseline=None,
        day_plans=[],
        hotel=None,
        hotel_locked=False,
        food_tier=None,
        budget=None,
        review=None,
        review_history=[],
        iteration=0,
        revision_target=None,
        revision_notes=[],
        events=[],
        final=None,
    )
