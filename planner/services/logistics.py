"""Hotel choice, geographic clustering, day sequencing, and mode selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import numpy as np
from langchain_core.language_models.chat_models import BaseChatModel
from sklearn.cluster import KMeans

from planner.config import (
    LOGISTICS_DAY_START_HOUR,
    LOGISTICS_DINNER_END,
    LOGISTICS_DINNER_START,
    LOGISTICS_LUNCH_END,
    LOGISTICS_LUNCH_START,
    LOGISTICS_MEAL_MINUTES,
    Settings,
    get_settings,
)
from planner.data.repository import Repository
from planner.schemas.common import GeoPoint, HotelTier, TransportMode
from planner.schemas.logistics import DayPlan, RouteLeg, ScheduledActivity, TravelMatrix
from planner.schemas.places import Attraction, CandidateSet, Hotel, Restaurant
from planner.schemas.request import TripRequest
from planner.services.research import normalize_interest
from planner.tools.geo import haversine_km
from planner.tools.hotels import search_hotels
from planner.tools.routes import compute_route

HOT_MONTHS = frozenset({5, 6, 7, 8, 9})
HOT_WINDOW_START = time(11, 0)
HOT_WINDOW_END = time(16, 0)
WALK_PREFERRED_MAX_MIN = 15
METRO_PREFERRED_MAX_MIN = 45


@dataclass(frozen=True)
class PrepareResult:
    hotel_options: list[Hotel]
    transit_baseline: TravelMatrix


def _parse_hhmm(value: str) -> time:
    hour_s, minute_s = value.split(":", 1)
    return time(int(hour_s), int(minute_s))


def _combine(day: date, clock: time) -> datetime:
    return datetime(day.year, day.month, day.day, clock.hour, clock.minute, clock.second)


def _add_minutes(moment: datetime, minutes: int) -> datetime:
    return moment + timedelta(minutes=minutes)


def prepare(
    repo: Repository,
    request: TripRequest,
    settings: Settings | None = None,
) -> PrepareResult:
    """Hotel-area options and an empty transit baseline (filled after candidates exist)."""
    _ = settings  # reserved for future transit precompute knobs
    nights = max(1, request.num_days - 1 or 1)
    result = search_hotels(repo, tier=request.hotel_preference, nights=nights)
    options = list(result.data)
    if not options:
        # Fall back to any hotel so the pipeline can still produce a draft.
        options = list(repo.hotels())
    return PrepareResult(hotel_options=options, transit_baseline=TravelMatrix(entries=[]))


def choose_hotel(
    repo: Repository,
    request: TripRequest,
    candidates: CandidateSet,
    hotel_options: list[Hotel] | None = None,
) -> Hotel:
    """Pick the hotel that minimizes average travel time to the top attraction candidates."""
    options = hotel_options
    if options is None:
        options = prepare(repo, request).hotel_options
    options = [h for h in options if h.tier == request.hotel_preference] or list(options)
    if not options:
        raise ValueError("no hotels available for the requested tier")

    top = [pick.item for pick in candidates.attractions[: max(4, request.num_days * 2)]]
    if not top:
        return options[0]

    best = options[0]
    best_score = float("inf")
    for hotel in options:
        total = 0.0
        for attraction in top:
            leg = compute_route(
                repo,
                hotel.id,
                attraction.id,
                TransportMode.METRO,
            ).data
            total += leg.duration_minutes
        avg = total / len(top)
        if avg < best_score:
            best_score = avg
            best = hotel
    return best


def cluster_attractions(
    attractions: list[Attraction],
    num_days: int,
    *,
    seed: int = 42,
) -> list[list[Attraction]]:
    """K-means on coordinates with rebalancing so each day has a usable set."""
    if num_days < 1:
        raise ValueError("num_days must be at least 1")
    if not attractions:
        return [[] for _ in range(num_days)]

    if len(attractions) <= num_days:
        clusters: list[list[Attraction]] = [[] for _ in range(num_days)]
        for idx, attraction in enumerate(attractions):
            clusters[idx % num_days].append(attraction)
        return clusters

    k = min(num_days, len(attractions))
    coords = np.array([[a.location.lat, a.location.lng] for a in attractions], dtype=float)
    model = KMeans(n_clusters=k, n_init=10, random_state=seed)
    labels = model.fit_predict(coords)

    clusters = [[] for _ in range(num_days)]
    for attraction, label in zip(attractions, labels, strict=True):
        clusters[int(label)].append(attraction)

    # If k < num_days (few points), leave trailing days empty then rebalance.
    return _rebalance_clusters(clusters, attractions)


def _rebalance_clusters(
    clusters: list[list[Attraction]],
    all_attractions: list[Attraction],
) -> list[list[Attraction]]:
    """Move extras from oversized days into empty/small days."""
    num_days = len(clusters)
    if num_days == 0:
        return clusters
    target = max(1, len(all_attractions) // num_days)
    max_size = max(target + 1, 4)

    # Fill empty clusters from the largest ones.
    for day_idx, cluster in enumerate(clusters):
        if cluster:
            continue
        donor_idx = max(range(num_days), key=lambda i: len(clusters[i]))
        if len(clusters[donor_idx]) <= 1:
            continue
        clusters[day_idx].append(clusters[donor_idx].pop())

    # Trim oversized clusters.
    for day_idx, cluster in enumerate(clusters):
        while len(cluster) > max_size:
            moved = cluster.pop()
            recipient = min(range(num_days), key=lambda i: len(clusters[i]))
            if recipient == day_idx and all(len(c) >= max_size for c in clusters):
                cluster.append(moved)
                break
            clusters[recipient].append(moved)
    return clusters


def choose_mode(
    repo: Repository,
    origin_id: str,
    dest_id: str,
    depart_at: datetime | None = None,
) -> RouteLeg:
    """Pick walk / metro / bus / taxi by duration, preferring cheaper public transit."""
    if origin_id == dest_id:
        return compute_route(repo, origin_id, dest_id, TransportMode.WALK, depart_at).data

    candidates: list[RouteLeg] = []
    for mode in (
        TransportMode.WALK,
        TransportMode.METRO,
        TransportMode.BUS,
        TransportMode.TAXI,
    ):
        candidates.append(compute_route(repo, origin_id, dest_id, mode, depart_at).data)

    walk = next(leg for leg in candidates if leg.mode is TransportMode.WALK)
    if walk.duration_minutes <= WALK_PREFERRED_MAX_MIN:
        return walk

    public = [
        leg
        for leg in candidates
        if leg.mode in {TransportMode.METRO, TransportMode.BUS}
        and leg.duration_minutes <= METRO_PREFERRED_MAX_MIN * 2
    ]
    if public:
        # Prefer shorter; break ties on cost.
        public.sort(key=lambda leg: (leg.duration_minutes, leg.cost_aed))
        best_public = public[0]
        taxi = next(leg for leg in candidates if leg.mode is TransportMode.TAXI)
        # Taxi only when much faster and the public option is long.
        if (
            best_public.duration_minutes > METRO_PREFERRED_MAX_MIN
            and taxi.duration_minutes + 10 < best_public.duration_minutes
        ):
            return taxi
        return best_public

    return next(leg for leg in candidates if leg.mode is TransportMode.TAXI)


def _is_mosque(attraction: Attraction) -> bool:
    return attraction.category.lower() == "mosque" or "mosque" in {
        t.lower() for t in attraction.tags
    }


def _fits_hours(attraction: Attraction, start: datetime, end: datetime) -> bool:
    return attraction.hours.covers(start, end)


def _outdoor_hot_conflict(attraction: Attraction, start: datetime, end: datetime) -> bool:
    if not attraction.outdoor and attraction.category.lower() != "beach":
        return False
    if start.month not in HOT_MONTHS:
        return False
    # Overlap with 11:00–16:00.
    visit_start = start.time()
    visit_end = end.time()
    return visit_start < HOT_WINDOW_END and visit_end > HOT_WINDOW_START


def _pick_restaurant(
    restaurants: list[Restaurant],
    near: GeoPoint,
    used: set[str],
    food_tier: HotelTier,
    prefer_local_food: bool,
) -> Restaurant | None:
    pool = [r for r in restaurants if r.id not in used]
    if not pool:
        return None
    tiered = [r for r in pool if r.tier == food_tier] or pool
    if prefer_local_food:
        local = [
            r
            for r in tiered
            if "local_food" in {t.lower() for t in r.tags}
            or r.cuisine.lower() in {"emirati", "lebanese", "persian", "yemeni"}
        ]
        if local:
            tiered = local
    return min(tiered, key=lambda r: haversine_km(near, r.location))


def sequence_day(
    repo: Repository,
    *,
    day_number: int,
    day_date: date,
    hotel: Hotel,
    attractions: list[Attraction],
    restaurants: list[Restaurant],
    food_tier: HotelTier,
    prefer_local_food: bool,
    used_restaurants: set[str],
    settings: Settings | None = None,
    day_start_at: time | None = None,
) -> DayPlan:
    """Nearest-neighbor day plan from the hotel with lunch and dinner windows."""
    _ = settings  # day clocks are module constants for the MVP
    day_start = _combine(day_date, day_start_at or time(LOGISTICS_DAY_START_HOUR, 0))
    lunch_start = _combine(day_date, _parse_hhmm(LOGISTICS_LUNCH_START))
    lunch_end = _combine(day_date, _parse_hhmm(LOGISTICS_LUNCH_END))
    dinner_start = _combine(day_date, _parse_hhmm(LOGISTICS_DINNER_START))
    dinner_end = _combine(day_date, _parse_hhmm(LOGISTICS_DINNER_END))
    prayer = repo.friday_prayer_window()
    prayer_start = _combine(day_date, prayer.start)
    prayer_end = _combine(day_date, prayer.end)

    remaining = list(attractions)
    cursor = hotel.location
    cursor_id = hotel.id
    cursor_time = day_start
    activities: list[ScheduledActivity] = []
    legs: list[RouteLeg] = []
    lunch_placed = False
    dinner_placed = False

    def travel_to(dest_id: str, dest_loc: GeoPoint) -> RouteLeg:
        nonlocal cursor, cursor_id, cursor_time
        leg = choose_mode(repo, cursor_id, dest_id, cursor_time)
        legs.append(leg)
        cursor_time = _add_minutes(cursor_time, leg.duration_minutes)
        cursor = dest_loc
        cursor_id = dest_id
        return leg

    def place_meal(slot: str, window_start: datetime, window_end: datetime) -> None:
        nonlocal cursor_time, lunch_placed, dinner_placed
        restaurant = _pick_restaurant(
            restaurants,
            cursor,
            used_restaurants,
            food_tier,
            prefer_local_food,
        )
        if restaurant is None:
            if slot == "lunch":
                lunch_placed = True
            else:
                dinner_placed = True
            return
        # Wait for the window before traveling when we are early.
        if cursor_time < window_start:
            cursor_time = window_start
        travel_to(restaurant.id, restaurant.location)
        start = cursor_time if cursor_time >= window_start else window_start
        # If travel overran the preferred window, still schedule a meal after arrival.
        end = _add_minutes(start, LOGISTICS_MEAL_MINUTES)
        if end.date() != day_date:
            end = _combine(day_date, time(23, 0))
        if end <= start:
            end = _add_minutes(start, 30)
        meal_slot = "lunch" if slot == "lunch" else "dinner"
        activities.append(
            ScheduledActivity(
                start=start.time(),
                end=end.time(),
                activity_id=restaurant.id,
                is_meal=True,
                meal_slot=meal_slot,  # type: ignore[arg-type]
                kind="restaurant",
            )
        )
        used_restaurants.add(restaurant.id)
        cursor_time = end
        if slot == "lunch":
            lunch_placed = True
        else:
            dinner_placed = True

    # Prefer indoor / non-hot outdoor slots around midday in hot months.
    def attraction_priority(attr: Attraction) -> tuple[float, float]:
        dist = haversine_km(cursor, attr.location)
        hot_penalty = 0.0
        midday = day_date.month in HOT_MONTHS and cursor_time.time() >= HOT_WINDOW_START
        outdoorish = attr.outdoor or attr.category.lower() == "beach"
        if midday and outdoorish:
            hot_penalty = 50.0
        return (hot_penalty + dist, dist)

    safety = 0
    while remaining and safety < 50:
        safety += 1
        # Insert lunch when we reach the window.
        if not lunch_placed and cursor_time >= lunch_start - timedelta(minutes=20):
            if cursor_time > lunch_end:
                lunch_placed = True
            else:
                place_meal("lunch", lunch_start, lunch_end)
                continue

        remaining.sort(key=attraction_priority)
        placed = False
        for idx, attraction in enumerate(list(remaining)):
            visit = attraction.avg_visit_minutes
            # Estimate arrival after a metro-ish travel allowance.
            est_travel = max(
                5,
                int(haversine_km(cursor, attraction.location) / 0.5),
            )
            arrive = _add_minutes(cursor_time, est_travel)
            leave = _add_minutes(arrive, visit)

            if leave.time() > time(21, 30) and leave.date() == day_date:
                continue
            if not _fits_hours(attraction, arrive, leave):
                # Try starting at the next open interval.
                intervals = attraction.hours.intervals_on(day_date.weekday())
                if attraction.hours.always_open:
                    intervals = []
                fitted = False
                for interval in intervals:
                    open_at = _combine(day_date, interval.start)
                    if open_at < cursor_time:
                        open_at = cursor_time
                    trial_arrive = _add_minutes(open_at, est_travel)
                    if trial_arrive.time() < interval.start:
                        trial_arrive = _combine(day_date, interval.start)
                    trial_leave = _add_minutes(trial_arrive, visit)
                    if trial_leave.time() <= interval.end and _fits_hours(
                        attraction, trial_arrive, trial_leave
                    ):
                        arrive = trial_arrive
                        leave = trial_leave
                        fitted = True
                        break
                if not fitted:
                    continue

            if (
                _is_mosque(attraction)
                and day_date.weekday() == 4  # Friday
                and arrive < prayer_end
                and leave > prayer_start
            ):
                # Push after prayer.
                arrive = prayer_end
                leave = _add_minutes(arrive, visit)
                if not _fits_hours(attraction, arrive, leave):
                    continue

            if _outdoor_hot_conflict(attraction, arrive, leave):
                # Try morning slot if we still can.
                morning_leave = _combine(day_date, HOT_WINDOW_START)
                morning_arrive = _add_minutes(morning_leave, -visit)
                if morning_arrive >= day_start and cursor_time <= morning_arrive:
                    arrive = max(cursor_time, morning_arrive)
                    leave = _add_minutes(arrive, visit)
                    if _outdoor_hot_conflict(attraction, arrive, leave):
                        # Defer outdoor to after 16:00.
                        arrive = max(cursor_time, _combine(day_date, HOT_WINDOW_END))
                        leave = _add_minutes(arrive, visit)
                        if not _fits_hours(attraction, arrive, leave):
                            continue
                elif cursor_time.time() < HOT_WINDOW_END:
                    arrive = max(cursor_time, _combine(day_date, HOT_WINDOW_END))
                    leave = _add_minutes(arrive, visit)
                    if not _fits_hours(attraction, arrive, leave):
                        continue

            travel_to(attraction.id, attraction.location)
            if cursor_time < arrive:
                cursor_time = arrive
            end_time = _add_minutes(cursor_time, visit)
            if not _fits_hours(
                attraction, cursor_time, end_time
            ) and not attraction.hours.is_open_at(cursor_time):
                remaining.pop(idx)
                continue
            activities.append(
                ScheduledActivity(
                    start=cursor_time.time(),
                    end=end_time.time(),
                    activity_id=attraction.id,
                    is_meal=False,
                    kind="attraction",
                )
            )
            cursor_time = end_time
            remaining.pop(idx)
            placed = True
            break

        if not placed:
            break

    if not lunch_placed:
        place_meal("lunch", lunch_start, lunch_end)
    if not dinner_placed and (activities or lunch_placed):
        if cursor_time < dinner_start:
            cursor_time = dinner_start
        place_meal("dinner", dinner_start, dinner_end)

    # Return to hotel optionally as a final leg (not an activity).
    if activities and cursor_id != hotel.id:
        legs.append(choose_mode(repo, cursor_id, hotel.id, cursor_time))

    theme_bits = sorted({a.category for a in attractions[:3]})
    theme = ", ".join(theme_bits) if theme_bits else "Dubai day"
    return DayPlan(day=day_number, theme=theme, activities=activities, legs=legs)


DEFAULT_TRIP_START = date(2026, 11, 2)


def trip_start_date(request: TripRequest) -> date:
    """Requested start date, or the fixed default the rules also assume."""
    return request.start_date or DEFAULT_TRIP_START


def prefers_local_food(request: TripRequest) -> bool:
    return any(normalize_interest(i) in {"local food", "food"} for i in request.interests)


def candidate_restaurants(candidates: CandidateSet) -> list[Restaurant]:
    """Primary then spare restaurants, deduplicated in rank order."""
    seen: set[str] = set()
    out: list[Restaurant] = []
    for pick in [*candidates.restaurants, *candidates.spare_restaurants]:
        if pick.item.id not in seen:
            seen.add(pick.item.id)
            out.append(pick.item)
    return out


def plan_days(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    candidates: CandidateSet,
    settings: Settings | None = None,
) -> list[DayPlan]:
    """Cluster primary candidates and sequence each day."""
    cfg = settings or get_settings()
    attractions = [pick.item for pick in candidates.attractions]
    # Ensure must_include items are present.
    by_id = {a.id: a for a in attractions}
    for pick in candidates.spare_attractions:
        if pick.item.id not in by_id and len(attractions) < request.num_days * 4:
            attractions.append(pick.item)
            by_id[pick.item.id] = pick.item

    clusters = cluster_attractions(
        attractions,
        request.num_days,
        seed=cfg.research_cluster_seed,
    )
    uniq_rest = candidate_restaurants(candidates)

    prefer_local = prefers_local_food(request)
    food_tier = request.hotel_preference
    start = trip_start_date(request)
    used_restaurants: set[str] = set()
    days: list[DayPlan] = []
    for offset, cluster in enumerate(clusters):
        day_date = start + timedelta(days=offset)
        days.append(
            sequence_day(
                repo,
                day_number=offset + 1,
                day_date=day_date,
                hotel=hotel,
                attractions=cluster,
                restaurants=uniq_rest,
                food_tier=food_tier,
                prefer_local_food=prefer_local,
                used_restaurants=used_restaurants,
                settings=cfg,
            )
        )
    return days


def build_transit_baseline(
    repo: Repository,
    hotel: Hotel,
    candidates: CandidateSet,
) -> TravelMatrix:
    """Precompute metro legs from the hotel to top candidates (for logistics_prepare)."""
    from planner.schemas.logistics import TravelMatrixEntry

    entries: list[TravelMatrixEntry] = []
    for pick in candidates.attractions[:12]:
        leg = compute_route(repo, hotel.id, pick.item.id, TransportMode.METRO).data
        entries.append(
            TravelMatrixEntry(
                from_id=leg.from_id,
                to_id=leg.to_id,
                mode=leg.mode,
                duration_minutes=leg.duration_minutes,
                distance_km=leg.distance_km,
            )
        )
    return TravelMatrix(entries=entries)


def midpoint_aed(hotel: Hotel) -> Decimal:
    return (hotel.nightly_aed.min_aed + hotel.nightly_aed.max_aed) / Decimal("2")


def explain_hotel_choice(
    hotel: Hotel,
    request: TripRequest,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> str:
    """LLM phrasing of an already-chosen hotel (facts come from tools/services)."""
    from pydantic import Field

    from planner.llm import get_chat_model, prompt_type_tag, structured_call
    from planner.schemas.common import SchemaModel

    class HotelChoiceExplanation(SchemaModel):
        summary: str = Field(min_length=1)

    system = (
        "Explain a Dubai hotel-area choice in one or two sentences.\n"
        f"{prompt_type_tag('logistics_explain')}\n"
        "Use only the facts provided. Do not invent prices or travel times."
    )
    cfg = settings or get_settings()
    chat = model or get_chat_model("logistics", cfg)
    prompt = (
        f"Hotel: {hotel.name} in {hotel.neighborhood} (tier {hotel.tier.value}). "
        f"Traveler prefers {request.hotel_preference.value} hotels for a "
        f"{request.num_days}-day Dubai trip focused on "
        f"{', '.join(request.interests) or 'a balanced mix'}."
    )
    result = structured_call(chat, HotelChoiceExplanation, prompt, system=system)
    return result.summary.strip()
