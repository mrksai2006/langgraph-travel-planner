"""Clustering, hotel choice, and day sequencing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.common import CrowdTolerance, HotelTier
from planner.schemas.request import TripRequest
from planner.services.logistics import (
    choose_hotel,
    cluster_attractions,
    plan_days,
    prepare,
    sequence_day,
)
from planner.services.research import select_candidates


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


@pytest.fixture()
def request_4d() -> TripRequest:
    return TripRequest(
        num_days=4,
        start_date=date(2026, 11, 2),
        budget_aed=Decimal("5000"),
        travelers=1,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.LOW,
        destination="Dubai",
        raw_text="example",
    )


def test_cluster_determinism(repo: Repository) -> None:
    attractions = repo.attractions()[:16]
    a = cluster_attractions(attractions, 4, seed=42)
    b = cluster_attractions(attractions, 4, seed=42)
    assert [[x.id for x in day] for day in a] == [[x.id for x in day] for day in b]
    assert len(a) == 4
    assert sum(len(day) for day in a) == len(attractions)


def test_prepare_and_choose_hotel(repo: Repository, request_4d: TripRequest) -> None:
    prepared = prepare(repo, request_4d)
    assert prepared.hotel_options
    assert all(h.tier is HotelTier.BUDGET for h in prepared.hotel_options)
    candidates = select_candidates(repo, request_4d, Settings())
    hotel = choose_hotel(repo, request_4d, candidates, prepared.hotel_options)
    assert hotel.tier is HotelTier.BUDGET


def test_sequence_respects_opening_hours(repo: Repository, request_4d: TripRequest) -> None:
    candidates = select_candidates(repo, request_4d, Settings())
    hotel = choose_hotel(repo, request_4d, candidates)
    days = plan_days(repo, request_4d, hotel, candidates, Settings())
    assert len(days) == 4
    start = request_4d.start_date or date(2026, 11, 2)
    for day in days:
        day_date = date.fromordinal(start.toordinal() + day.day - 1)
        meal_slots = {a.meal_slot for a in day.activities if a.is_meal}
        assert "lunch" in meal_slots
        assert "dinner" in meal_slots
        for activity in day.activities:
            if activity.is_meal:
                continue
            attraction = repo.attraction(activity.activity_id)
            from datetime import datetime

            start_dt = datetime.combine(day_date, activity.start)
            end_dt = datetime.combine(day_date, activity.end)
            assert attraction.hours.covers(start_dt, end_dt), (
                activity.activity_id,
                activity.start,
                activity.end,
            )


def test_mosque_avoids_friday_prayer(repo: Repository) -> None:
    mosque = repo.attraction("attr_jumeirah_mosque")
    hotel = repo.hotels(tier=HotelTier.BUDGET)[0]
    friday = date(2026, 11, 6)  # Friday
    assert friday.weekday() == 4
    day = sequence_day(
        repo,
        day_number=1,
        day_date=friday,
        hotel=hotel,
        attractions=[mosque],
        restaurants=repo.restaurants()[:10],
        food_tier=HotelTier.BUDGET,
        prefer_local_food=True,
        used_restaurants=set(),
        settings=Settings(),
    )
    prayer = repo.friday_prayer_window()
    for activity in day.activities:
        if activity.activity_id != mosque.id:
            continue
        # No overlap with prayer window.
        assert not (activity.start < prayer.end and activity.end > prayer.start)
        assert activity.start >= prayer.end or activity.end <= prayer.start
