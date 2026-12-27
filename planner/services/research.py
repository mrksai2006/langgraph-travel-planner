"""Destination research: interest mapping, scoring, and candidate selection."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import Field

from planner.config import Settings, get_settings
from planner.data.repository import Repository
from planner.llm import get_chat_model, prompt_type_tag, structured_call
from planner.schemas.common import CrowdLevel, CrowdTolerance, HotelTier, SchemaModel
from planner.schemas.places import (
    Attraction,
    CandidateSet,
    Neighborhood,
    RankedPick,
    Restaurant,
)
from planner.schemas.request import TripRequest
from planner.tools.places import search_places

JUSTIFY_PROMPT_TYPE = "research_justify"

# Seed-aligned interest vocabulary (implementationPlan Phase 4).
INTEREST_MAP: dict[str, dict[str, tuple[str, ...]]] = {
    "culture": {
        "categories": ("museum", "heritage", "mosque", "gallery", "district"),
        "tags": ("culture", "heritage", "history", "architecture"),
    },
    "local food": {
        "categories": (),
        "tags": ("local_food", "dining"),
    },
    "food": {
        "categories": (),
        "tags": ("local_food", "dining"),
    },
    "beaches": {
        "categories": ("beach", "waterfront"),
        "tags": ("beaches", "outdoor", "waterfront"),
    },
    "beach": {
        "categories": ("beach", "waterfront"),
        "tags": ("beaches", "outdoor", "waterfront"),
    },
    "shopping": {
        "categories": ("mall", "souk"),
        "tags": ("shopping",),
    },
    "family": {
        "categories": ("theme_park", "park", "aquarium"),
        "tags": ("family",),
    },
    "nature": {
        "categories": ("park", "garden", "nature"),
        "tags": ("nature", "outdoor"),
    },
}

_CROWD_RANK = {
    CrowdLevel.LOW: 0.0,
    CrowdLevel.MEDIUM: 0.5,
    CrowdLevel.HIGH: 1.0,
}

_TOLERANCE_CAP = {
    CrowdTolerance.LOW: 0.35,
    CrowdTolerance.MEDIUM: 0.7,
    CrowdTolerance.HIGH: 1.0,
}


def normalize_interest(raw: str) -> str:
    return " ".join(raw.strip().lower().replace("-", " ").split())


def interest_spec(interest: str) -> dict[str, tuple[str, ...]]:
    key = normalize_interest(interest)
    if key in INTEREST_MAP:
        return INTEREST_MAP[key]
    # Fallback: treat the token as both a tag and a category.
    token = key.replace(" ", "_")
    return {"categories": (token,), "tags": (token, key)}


def _token_match(needle: str, haystack: str) -> bool:
    n = normalize_interest(needle)
    h = normalize_interest(haystack)
    return n == h or n in h or h in n


def matches_must(text: str, attraction: Attraction) -> bool:
    """True when ``text`` matches id, name, tag, category, or neighborhood."""
    if _token_match(text, attraction.id) or _token_match(text, attraction.name):
        return True
    if _token_match(text, attraction.category) or _token_match(text, attraction.neighborhood):
        return True
    return any(_token_match(text, tag) for tag in attraction.tags)


def interest_match_score(attraction: Attraction, interests: list[str]) -> float:
    if not interests:
        return 0.5
    hits = 0
    for interest in interests:
        # Food interests are covered by restaurants, not attractions.
        if normalize_interest(interest) in {"local food", "food"}:
            continue
        spec = interest_spec(interest)
        tags = {t.lower() for t in attraction.tags}
        cats = {c.lower() for c in spec["categories"]}
        wanted = {t.lower() for t in spec["tags"]}
        if attraction.category.lower() in cats or tags.intersection(wanted):
            hits += 1
    non_food = [i for i in interests if normalize_interest(i) not in {"local food", "food"}]
    if not non_food:
        return 0.5
    return hits / len(non_food)


def restaurant_interest_score(restaurant: Restaurant, interests: list[str]) -> float:
    food_interests = [i for i in interests if normalize_interest(i) in {"local food", "food"}]
    if not food_interests:
        # Soft preference for local_food when the traveler did not ask for food.
        return 0.4 if "local_food" in {t.lower() for t in restaurant.tags} else 0.2
    tags = {t.lower() for t in restaurant.tags}
    cuisine = restaurant.cuisine.lower()
    score = 0.0
    for interest in food_interests:
        spec = interest_spec(interest)
        wanted = {t.lower() for t in spec["tags"]}
        if tags.intersection(wanted):
            score = max(score, 1.0)
        elif cuisine in {"emirati", "lebanese", "persian", "yemeni", "indian"}:
            score = max(score, 0.7)
        else:
            score = max(score, 0.3)
    return score


def crowd_penalty(level: CrowdLevel, tolerance: CrowdTolerance) -> float:
    """0 = fine, 1 = as bad as it gets for this traveler."""
    raw = _CROWD_RANK[level]
    cap = _TOLERANCE_CAP[tolerance]
    if raw <= cap:
        return raw * 0.5
    return min(1.0, raw)


def price_penalty(amount: Decimal, ceiling: Decimal = Decimal("350")) -> float:
    if ceiling <= 0:
        return 0.0
    return float(min(Decimal("1"), max(Decimal("0"), amount / ceiling)))


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    interest: float
    crowd: float
    rating: float
    price: float


def score_attraction(
    attraction: Attraction,
    request: TripRequest,
    settings: Settings,
) -> ScoreBreakdown:
    interest = interest_match_score(attraction, request.interests)
    crowd = 1.0 - crowd_penalty(attraction.crowd_level, request.crowd_tolerance)
    rating = 0.0
    if attraction.rating is not None and settings.research_w3_rating > 0:
        rating = attraction.rating / 5.0
    price = price_penalty(attraction.entry_price.amount_aed)
    total = (
        interest * settings.research_w1_interest
        + crowd * settings.research_w2_crowd
        + rating * settings.research_w3_rating
        - price * settings.research_w4_price
    )
    return ScoreBreakdown(
        total=total,
        interest=interest,
        crowd=crowd,
        rating=rating,
        price=price,
    )


def score_restaurant(
    restaurant: Restaurant,
    request: TripRequest,
    settings: Settings,
) -> float:
    interest = restaurant_interest_score(restaurant, request.interests)
    mid = (restaurant.price_per_person.min_aed + restaurant.price_per_person.max_aed) / 2
    price = price_penalty(mid, ceiling=Decimal("250"))
    # Prefer the traveler's hotel tier for meals.
    tier_bonus = 0.15 if restaurant.tier == request.hotel_preference else 0.0
    if request.hotel_preference is HotelTier.BUDGET and restaurant.tier is HotelTier.BUDGET:
        tier_bonus = 0.2
    return (
        interest * settings.research_w1_interest
        + 0.3
        + tier_bonus
        - price * settings.research_w4_price
    )


def _avoided(attraction: Attraction, must_avoid: list[str]) -> bool:
    return any(matches_must(token, attraction) for token in must_avoid)


def select_candidates(
    repo: Repository,
    request: TripRequest,
    settings: Settings | None = None,
) -> CandidateSet:
    """Rank attractions, restaurants, and neighborhoods for the trip request."""
    cfg = settings or get_settings()
    per_day = 4
    primary_count = max(per_day * request.num_days, per_day)
    spare_count = max(4, request.num_days * 2)

    attractions = list(repo.attractions())
    scored: list[RankedPick[Attraction]] = []
    for attraction in attractions:
        if _avoided(attraction, request.must_avoid):
            continue
        breakdown = score_attraction(attraction, request, cfg)
        scored.append(RankedPick(item=attraction, score=breakdown.total))

    # Force must_include to the front (high score boost).
    forced: list[RankedPick[Attraction]] = []
    remaining = list(scored)
    for token in request.must_include:
        match = next((p for p in remaining if matches_must(token, p.item)), None)
        if match is None:
            # Pull from the full dataset even if previously filtered.
            for attraction in attractions:
                if matches_must(token, attraction) and not _avoided(attraction, request.must_avoid):
                    match = RankedPick(item=attraction, score=10.0)
                    break
        if match is not None:
            forced.append(RankedPick(item=match.item, score=max(match.score, 10.0)))
            remaining = [p for p in remaining if p.item.id != match.item.id]

    remaining.sort(key=lambda p: p.score, reverse=True)
    ranked = forced + remaining

    # Cover each non-food interest at least once in the primary set when possible.
    primary: list[RankedPick[Attraction]] = []
    chosen_ids: set[str] = set()
    for interest in request.interests:
        if normalize_interest(interest) in {"local food", "food"}:
            continue
        for pick in ranked:
            if pick.item.id in chosen_ids:
                continue
            if interest_match_score(pick.item, [interest]) > 0:
                primary.append(pick)
                chosen_ids.add(pick.item.id)
                break

    for pick in ranked:
        if len(primary) >= primary_count:
            break
        if pick.item.id not in chosen_ids:
            primary.append(pick)
            chosen_ids.add(pick.item.id)

    spares = [p for p in ranked if p.item.id not in chosen_ids][:spare_count]

    restaurants = list(repo.restaurants())
    rest_ranked = sorted(
        (
            RankedPick(item=r, score=score_restaurant(r, request, cfg))
            for r in restaurants
            if not any(
                _token_match(token, r.name) or _token_match(token, r.id)
                for token in request.must_avoid
            )
        ),
        key=lambda p: p.score,
        reverse=True,
    )
    rest_primary = rest_ranked[: max(primary_count, 8)]
    rest_spares = rest_ranked[len(rest_primary) : len(rest_primary) + spare_count]

    # Neighborhood ranking via vibe tags overlapping interests.
    interest_tokens: set[str] = set()
    for interest in request.interests:
        spec = interest_spec(interest)
        interest_tokens.update(normalize_interest(t) for t in spec["tags"])
        interest_tokens.add(normalize_interest(interest))

    nhood_picks: list[RankedPick[Neighborhood]] = []
    for nhood in repo.neighborhoods():
        vibes = {normalize_interest(v) for v in nhood.vibe_tags}
        overlap = len(vibes.intersection(interest_tokens))
        score = overlap / max(1, len(interest_tokens)) if interest_tokens else 0.0
        nhood_picks.append(RankedPick(item=nhood, score=score))
    nhood_picks.sort(key=lambda p: p.score, reverse=True)

    # Touch the places tool so provenance stays in the tool path used by the agent.
    _ = search_places(repo, "attraction", tags=tuple(interest_tokens), limit=5)

    return CandidateSet(
        attractions=primary,
        restaurants=rest_primary,
        neighborhoods=nhood_picks,
        spare_attractions=spares,
        spare_restaurants=rest_spares,
    )


class PlaceJustification(SchemaModel):
    place_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class JustificationBatch(SchemaModel):
    justifications: list[PlaceJustification] = Field(default_factory=list)


_JUSTIFY_SYSTEM = f"""You justify Dubai place picks that already exist in the curated dataset.
{prompt_type_tag(JUSTIFY_PROMPT_TYPE)}

Rules:
- Only use place_id values from the provided candidate list.
- One short sentence per place explaining fit with the traveler's interests and crowd preference.
- Do NOT invent new places. Do NOT mention prices or visit durations.
- If unsure, skip the place rather than guessing an id.
"""


def _known_place_ids(candidates: CandidateSet) -> dict[str, str]:
    """Map id → display name for every ranked pick (primary + spares)."""
    known: dict[str, str] = {}
    for group in (
        candidates.attractions,
        candidates.spare_attractions,
        candidates.restaurants,
        candidates.spare_restaurants,
        candidates.neighborhoods,
    ):
        for pick in group:
            known[pick.item.id] = pick.item.name
    return known


def _apply_reasons(
    picks: list[RankedPick[Attraction]]
    | list[RankedPick[Restaurant]]
    | list[RankedPick[Neighborhood]],
    reasons: dict[str, str],
) -> None:
    for pick in picks:
        reason = reasons.get(pick.item.id)
        if reason:
            pick.reason = reason


def justify_candidates(
    candidates: CandidateSet,
    request: TripRequest,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> CandidateSet:
    """Attach short LLM reasons to picks. Unknown place ids from the LLM are discarded."""
    known = _known_place_ids(candidates)
    if not known:
        return candidates

    cfg = settings or get_settings()
    chat = model or get_chat_model("research", cfg)
    catalog = "\n".join(f"- {pid}: {name}" for pid, name in sorted(known.items()))
    prompt = (
        f"Traveler interests: {', '.join(request.interests) or 'general'}\n"
        f"Crowd tolerance: {request.crowd_tolerance.value}\n"
        f"Hotel preference: {request.hotel_preference.value}\n\n"
        f"Candidates (id: name):\n{catalog}\n\n"
        "Return a short justification for each relevant place_id."
    )
    batch = structured_call(chat, JustificationBatch, prompt, system=_JUSTIFY_SYSTEM)
    reasons: dict[str, str] = {}
    for item in batch.justifications:
        place_id = item.place_id.strip()
        if place_id in known:
            reasons[place_id] = item.reason.strip()

    _apply_reasons(candidates.attractions, reasons)
    _apply_reasons(candidates.spare_attractions, reasons)
    _apply_reasons(candidates.restaurants, reasons)
    _apply_reasons(candidates.spare_restaurants, reasons)
    _apply_reasons(candidates.neighborhoods, reasons)
    return candidates


def select_and_justify(
    repo: Repository,
    request: TripRequest,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> CandidateSet:
    """Score candidates then attach LLM justifications (dataset ids only)."""
    cfg = settings or get_settings()
    candidates = select_candidates(repo, request, settings=cfg)
    return justify_candidates(candidates, request, model=model, settings=cfg)
