"""Cost estimates from published prices with curated range fallback."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from planner.data.repository import Repository
from planner.schemas.budget import CostCategory, CostItem
from planner.schemas.common import (
    Money,
    Provenance,
    ProvenanceKind,
    SchemaModel,
)
from planner.tools.base import ToolResult, wrap_result


class CostEstimateRequest(SchemaModel):
    """One line to price. Published place prices win over curated category ranges."""

    label: str = Field(min_length=1)
    kind: Literal["attraction", "restaurant", "hotel", "price_range"]
    ref_id: str | None = None
    category: str | None = None
    tier: str | None = None
    quantity: int = Field(default=1, ge=1)
    nights: int = Field(default=1, ge=1)


def _midpoint(min_aed: Decimal, max_aed: Decimal) -> Decimal:
    return (min_aed + max_aed) / Decimal("2")


def _now_provenance(kind: ProvenanceKind, source_name: str, url: str | None = None) -> Provenance:
    return Provenance(
        kind=kind,
        source_name=source_name,
        retrieved_at=datetime.now(UTC),
        reference_url=url,
    )


def _category_for_range(category: str) -> CostCategory:
    key = category.strip().lower()
    if key in {"attraction", "attractions", "activity", "activities"}:
        return CostCategory.ACTIVITIES
    if key in {"food", "restaurant", "restaurants"}:
        return CostCategory.FOOD
    if key in {"hotel", "hotels", "accommodation"}:
        return CostCategory.ACCOMMODATION
    if key in {"transport", "taxi", "metro"}:
        return CostCategory.TRANSPORT
    return CostCategory.ACTIVITIES


def _estimate_one(repo: Repository, item: CostEstimateRequest) -> tuple[CostItem, bool]:
    """Return the cost item and whether a curated-range fallback was used."""
    if item.kind == "attraction":
        if not item.ref_id:
            raise ValueError("attraction estimates require ref_id")
        attraction = repo.attraction(item.ref_id)
        amount: Money = attraction.entry_price.amount_aed * item.quantity
        return (
            CostItem(
                category=CostCategory.ACTIVITIES,
                label=item.label,
                amount_aed=amount,
                provenance=attraction.entry_price.provenance,
                ref_id=attraction.id,
            ),
            False,
        )

    if item.kind == "restaurant":
        if not item.ref_id:
            raise ValueError("restaurant estimates require ref_id")
        restaurant = repo.restaurant(item.ref_id)
        amount = (
            _midpoint(
                restaurant.price_per_person.min_aed,
                restaurant.price_per_person.max_aed,
            )
            * item.quantity
        )
        return (
            CostItem(
                category=CostCategory.FOOD,
                label=item.label,
                amount_aed=amount,
                provenance=restaurant.price_per_person.provenance,
                ref_id=restaurant.id,
            ),
            False,
        )

    if item.kind == "hotel":
        if not item.ref_id:
            raise ValueError("hotel estimates require ref_id")
        hotel = repo.hotel(item.ref_id)
        nightly = _midpoint(hotel.nightly_aed.min_aed, hotel.nightly_aed.max_aed)
        amount = nightly * item.nights
        return (
            CostItem(
                category=CostCategory.ACCOMMODATION,
                label=item.label,
                amount_aed=amount,
                provenance=hotel.nightly_aed.provenance,
                ref_id=hotel.id,
            ),
            False,
        )

    # Curated price_ranges fallback.
    category = (item.category or "attraction").strip().lower()
    ranges = repo.price_ranges(category=category)
    if item.tier is not None:
        tier_key = item.tier.strip().lower()
        ranges = [row for row in ranges if (row.tier or "").lower() == tier_key]
    if not ranges:
        raise KeyError(f"no price_range for category={category!r} tier={item.tier!r}")
    row = ranges[0]
    amount = _midpoint(row.min_aed, row.max_aed) * item.quantity * item.nights
    return (
        CostItem(
            category=_category_for_range(category),
            label=item.label,
            amount_aed=amount,
            provenance=row.source,
            ref_id=row.id,
        ),
        True,
    )


def estimate_costs(
    repo: Repository,
    items: list[CostEstimateRequest],
) -> ToolResult[list[CostItem]]:
    """Price each request from published data, falling back to curated AED ranges."""
    results: list[CostItem] = []
    warnings: list[str] = []
    any_fallback = False
    kinds: list[ProvenanceKind] = []

    for item in items:
        if item.kind in {"attraction", "restaurant", "hotel"} and item.ref_id:
            try:
                priced, used_fallback = _estimate_one(repo, item)
            except KeyError:
                # Missing place → try category range if provided.
                if item.category is None:
                    raise
                fallback_req = CostEstimateRequest(
                    label=item.label,
                    kind="price_range",
                    category=item.category,
                    tier=item.tier,
                    quantity=item.quantity,
                    nights=item.nights,
                )
                priced, used_fallback = _estimate_one(repo, fallback_req)
                warnings.append(
                    f"missing {item.kind} {item.ref_id}; used curated {item.category} range"
                )
        else:
            priced, used_fallback = _estimate_one(repo, item)

        results.append(priced)
        kinds.append(priced.provenance.kind)
        any_fallback = any_fallback or used_fallback

    if not results:
        provenance = _now_provenance(ProvenanceKind.ESTIMATED, "Curated price ranges")
    elif all(k is ProvenanceKind.VERIFIED for k in kinds):
        provenance = _now_provenance(ProvenanceKind.VERIFIED, "Published prices")
    elif any(k is ProvenanceKind.VERIFIED for k in kinds):
        provenance = _now_provenance(
            ProvenanceKind.ESTIMATED,
            "Mixed published prices and curated ranges",
        )
    else:
        provenance = _now_provenance(ProvenanceKind.ESTIMATED, "Curated price ranges")

    return wrap_result(
        results,
        provenance,
        from_cache=False,
        fallback_used=any_fallback,
        warnings=warnings,
    )
