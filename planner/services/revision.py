"""Deterministic fixes for review issues routed back to research or logistics."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from planner.config import (
    LOGISTICS_DAY_START_HOUR,
    NORMAL_DAY_HOURS_CAP,
    STRICT_DAY_HOURS_CAP,
    Settings,
    get_settings,
)
from planner.data.repository import Repository
from planner.schemas.common import HotelTier, IssueCategory, Severity
from planner.schemas.logistics import DayPlan
from planner.schemas.places import Attraction, CandidateSet, Hotel, RankedPick
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewIssue
from planner.services.logistics import (
    candidate_restaurants,
    prefers_local_food,
    sequence_day,
    trip_start_date,
)
from planner.services.research import (
    interest_match_score,
    matches_must,
    normalize_interest,
    restaurant_interest_score,
    score_attraction,
)
from planner.services.review import day_span_hours

_FOOD_INTERESTS = {"local food", "food"}
_START_SHIFT_STEP_MIN = 30
_LATEST_DAY_START = time(13, 0)


def blockers(issues: list[ReviewIssue], *categories: IssueCategory) -> list[ReviewIssue]:
    wanted = set(categories)
    return [i for i in issues if i.severity is Severity.BLOCKER and i.category in wanted]


def revise_candidates(
    repo: Repository,
    request: TripRequest,
    candidates: CandidateSet,
    issues: list[ReviewIssue],
    *,
    settings: Settings | None = None,
) -> tuple[CandidateSet, list[str]]:
    """Fix preference and missing-info blockers by reshaping the candidate set."""
    cfg = settings or get_settings()
    attractions = list(candidates.attractions)
    spares = list(candidates.spare_attractions)
    restaurants = list(candidates.restaurants)
    notes: list[str] = []

    relevant = blockers(issues, IssueCategory.PREFERENCE, IssueCategory.MISSING_INFO)
    removed = {i.target for i in relevant if i.category is IssueCategory.MISSING_INFO}
    if removed:
        attractions = [p for p in attractions if p.item.id not in removed]
        spares = [p for p in spares if p.item.id not in removed]
        restaurants = [p for p in restaurants if p.item.id not in removed]
        notes.append(f"dropped incomplete places: {', '.join(sorted(removed))}")

    for issue in relevant:
        if issue.category is not IssueCategory.PREFERENCE or not issue.target.startswith(
            "interest:"
        ):
            continue
        interest = issue.target.split(":", 1)[1]
        if normalize_interest(interest) in _FOOD_INTERESTS:
            pool = [*candidates.spare_restaurants, *candidates.restaurants]
            pool += [
                RankedPick(item=r, score=0.0)
                for r in repo.restaurants()
                if r.id not in {p.item.id for p in pool}
            ]
            match = next(
                (p for p in pool if restaurant_interest_score(p.item, [interest]) >= 0.7),
                None,
            )
            if match is not None:
                restaurants = [match, *[p for p in restaurants if p.item.id != match.item.id]]
                notes.append(f"prioritized {match.item.name} for {interest!r}")
            continue

        promoted = _best_for_interest(repo, request, interest, attractions, spares, cfg)
        if promoted is None:
            notes.append(f"no dataset place covers {interest!r}")
            continue
        spares = [p for p in spares if p.item.id != promoted.item.id]
        attractions = [promoted, *attractions]
        # Keep the day load constant: demote the weakest non-forced pick to the spares.
        if len(attractions) > len(candidates.attractions):
            demoted = attractions.pop()
            spares = [demoted, *spares]
        notes.append(f"promoted {promoted.item.name} for {interest!r}")

    revised = candidates.model_copy(
        update={
            "attractions": attractions,
            "spare_attractions": spares,
            "restaurants": restaurants,
        }
    )
    return revised, notes


def _best_for_interest(
    repo: Repository,
    request: TripRequest,
    interest: str,
    attractions: list[RankedPick[Attraction]],
    spares: list[RankedPick[Attraction]],
    settings: Settings,
) -> RankedPick[Attraction] | None:
    current = {p.item.id for p in attractions}
    for pick in spares:
        if interest_match_score(pick.item, [interest]) > 0:
            return pick
    pool = [
        a
        for a in repo.attractions()
        if a.id not in current
        and interest_match_score(a, [interest]) > 0
        and not any(matches_must(token, a) for token in request.must_avoid)
    ]
    if not pool:
        return None
    best = max(pool, key=lambda a: score_attraction(a, request, settings).total)
    return RankedPick(item=best, score=score_attraction(best, request, settings).total)


def _resequence(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    day: DayPlan,
    attractions: list[Attraction],
    candidates: CandidateSet,
    food_tier: HotelTier,
    settings: Settings,
    start_at: time | None = None,
) -> DayPlan:
    used = {a.activity_id for d in days if d.day != day.day for a in d.activities if a.is_meal}
    return sequence_day(
        repo,
        day_number=day.day,
        day_date=trip_start_date(request) + timedelta(days=day.day - 1),
        hotel=hotel,
        attractions=attractions,
        restaurants=candidate_restaurants(candidates),
        food_tier=food_tier,
        prefer_local_food=prefers_local_food(request),
        used_restaurants=used,
        settings=settings,
        day_start_at=start_at,
    ).model_copy(update={"theme": day.theme})


def _day_attractions(repo: Repository, day: DayPlan, drop: set[str]) -> list[Attraction]:
    out: list[Attraction] = []
    for activity in day.activities:
        if activity.is_meal or activity.activity_id in drop:
            continue
        try:
            out.append(repo.attraction(activity.activity_id))
        except KeyError:
            continue
    return out


def _shift(clock: time, minutes: int) -> time:
    moment = datetime(2000, 1, 1, clock.hour, clock.minute) + timedelta(minutes=minutes)
    return moment.time()


def _shorten_day(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    day: DayPlan,
    candidates: CandidateSet,
    food_tier: HotelTier,
    settings: Settings,
    cap_hours: int,
) -> tuple[DayPlan, str]:
    """Start the day later in 30-minute steps; drop the last stop if that is not enough."""
    attractions = _day_attractions(repo, day, set())
    while True:
        start = time(LOGISTICS_DAY_START_HOUR, 0)
        while start <= _LATEST_DAY_START:
            trial = _resequence(
                repo, request, hotel, days, day, attractions, candidates, food_tier, settings, start
            )
            if day_span_hours(trial) <= cap_hours:
                note = f"day {day.day} now starts {start.strftime('%H:%M')} to fit {cap_hours}h"
                return trial, note
            start = _shift(start, _START_SHIFT_STEP_MIN)
        if len(attractions) <= 1:
            return trial, f"day {day.day} could not fit {cap_hours}h"
        dropped = attractions.pop()
        note_drop = f"dropped {dropped.name} from day {day.day}"
        trial = _resequence(
            repo, request, hotel, days, day, attractions, candidates, food_tier, settings
        )
        if day_span_hours(trial) <= cap_hours:
            return trial, note_drop


def revise_schedule(
    repo: Repository,
    request: TripRequest,
    hotel: Hotel,
    days: list[DayPlan],
    candidates: CandidateSet,
    issues: list[ReviewIssue],
    *,
    food_tier: HotelTier | None = None,
    strict: bool = False,
    settings: Settings | None = None,
) -> tuple[list[DayPlan], list[str]]:
    """Fix schedule and duplicate blockers by re-sequencing only the affected days."""
    cfg = settings or get_settings()
    tier = food_tier or request.hotel_preference
    cap = STRICT_DAY_HOURS_CAP if strict else NORMAL_DAY_HOURS_CAP
    by_day = {d.day: d for d in days}
    notes: list[str] = []

    relevant = blockers(issues, IssueCategory.SCHEDULE, IssueCategory.DUPLICATE)
    drops: dict[int, set[str]] = {}
    long_days: set[int] = set()
    seen_ids: set[str] = set()
    duplicate_ids = {i.target for i in relevant if i.category is IssueCategory.DUPLICATE}
    hours_ids = {i.target for i in relevant if i.rule_id == "SCH-003"}

    for day in days:
        for activity in day.activities:
            if activity.is_meal:
                continue
            aid = activity.activity_id
            if aid in hours_ids or (aid in duplicate_ids and aid in seen_ids):
                drops.setdefault(day.day, set()).add(aid)
            seen_ids.add(aid)
    for issue in relevant:
        if issue.rule_id == "SCH-001" and issue.target.startswith("day:"):
            long_days.add(int(issue.target.split(":", 1)[1]))

    for day_number, drop in sorted(drops.items()):
        day = by_day[day_number]
        attractions = _day_attractions(repo, day, drop)
        by_day[day_number] = _resequence(
            repo, request, hotel, list(by_day.values()), day, attractions, candidates, tier, cfg
        )
        notes.append(f"day {day_number}: removed {', '.join(sorted(drop))} and re-sequenced")

    for day_number in sorted(long_days):
        day = by_day[day_number]
        revised, note = _shorten_day(
            repo, request, hotel, list(by_day.values()), day, candidates, tier, cfg, cap
        )
        by_day[day_number] = revised
        notes.append(note)

    return [by_day[d.day] for d in days], notes
