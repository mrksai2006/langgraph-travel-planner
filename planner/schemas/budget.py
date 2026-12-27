"""Line items, the category breakdown, and budget alternatives."""

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from planner.schemas.common import (
    FlexibleStrEnum,
    HotelTier,
    Money,
    PositiveMoney,
    Provenance,
    SchemaModel,
    TransportMode,
)


class CostCategory(FlexibleStrEnum):
    ACCOMMODATION = "accommodation"
    FOOD = "food"
    TRANSPORT = "transport"
    ACTIVITIES = "activities"
    BUFFER = "buffer"


class CostItem(SchemaModel):
    """One priced line. ``ref_id`` points at the hotel, place, or leg it came from."""

    category: CostCategory
    label: str = Field(min_length=1)
    amount_aed: Money
    provenance: Provenance
    ref_id: str | None = None


class ProvenanceAmounts(SchemaModel):
    """How much of a total is verified, returned by an API, or estimated."""

    verified: Money = Decimal("0")
    api: Money = Decimal("0")
    estimated: Money = Decimal("0")


class HotelTierChange(SchemaModel):
    kind: Literal["hotel_tier"] = "hotel_tier"
    tier: HotelTier


class AttractionSwapChange(SchemaModel):
    kind: Literal["attraction_swap"] = "attraction_swap"
    remove_id: str = Field(min_length=1)
    add_id: str = Field(min_length=1)


class TransportModeChange(SchemaModel):
    kind: Literal["transport_mode"] = "transport_mode"
    from_id: str = Field(min_length=1)
    to_id: str = Field(min_length=1)
    mode: TransportMode


class FoodTierChange(SchemaModel):
    kind: Literal["food_tier"] = "food_tier"
    tier: HotelTier


BudgetChange = Annotated[
    HotelTierChange | AttractionSwapChange | TransportModeChange | FoodTierChange,
    Field(discriminator="kind"),
]


class BudgetAlternative(SchemaModel):
    """A ranked way to spend less. ``change`` is what the budget service applies."""

    description: str = Field(min_length=1)
    saving_aed: PositiveMoney
    change: BudgetChange


class BudgetBreakdown(SchemaModel):
    """Category totals in AED. ``total`` includes the buffer."""

    accommodation: Money
    food: Money
    transport: Money
    activities: Money
    buffer: Money
    total: Money
    within_budget: bool
    alternatives: list[BudgetAlternative] = Field(default_factory=list)
    items: list[CostItem] = Field(default_factory=list)
    by_provenance: ProvenanceAmounts
    minimum_feasible_aed: Money | None = None

    @model_validator(mode="after")
    def totals_balance(self) -> Self:
        parts = (
            self.accommodation,
            self.food,
            self.transport,
            self.activities,
            self.buffer,
        )
        category_total = sum(parts, start=Decimal("0"))
        if self.total != category_total:
            raise ValueError(
                "total must equal accommodation + food + transport + activities + buffer"
            )
        share = self.by_provenance.verified + self.by_provenance.api + self.by_provenance.estimated
        if share != self.total:
            raise ValueError("provenance amounts must sum to total")
        return self
