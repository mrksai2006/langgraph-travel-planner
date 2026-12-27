"""In-progress itinerary draft shared by logistics, budget, and review."""

from planner.schemas.budget import BudgetBreakdown
from planner.schemas.common import HotelTier, SchemaModel
from planner.schemas.logistics import DayPlan
from planner.schemas.places import CandidateSet, Hotel
from planner.schemas.request import TripRequest


class DraftItinerary(SchemaModel):
    """A complete draft before narrative and FinalItinerary assembly in ``finalize``."""

    request: TripRequest
    hotel: Hotel
    days: list[DayPlan]
    budget: BudgetBreakdown | None = None
    candidates: CandidateSet | None = None
    food_tier: HotelTier | None = None
