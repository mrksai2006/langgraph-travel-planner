"""Unit tests for places, hotels, prices, and weather tools."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from planner.data.build import write_sqlite
from planner.data.quality import QualityReport, check_attractions, check_restaurants
from planner.data.repository import Repository
from planner.schemas.common import GeoPoint, HotelTier, ProvenanceKind
from planner.schemas.places import Attraction, Hotel, Restaurant
from planner.tools.hotels import search_hotels
from planner.tools.places import search_places
from planner.tools.prices import CostEstimateRequest, estimate_costs
from planner.tools.weather import get_weather

FIXTURE_SEED = Path(__file__).resolve().parents[1] / "fixtures" / "seed_mini"


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Iterator[Repository]:
    report = QualityReport()
    cleaned = {
        "neighborhoods": json.loads((FIXTURE_SEED / "neighborhoods.json").read_text()),
        "attractions": check_attractions(
            json.loads((FIXTURE_SEED / "attractions.json").read_text()), report
        ),
        "restaurants": check_restaurants(
            json.loads((FIXTURE_SEED / "restaurants.json").read_text()), report
        ),
        "hotels": json.loads((FIXTURE_SEED / "hotels.json").read_text()),
        "metro_stations": json.loads((FIXTURE_SEED / "metro_stations.json").read_text()),
        "price_ranges": json.loads((FIXTURE_SEED / "price_ranges.json").read_text()),
        "fares": json.loads((FIXTURE_SEED / "fares.json").read_text()),
        "calendar": json.loads((FIXTURE_SEED / "calendar.json").read_text()),
        "climate_normals": json.loads((FIXTURE_SEED / "climate_normals.json").read_text()),
    }
    assert report.ok
    db_path = tmp_path / "tools.db"
    write_sqlite(db_path, cleaned)
    repo = Repository(db_path=db_path, seed_dir=FIXTURE_SEED)
    yield repo
    repo.close()


def test_search_places_tags_and_near_sort(fixture_repo: Repository) -> None:
    result = search_places(fixture_repo, "attraction", tags=("culture",), limit=10)
    assert result.data
    assert all(isinstance(p, Attraction) for p in result.data)
    assert all("culture" in p.tags for p in result.data if isinstance(p, Attraction))

    near = GeoPoint(lat=25.2635, lng=55.2972)
    sorted_result = search_places(fixture_repo, "attraction", near=near, limit=5)
    assert sorted_result.data
    distances = [
        (p.location.lat - near.lat) ** 2 + (p.location.lng - near.lng) ** 2
        for p in sorted_result.data
    ]
    assert distances == sorted(distances)


def test_search_places_restaurants(fixture_repo: Repository) -> None:
    result = search_places(fixture_repo, "restaurant", limit=20)
    assert result.data
    assert all(isinstance(p, Restaurant) for p in result.data)


def test_search_hotels_by_tier(fixture_repo: Repository) -> None:
    result = search_hotels(fixture_repo, tier=HotelTier.BUDGET, nights=3)
    assert result.data
    assert all(isinstance(h, Hotel) for h in result.data)
    assert all(h.tier is HotelTier.BUDGET for h in result.data)
    assert any("3 nights" in w for w in result.warnings)


def test_estimate_costs_published_then_fallback(fixture_repo: Repository) -> None:
    attractions = fixture_repo.attractions()
    assert attractions
    published = estimate_costs(
        fixture_repo,
        [
            CostEstimateRequest(
                label=attractions[0].name,
                kind="attraction",
                ref_id=attractions[0].id,
            )
        ],
    )
    assert published.fallback_used is False
    assert published.data[0].amount_aed == attractions[0].entry_price.amount_aed
    assert published.data[0].provenance.kind is attractions[0].entry_price.provenance.kind

    fallback = estimate_costs(
        fixture_repo,
        [
            CostEstimateRequest(
                label="Generic casual meal",
                kind="price_range",
                category="food",
                tier="casual",
            )
        ],
    )
    assert fallback.fallback_used is True
    assert fallback.data[0].amount_aed == (Decimal("40") + Decimal("90")) / 2


def test_get_weather_climate_normals(fixture_repo: Repository) -> None:
    july = date(2026, 7, 15)
    january = date(2026, 1, 10)
    result = get_weather(fixture_repo, [july, january])
    assert len(result.data) == 2
    assert result.data[0].date == july
    assert result.data[0].high_c > result.data[1].high_c  # July hotter than January
    assert result.provenance.kind is ProvenanceKind.ESTIMATED
    assert result.fallback_used is False
    assert any("climate normals" in w.lower() for w in result.warnings)
