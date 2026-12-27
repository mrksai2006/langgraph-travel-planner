"""Repository tests against the mini fixture dataset and the full seed."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from planner.data.build import run_quality_checks, write_sqlite
from planner.data.paths import DEFAULT_DB_PATH, SEED_DIR
from planner.data.quality import QualityReport, check_attractions, check_restaurants
from planner.data.repository import AttractionFilter, Repository
from planner.schemas.common import CrowdLevel, HotelTier

FIXTURE_SEED = Path(__file__).resolve().parents[1] / "fixtures" / "seed_mini"


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Iterator[Repository]:
    db_path = tmp_path / "fixture.db"
    # Build a tiny sqlite from the fixture seed dir by temporarily pointing checks.
    # Reuse write_sqlite with manually loaded/checked rows.
    report = QualityReport()
    neighborhoods = json.loads((FIXTURE_SEED / "neighborhoods.json").read_text())
    attractions = check_attractions(
        json.loads((FIXTURE_SEED / "attractions.json").read_text()), report
    )
    restaurants = check_restaurants(
        json.loads((FIXTURE_SEED / "restaurants.json").read_text()), report
    )
    hotels = json.loads((FIXTURE_SEED / "hotels.json").read_text())
    metros = json.loads((FIXTURE_SEED / "metro_stations.json").read_text())
    price_ranges = json.loads((FIXTURE_SEED / "price_ranges.json").read_text())
    assert report.ok, [e.message for e in report.errors]
    cleaned = {
        "neighborhoods": neighborhoods,
        "attractions": attractions,
        "restaurants": restaurants,
        "hotels": hotels,
        "metro_stations": metros,
        "price_ranges": price_ranges,
        "fares": json.loads((FIXTURE_SEED / "fares.json").read_text()),
        "calendar": json.loads((FIXTURE_SEED / "calendar.json").read_text()),
        "climate_normals": json.loads((FIXTURE_SEED / "climate_normals.json").read_text()),
    }
    write_sqlite(db_path, cleaned)
    repo = Repository(db_path=db_path, seed_dir=FIXTURE_SEED)
    yield repo
    repo.close()


def test_fixture_repo_reads_neighborhood_and_filters(fixture_repo: Repository) -> None:
    nhoods = fixture_repo.neighborhoods()
    assert len(nhoods) >= 1
    first = nhoods[0]
    assert fixture_repo.neighborhood(first.id).name == first.name

    culture = fixture_repo.attractions(AttractionFilter(tags=("culture",)))
    assert culture
    assert all("culture" in a.tags for a in culture)

    low = fixture_repo.attractions(AttractionFilter(crowd_level=CrowdLevel.LOW))
    assert all(a.crowd_level is CrowdLevel.LOW for a in low)


def test_fixture_repo_hotels_and_fares(fixture_repo: Repository) -> None:
    hotels = fixture_repo.hotels()
    assert hotels
    budget = fixture_repo.hotels(tier=HotelTier.BUDGET)
    assert all(h.tier is HotelTier.BUDGET for h in budget)

    fares = fixture_repo.fares()
    assert fares.nol_fare(1, "silver") == Decimal("3.00")
    assert fares.nol_fare(3, "silver") == Decimal("7.50")
    assert Decimal(str(fares.payload["taxi"]["per_km_aed"])) == Decimal("2.45")


def test_json_fallback_when_db_missing(tmp_path: Path) -> None:
    missing_db = tmp_path / "does-not-exist.db"
    with Repository(db_path=missing_db, seed_dir=FIXTURE_SEED) as repo:
        assert repo.using_sqlite is False
        assert repo.attractions()
        assert repo.climate_normals()
        assert len(repo.climate_normals()) == 12
        assert repo.friday_prayer_window().start.hour == 12


def test_full_seed_passes_quality_checks() -> None:
    report, cleaned = run_quality_checks()
    assert report.ok, [f"{e.collection}/{e.record_id}: {e.message}" for e in report.errors]
    assert len(cleaned["neighborhoods"]) >= 10
    assert len(cleaned["attractions"]) >= 50
    assert len(cleaned["restaurants"]) >= 80
    assert len(cleaned["hotels"]) >= 30
    assert len(cleaned["metro_stations"]) >= 40


def test_example_request_coverage_in_seed() -> None:
    """Culture, local food, beaches, and enough low-crowd options for a 4-day plan."""
    db_path = DEFAULT_DB_PATH if DEFAULT_DB_PATH.exists() else Path("/tmp/x.db")
    with Repository(db_path=db_path, seed_dir=SEED_DIR) as repo:
        attrs = repo.attractions()
        culture = [a for a in attrs if "culture" in a.tags]
        beaches = [a for a in attrs if "beaches" in a.tags or a.category == "beach"]
        local_food_places = [a for a in attrs if "local_food" in a.tags]
        local_food_rests = repo.restaurants(tags=["local_food"])
        low_crowd = repo.attractions(AttractionFilter(crowd_level=CrowdLevel.LOW))
        budget_hotels = repo.hotels(tier=HotelTier.BUDGET)

        assert len(culture) >= 8
        assert len(beaches) >= 4
        assert len(local_food_places) + len(local_food_rests) >= 10
        assert len(low_crowd) >= 12  # enough for ~3–4 picks/day over 4 days
        assert budget_hotels


def test_built_sqlite_round_trip(tmp_path: Path) -> None:
    report, cleaned = run_quality_checks()
    assert report.ok
    db_path = tmp_path / "roundtrip.db"
    write_sqlite(db_path, cleaned)
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "attractions" in tables
        assert "documents" in tables
        count = conn.execute("SELECT COUNT(*) FROM attractions").fetchone()[0]
        assert count == len(cleaned["attractions"])
    finally:
        conn.close()

    with Repository(db_path=db_path, seed_dir=SEED_DIR) as repo:
        assert repo.using_sqlite is True
        assert len(repo.attractions()) == len(cleaned["attractions"])
        assert repo.fares().payload["nol_card_cost_aed"] == "25"
