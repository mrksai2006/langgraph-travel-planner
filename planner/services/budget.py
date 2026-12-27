"""Budget math, alternatives, and adjust-until-fit."""

from __future__ import annotations

from decimal import Decimal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import Field

from planner.config import Settings, get_settings
from planner.data.repository import Repository
from planner.llm import get_chat_model, prompt_type_tag, structured_call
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
    HotelTier,
    Provenance,
    ProvenanceKind,
    SchemaModel,
    TransportMode,
    format_aed,
)
from planner.schemas.draft import DraftItinerary
from planner.schemas.logistics import DayPlan, RouteLeg
from planner.schemas.places import Attraction, CandidateSet, Hotel
from planner.schemas.request import TripRequest
from planner.services.logistics import choose_hotel, midpoint_aed, plan_days, prepare
from planner.tools.hotels import search_hotels
from planner.tools.prices import CostEstimateRequest, estimate_costs
from planner.tools.routes import compute_route

_TIER_ORDER = (HotelTier.BUDGET, HotelTier.MID_RANGE, HotelTier.UPSCALE)


class PhrasedAlternatives(SchemaModel):
    phrases: list[str] = Field(default_factory=list)


def _money(value: Decimal | int | str) -> Decimal:
    return Decimal(str(value))


def _add_provenance(bucket: ProvenanceAmounts, amount: Decimal, kind: ProvenanceKind) -> None:
    if kind is ProvenanceKind.VERIFIED:
        bucket.verified += amount
    elif kind is ProvenanceKind.API:
        bucket.api += amount
    else:
        bucket.estimated += amount


def _nights(request: TripRequest) -> int:
    return max(1, request.num_days - 1) if request.num_days > 1 else 1


def _rooms(travelers: int) -> int:
    return max(1, (travelers + 1) // 2)


def _transport_chosen_total(
    repo: Repository,
    request: TripRequest,
    legs: list[RouteLeg],
) -> tuple[Decimal, str]:
    """Pay-per-trip vs 7-day pass (when days >= 4), including nol card cost."""
    fares = repo.fares()
    card_total = _money(fares.payload.get("nol_card_cost_aed", 25)) * request.travelers
    public_cost = sum(
        (leg.cost_aed for leg in legs if leg.mode in {TransportMode.METRO, TransportMode.BUS}),
        start=Decimal("0"),
    )
    other_cost = sum(
        (leg.cost_aed for leg in legs if leg.mode not in {TransportMode.METRO, TransportMode.BUS}),
        start=Decimal("0"),
    )
    pay_per_trip = public_cost + other_cost + card_total

    if request.num_days < 4:
        return pay_per_trip, "pay-per-trip"

    best_pass: Decimal | None = None
    for row in fares.payload.get("nol_passes_7_day", []):
        fare = _money(row["fare_aed"]) * request.travelers
        if best_pass is None or fare < best_pass:
            best_pass = fare
    if best_pass is None:
        return pay_per_trip, "pay-per-trip"

    with_pass = best_pass + other_cost + card_total
    if with_pass < pay_per_trip:
        return with_pass, "7-day pass"
    return pay_per_trip, "pay-per-trip"


def compute_budget(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    *,
    food_tier: HotelTier | None = None,
    settings: Settings | None = None,
    candidates: CandidateSet | None = None,
) -> BudgetBreakdown:
    """Sum accommodation, food, transport, activities, and buffer."""
    cfg = settings or get_settings()
    nights = _nights(request)
    travelers = request.travelers
    rooms = _rooms(travelers)
    items: list[CostItem] = []
    by_prov = ProvenanceAmounts()
    effective_food_tier = food_tier or request.hotel_preference

    hotel_est = estimate_costs(
        repo,
        [
            CostEstimateRequest(
                label=f"{hotel.name} × {nights} nights",
                kind="hotel",
                ref_id=hotel.id,
                nights=nights,
            )
        ],
    ).data[0]
    accommodation = hotel_est.amount_aed * rooms
    items.append(
        CostItem(
            category=CostCategory.ACCOMMODATION,
            label=hotel_est.label if rooms == 1 else f"{hotel_est.label} × {rooms} rooms",
            amount_aed=accommodation,
            provenance=hotel_est.provenance,
            ref_id=hotel.id,
        )
    )
    _add_provenance(by_prov, accommodation, hotel_est.provenance.kind)

    food_total = Decimal("0")
    for day in days:
        for activity in day.activities:
            if not activity.is_meal:
                continue
            try:
                restaurant = repo.restaurant(activity.activity_id)
            except KeyError:
                continue
            mid = (
                restaurant.price_per_person.min_aed + restaurant.price_per_person.max_aed
            ) / Decimal("2")
            amount = mid * travelers
            prov = restaurant.price_per_person.provenance
            if restaurant.tier != effective_food_tier:
                ranges = repo.price_ranges(category="food")
                tier_row = next(
                    (r for r in ranges if (r.tier or "") == effective_food_tier.value),
                    None,
                )
                if tier_row is not None:
                    amount = ((tier_row.min_aed + tier_row.max_aed) / Decimal("2")) * travelers
                    prov = tier_row.source
            food_total += amount
            items.append(
                CostItem(
                    category=CostCategory.FOOD,
                    label=f"{activity.meal_slot} day {day.day}",
                    amount_aed=amount,
                    provenance=prov,
                    ref_id=activity.activity_id,
                )
            )
            _add_provenance(by_prov, amount, prov.kind)

    meals_scheduled = sum(1 for d in days for a in d.activities if a.is_meal)
    expected_meals = request.num_days * 2
    if meals_scheduled < expected_meals:
        ranges = repo.price_ranges(category="food")
        tier_row = next(
            (r for r in ranges if (r.tier or "") == effective_food_tier.value),
            ranges[0] if ranges else None,
        )
        if tier_row is not None:
            per_meal = (tier_row.min_aed + tier_row.max_aed) / Decimal("2")
            missing = expected_meals - meals_scheduled
            amount = per_meal * travelers * missing
            food_total += amount
            items.append(
                CostItem(
                    category=CostCategory.FOOD,
                    label=f"estimated meals × {missing}",
                    amount_aed=amount,
                    provenance=tier_row.source,
                    ref_id=tier_row.id,
                )
            )
            _add_provenance(by_prov, amount, tier_row.source.kind)

    all_legs = [leg for day in days for leg in day.legs]
    transport_total, transport_note = _transport_chosen_total(repo, request, all_legs)
    fares = repo.fares()
    items.append(
        CostItem(
            category=CostCategory.TRANSPORT,
            label=f"transit ({transport_note}) + nol cards",
            amount_aed=transport_total,
            provenance=fares.source,
            ref_id="transport",
        )
    )
    _add_provenance(by_prov, transport_total, fares.source.kind)

    activities_total = Decimal("0")
    for day in days:
        for activity in day.activities:
            if activity.is_meal:
                continue
            try:
                priced = estimate_costs(
                    repo,
                    [
                        CostEstimateRequest(
                            label=activity.activity_id,
                            kind="attraction",
                            ref_id=activity.activity_id,
                            quantity=travelers,
                        )
                    ],
                ).data[0]
            except KeyError:
                continue
            activities_total += priced.amount_aed
            items.append(priced)
            _add_provenance(by_prov, priced.amount_aed, priced.provenance.kind)

    subtotal = accommodation + food_total + transport_total + activities_total
    buffer = subtotal * Decimal(str(cfg.budget_buffer_pct))
    buffer_prov = Provenance(
        kind=ProvenanceKind.ESTIMATED,
        source_name="Configured budget buffer",
        retrieved_at=None,
        reference_url=None,
    )
    items.append(
        CostItem(
            category=CostCategory.BUFFER,
            label=f"buffer {cfg.budget_buffer_pct}",
            amount_aed=buffer,
            provenance=buffer_prov,
        )
    )
    _add_provenance(by_prov, buffer, ProvenanceKind.ESTIMATED)

    total = subtotal + buffer
    alternatives = generate_alternatives(
        repo,
        request,
        hotel,
        days,
        candidates=candidates,
        food_tier=effective_food_tier,
    )
    return BudgetBreakdown(
        accommodation=accommodation,
        food=food_total,
        transport=transport_total,
        activities=activities_total,
        buffer=buffer,
        total=total,
        within_budget=total <= request.budget_aed,
        alternatives=alternatives,
        items=items,
        by_provenance=by_prov,
        minimum_feasible_aed=None,
    )


def generate_alternatives(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    *,
    candidates: CandidateSet | None = None,
    food_tier: HotelTier | None = None,
) -> list[BudgetAlternative]:
    """Ranked savings ideas. Each carries a typed change for ``adjust``."""
    alts: list[BudgetAlternative] = []
    nights = _nights(request)
    rooms = _rooms(request.travelers)
    food_tier = food_tier or request.hotel_preference

    try:
        current_idx = _TIER_ORDER.index(hotel.tier)
    except ValueError:
        current_idx = 1
    if current_idx > 0:
        cheaper = _TIER_ORDER[current_idx - 1]
        options = search_hotels(repo, tier=cheaper, nights=nights).data
        if options:
            candidate = min(
                options,
                key=lambda h: abs(float(midpoint_aed(h) - midpoint_aed(hotel))),
            )
            saving = (midpoint_aed(hotel) - midpoint_aed(candidate)) * nights * rooms
            if saving > 0:
                alts.append(
                    BudgetAlternative(
                        description=f"Switch hotel to {cheaper.value} tier ({candidate.name})",
                        saving_aed=saving,
                        change=HotelTierChange(tier=cheaper),
                    )
                )

    scheduled_ids = [a.activity_id for d in days for a in d.activities if not a.is_meal]
    free_pool: list[Attraction] = []
    if candidates is not None:
        free_pool = [
            p.item
            for p in (candidates.spare_attractions + candidates.attractions)
            if p.item.entry_price.amount_aed == 0 and p.item.id not in scheduled_ids
        ]
    if not free_pool:
        free_pool = [
            a
            for a in repo.attractions()
            if a.entry_price.amount_aed == 0 and a.id not in scheduled_ids
        ]

    for activity_id in scheduled_ids:
        try:
            current = repo.attraction(activity_id)
        except KeyError:
            continue
        if current.entry_price.amount_aed <= 0 or not free_pool:
            continue
        swap = free_pool[0]
        free_pool = free_pool[1:]
        saving = current.entry_price.amount_aed * request.travelers
        if saving > 0:
            alts.append(
                BudgetAlternative(
                    description=f"Swap {current.name} for free {swap.name}",
                    saving_aed=saving,
                    change=AttractionSwapChange(remove_id=current.id, add_id=swap.id),
                )
            )

    for day in days:
        for leg in day.legs:
            if leg.mode is not TransportMode.TAXI:
                continue
            alt_leg = compute_route(repo, leg.from_id, leg.to_id, TransportMode.METRO).data
            saving = leg.cost_aed - alt_leg.cost_aed
            if saving > 0:
                alts.append(
                    BudgetAlternative(
                        description=f"Use metro instead of taxi {leg.from_id}→{leg.to_id}",
                        saving_aed=saving,
                        change=TransportModeChange(
                            from_id=leg.from_id,
                            to_id=leg.to_id,
                            mode=TransportMode.METRO,
                        ),
                    )
                )

    try:
        food_idx = _TIER_ORDER.index(food_tier)
    except ValueError:
        food_idx = 1
    if food_idx > 0:
        cheaper_food = _TIER_ORDER[food_idx - 1]
        ranges = repo.price_ranges(category="food")
        current_row = next((r for r in ranges if (r.tier or "") == food_tier.value), None)
        cheap_row = next((r for r in ranges if (r.tier or "") == cheaper_food.value), None)
        if current_row and cheap_row:
            meals = request.num_days * 2
            cur_mid = (current_row.min_aed + current_row.max_aed) / 2
            cheap_mid = (cheap_row.min_aed + cheap_row.max_aed) / 2
            saving = (cur_mid - cheap_mid) * meals * request.travelers
            if saving > 0:
                alts.append(
                    BudgetAlternative(
                        description=f"Downgrade meals to {cheaper_food.value}",
                        saving_aed=saving,
                        change=FoodTierChange(tier=cheaper_food),
                    )
                )

    alts.sort(key=lambda a: a.saving_aed, reverse=True)
    seen: set[str] = set()
    unique: list[BudgetAlternative] = []
    for alt in alts:
        if alt.description in seen:
            continue
        seen.add(alt.description)
        unique.append(alt)
    return unique


def _hotel_travel_score(repo: Repository, hotel: Hotel, candidates: CandidateSet) -> int:
    top = candidates.attractions[:6]
    if not top:
        return 0
    return sum(
        compute_route(repo, hotel.id, pick.item.id, TransportMode.METRO).data.duration_minutes
        for pick in top
    )


def apply_alternative(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    food_tier: HotelTier,
    alternative: BudgetAlternative,
    candidates: CandidateSet | None,
    settings: Settings | None = None,
) -> tuple[Hotel, list[DayPlan], HotelTier]:
    """Apply one alternative and return the updated hotel, days, and food tier."""
    cfg = settings or get_settings()
    change = alternative.change
    new_hotel = hotel
    new_days = days
    new_food = food_tier

    if isinstance(change, HotelTierChange):
        options = search_hotels(repo, tier=change.tier, nights=_nights(request)).data
        if options and candidates is not None and candidates.attractions:
            new_hotel = min(options, key=lambda h: _hotel_travel_score(repo, h, candidates))
        elif options:
            new_hotel = options[0]
        if candidates is not None:
            new_days = plan_days(repo, request, new_hotel, candidates, settings=cfg)

    elif isinstance(change, AttractionSwapChange):
        new_days = []
        for day in days:
            acts = [
                (
                    activity.model_copy(update={"activity_id": change.add_id})
                    if activity.activity_id == change.remove_id and not activity.is_meal
                    else activity
                )
                for activity in day.activities
            ]
            new_days.append(day.model_copy(update={"activities": acts}))

    elif isinstance(change, TransportModeChange):
        new_days = []
        for day in days:
            new_legs = []
            for leg in day.legs:
                if leg.from_id == change.from_id and leg.to_id == change.to_id:
                    new_legs.append(
                        compute_route(repo, change.from_id, change.to_id, change.mode).data
                    )
                else:
                    new_legs.append(leg)
            new_days.append(day.model_copy(update={"legs": new_legs}))

    elif isinstance(change, FoodTierChange):
        new_food = change.tier

    return new_hotel, new_days, new_food


def adjust(
    repo: Repository,
    draft: DraftItinerary,
    *,
    settings: Settings | None = None,
    max_steps: int = 8,
) -> DraftItinerary:
    """Apply ranked alternatives until within budget, or set minimum_feasible_aed."""
    cfg = settings or get_settings()
    if draft.budget is None:
        raise ValueError("draft.budget is required before adjust")

    hotel = draft.hotel
    days = list(draft.days)
    food_tier = draft.food_tier or draft.request.hotel_preference
    budget = draft.budget

    if budget.within_budget:
        return draft

    applied: set[str] = set()
    for _ in range(max_steps):
        if budget.within_budget:
            break
        remaining = [a for a in budget.alternatives if a.description not in applied]
        if not remaining:
            break
        alt = remaining[0]
        applied.add(alt.description)
        hotel, days, food_tier = apply_alternative(
            repo,
            draft.request,
            hotel,
            days,
            food_tier,
            alt,
            draft.candidates,
            settings=cfg,
        )
        budget = compute_budget(
            repo,
            draft.request,
            hotel,
            days,
            food_tier=food_tier,
            settings=cfg,
            candidates=draft.candidates,
        )

    if not budget.within_budget:
        budget = budget.model_copy(update={"minimum_feasible_aed": budget.total})

    return draft.model_copy(
        update={
            "hotel": hotel,
            "days": days,
            "food_tier": food_tier,
            "budget": budget,
        }
    )


def build_draft(
    repo: Repository,
    request: TripRequest,
    *,
    settings: Settings | None = None,
    hotel_override: Hotel | None = None,
) -> DraftItinerary:
    """End-to-end deterministic draft: research → logistics → budget."""
    from planner.services.research import select_candidates

    cfg = settings or get_settings()
    candidates = select_candidates(repo, request, cfg)
    prepared = prepare(repo, request, cfg)
    hotel = hotel_override or choose_hotel(repo, request, candidates, prepared.hotel_options)
    days = plan_days(repo, request, hotel, candidates, cfg)
    food_tier = request.hotel_preference
    budget = compute_budget(
        repo,
        request,
        hotel,
        days,
        food_tier=food_tier,
        settings=cfg,
        candidates=candidates,
    )
    return DraftItinerary(
        request=request,
        hotel=hotel,
        days=days,
        budget=budget,
        candidates=candidates,
        food_tier=food_tier,
    )


def phrase_alternatives(
    alternatives: list[BudgetAlternative],
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> list[str]:
    """Rephrase ranked budget alternatives for the UI. Savings stay as provided."""
    if not alternatives:
        return []
    cfg = settings or get_settings()
    chat = model or get_chat_model("budget", cfg)
    lines = "\n".join(
        f"- save AED {format_aed(alt.saving_aed)}: {alt.description}" for alt in alternatives
    )
    system = (
        "Rephrase each budget alternative in plain language for a traveler.\n"
        f"{prompt_type_tag('budget_phrase')}\n"
        "Keep the AED savings unchanged. Do not invent new alternatives or amounts. "
        "Return one phrase per input alternative, in the same order."
    )
    result = structured_call(
        chat,
        PhrasedAlternatives,
        f"Rephrase these alternatives:\n{lines}",
        system=system,
    )
    if len(result.phrases) == len(alternatives):
        return [p.strip() for p in result.phrases if p.strip()]
    # Fall back to original descriptions if the model drops or invents rows.
    return [alt.description for alt in alternatives]
