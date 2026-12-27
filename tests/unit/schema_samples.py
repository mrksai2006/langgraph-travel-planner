"""Valid instances of every Phase 1 contract, shared by the schema tests."""

from datetime import UTC, date, datetime, time
from decimal import Decimal

from planner.observability.events import AgentEvent, AgentStep, TokenUsage
from planner.schemas.budget import (
    AttractionSwapChange,
    BudgetAlternative,
    BudgetBreakdown,
    CostCategory,
    CostItem,
    FoodTierChange,
    HotelTierChange,
    ProvenanceAmounts,
    TransportModeChange,
)
from planner.schemas.common import (
    CrowdLevel,
    CrowdTolerance,
    GeoPoint,
    HotelTier,
    IssueCategory,
    OpeningHours,
    PriceInfo,
    PriceRange,
    Provenance,
    ProvenanceKind,
    SchemaModel,
    Severity,
    TimeInterval,
    TransportMode,
)
from planner.schemas.itinerary import AgentLatency, FinalItinerary, RunMetadata, WeatherSource
from planner.schemas.logistics import (
    DayPlan,
    RouteLeg,
    ScheduledActivity,
    TravelMatrix,
    TravelMatrixEntry,
)
from planner.schemas.places import (
    Attraction,
    CandidateSet,
    Hotel,
    Neighborhood,
    RankedPick,
    Restaurant,
)
from planner.schemas.request import TravelerPreferences, TripRequest
from planner.schemas.review import ReviewIssue, ReviewReport

RETRIEVED_AT = datetime(2026, 10, 31, 8, 0, tzinfo=UTC)


def sample_provenance(kind: ProvenanceKind = ProvenanceKind.VERIFIED) -> Provenance:
    return Provenance(
        kind=kind,
        source_name="RTA fare table",
        retrieved_at=RETRIEVED_AT,
        reference_url="https://www.rta.ae/fares",
    )


def sample_point() -> GeoPoint:
    return GeoPoint(lat=25.25, lng=55.5)


def sample_hours() -> OpeningHours:
    return OpeningHours.same_every_day(time(9, 0), time(18, 0))


def sample_price(amount: str = "0") -> PriceInfo:
    return PriceInfo(amount_aed=Decimal(amount), provenance=sample_provenance())


def sample_range(low: str = "180", high: str = "260") -> PriceRange:
    return PriceRange(
        min_aed=Decimal(low),
        max_aed=Decimal(high),
        provenance=sample_provenance(ProvenanceKind.ESTIMATED),
    )


def sample_request() -> TripRequest:
    return TripRequest(
        num_days=1,
        start_date=date(2026, 11, 2),
        budget_aed=Decimal("5000"),
        excludes_flights=True,
        travelers=2,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.LOW,
        must_include=["Al Fahidi"],
        must_avoid=["skydiving"],
        destination="Dubai",
        raw_text="Plan a 1-day trip to Dubai with a budget of AED 5,000.",
        assumptions=["Recorded two travelers from the request."],
    )


def sample_preferences() -> TravelerPreferences:
    return TravelerPreferences(
        interests=["culture"],
        hotel_preference=HotelTier.MID_RANGE,
        crowd_tolerance=CrowdTolerance.MEDIUM,
        must_include=["museum"],
        must_avoid=["mall"],
    )


def sample_attraction() -> Attraction:
    return Attraction(
        id="al-fahidi",
        name="Al Fahidi Historical Neighbourhood",
        category="heritage",
        location=sample_point(),
        neighborhood_id="al-fahidi",
        neighborhood="Al Fahidi",
        avg_visit_minutes=90,
        entry_price=sample_price("0"),
        crowd_level=CrowdLevel.LOW,
        tags=["culture", "heritage"],
        hours=sample_hours(),
        outdoor=True,
        peak_hours=[TimeInterval(start=time(11, 0), end=time(15, 0))],
        rating=None,
        source=sample_provenance(),
    )


def sample_restaurant() -> Restaurant:
    return Restaurant(
        id="al-ummara",
        name="Al Ummara",
        cuisine="emirati",
        tier=HotelTier.BUDGET,
        price_per_person=sample_range("40", "70"),
        location=GeoPoint(lat=25.25, lng=55.25),
        neighborhood_id="al-fahidi",
        neighborhood="Al Fahidi",
        tags=["local food"],
        source=sample_provenance(ProvenanceKind.ESTIMATED),
    )


def sample_neighborhood() -> Neighborhood:
    return Neighborhood(
        id="al-fahidi",
        name="Al Fahidi",
        location=sample_point(),
        vibe_tags=["heritage", "walkable"],
        avg_hotel_tier=HotelTier.MID_RANGE,
        nearest_metro="Al Fahidi",
        source=sample_provenance(),
    )


def sample_hotel() -> Hotel:
    return Hotel(
        id="barjeel-house",
        name="Barjeel Heritage Guest House",
        neighborhood_id="al-fahidi",
        neighborhood="Al Fahidi",
        tier=HotelTier.BUDGET,
        nightly_aed=sample_range("400", "550"),
        location=GeoPoint(lat=25.25, lng=55.75),
        nearest_metro="Al Fahidi",
        source=sample_provenance(ProvenanceKind.ESTIMATED),
    )


def sample_candidates() -> CandidateSet:
    return CandidateSet(
        attractions=[RankedPick(item=sample_attraction(), score=0.75, reason=None)],
        restaurants=[
            RankedPick(item=sample_restaurant(), score=0.5, reason="Fits the food budget.")
        ],
        neighborhoods=[RankedPick(item=sample_neighborhood(), score=0.25, reason=None)],
        spare_attractions=[
            RankedPick(item=sample_attraction(), score=0.5, reason="Quieter spare.")
        ],
        spare_restaurants=[],
    )


def sample_leg() -> RouteLeg:
    return RouteLeg(
        from_id="barjeel-house",
        to_id="al-fahidi",
        mode=TransportMode.METRO,
        duration_minutes=20,
        distance_km=2.5,
        cost_aed=Decimal("3"),
        source=sample_provenance(),
    )


def sample_activity() -> ScheduledActivity:
    return ScheduledActivity(
        start=time(9, 0),
        end=time(10, 30),
        activity_id="al-fahidi",
        is_meal=False,
        kind="attraction",
    )


def sample_day() -> DayPlan:
    return DayPlan(
        day=1,
        theme="Heritage morning",
        activities=[
            sample_activity(),
            ScheduledActivity(
                start=time(12, 30),
                end=time(13, 30),
                activity_id="al-ummara",
                is_meal=True,
                meal_slot="lunch",
                kind="restaurant",
            ),
        ],
        legs=[sample_leg()],
    )


def sample_matrix() -> TravelMatrix:
    return TravelMatrix(
        entries=[
            TravelMatrixEntry(
                from_id="barjeel-house",
                to_id="al-fahidi",
                mode=TransportMode.METRO,
                duration_minutes=20,
                distance_km=2.5,
            )
        ]
    )


def sample_budget() -> BudgetBreakdown:
    estimated = sample_provenance(ProvenanceKind.ESTIMATED)
    return BudgetBreakdown(
        accommodation=Decimal("400"),
        food=Decimal("160"),
        transport=Decimal("6"),
        activities=Decimal("0"),
        buffer=Decimal("56.60"),
        total=Decimal("622.60"),
        within_budget=True,
        alternatives=[
            BudgetAlternative(
                description="Drop to a lower food tier",
                saving_aed=Decimal("40"),
                change=FoodTierChange(tier=HotelTier.BUDGET),
            )
        ],
        items=[
            CostItem(
                category=CostCategory.ACCOMMODATION,
                label="Barjeel Heritage Guest House, 1 night",
                amount_aed=Decimal("400"),
                provenance=estimated,
                ref_id="barjeel-house",
            )
        ],
        by_provenance=ProvenanceAmounts(
            verified=Decimal("6"),
            api=Decimal("0"),
            estimated=Decimal("616.60"),
        ),
        minimum_feasible_aed=None,
    )


def sample_review() -> ReviewReport:
    return ReviewReport(passed=True, issues=[], iteration=0)


def sample_metadata() -> RunMetadata:
    return RunMetadata(
        run_id="run-001",
        started_at=RETRIEVED_AT,
        finished_at=datetime(2026, 10, 31, 8, 1, tzinfo=UTC),
        latency_ms=1200,
        agent_latency_ms=[AgentLatency(agent="budget", latency_ms=40)],
        llm_calls=0,
        total_tokens=0,
        tool_calls=3,
        weather_source=WeatherSource.CLIMATE_NORMALS,
        revisions=0,
        issues_resolved=[],
        rule_pass_rate=1,
        budget_headroom_aed=Decimal("4377.40"),
    )


def sample_itinerary() -> FinalItinerary:
    return FinalItinerary(
        request=sample_request(),
        hotel=sample_hotel(),
        days=[sample_day()],
        budget=sample_budget(),
        review=sample_review(),
        assumptions=["Flights are excluded."],
        narrative="A quiet heritage morning in Al Fahidi.",
        metadata=sample_metadata(),
    )


def sample_event() -> AgentEvent:
    return AgentEvent(
        run_id="run-001",
        agent="budget",
        step=AgentStep.TOOL_CALL,
        iteration=0,
        timestamp=RETRIEVED_AT,
        summary="Estimated metro fare",
        payload={"mode": "metro", "cost_aed": "3"},
        tokens=TokenUsage(prompt_tokens=0, completion_tokens=0, total_tokens=0),
        latency_ms=15,
    )


def every_schema() -> list[SchemaModel]:
    """One valid instance of each contract model."""
    return [
        sample_provenance(),
        sample_point(),
        sample_price("1.235"),
        sample_range(),
        TimeInterval(start=time(9, 0), end=time(18, 0)),
        sample_hours(),
        sample_preferences(),
        sample_request(),
        sample_attraction(),
        sample_restaurant(),
        sample_neighborhood(),
        sample_hotel(),
        RankedPick[Attraction](item=sample_attraction(), score=0.75, reason=None),
        sample_candidates(),
        sample_leg(),
        sample_activity(),
        sample_day(),
        TravelMatrixEntry(
            from_id="barjeel-house",
            to_id="al-fahidi",
            mode=TransportMode.WALK,
            duration_minutes=12,
            distance_km=1,
        ),
        sample_matrix(),
        CostItem(
            category=CostCategory.TRANSPORT,
            label="Metro",
            amount_aed=Decimal("3"),
            provenance=sample_provenance(),
            ref_id="leg-1",
        ),
        ProvenanceAmounts(verified=Decimal("3"), api=Decimal("0"), estimated=Decimal("0")),
        HotelTierChange(tier=HotelTier.UPSCALE),
        AttractionSwapChange(remove_id="paid-museum", add_id="al-fahidi"),
        TransportModeChange(from_id="hotel", to_id="beach", mode=TransportMode.METRO),
        FoodTierChange(tier=HotelTier.MID_RANGE),
        BudgetAlternative(
            description="Switch the taxi leg to metro",
            saving_aed=Decimal("25.50"),
            change=TransportModeChange(from_id="hotel", to_id="beach", mode=TransportMode.METRO),
        ),
        sample_budget(),
        ReviewIssue(
            rule_id="BUD-001",
            severity=Severity.BLOCKER,
            category=IssueCategory.BUDGET,
            target="budget",
            message="The plan is over budget.",
            suggested_fix="Choose a cheaper hotel tier.",
        ),
        sample_review(),
        AgentLatency(agent="review", latency_ms=5),
        sample_metadata(),
        sample_itinerary(),
        TokenUsage(prompt_tokens=10, completion_tokens=4, total_tokens=14),
        sample_event(),
    ]
