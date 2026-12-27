"""Unit tests for haversine, metro lookup, zone fares, and the taxi formula."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from planner.data.build import write_sqlite
from planner.data.repository import Repository
from planner.schemas.common import GeoPoint, ProvenanceKind, TransportMode
from planner.tools.geo import haversine_km
from planner.tools.routes import compute_route
from planner.tools.transport import (
    estimate_metro,
    estimate_taxi,
    estimate_walk,
    taxi_fare_aed,
    zones_crossed,
)

FIXTURE_SEED = Path(__file__).resolve().parents[1] / "fixtures" / "seed_mini"


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Repository:
    import json

    from planner.data.quality import QualityReport, check_attractions, check_restaurants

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
    db_path = tmp_path / "transport.db"
    write_sqlite(db_path, cleaned)
    return Repository(db_path=db_path, seed_dir=FIXTURE_SEED)


def test_haversine_zero_and_known_distance() -> None:
    a = GeoPoint(lat=25.2048, lng=55.2708)
    assert haversine_km(a, a) == pytest.approx(0.0, abs=1e-9)
    # Roughly 1 degree of latitude ≈ 111 km.
    b = GeoPoint(lat=26.2048, lng=55.2708)
    assert haversine_km(a, b) == pytest.approx(111.2, abs=1.0)


def test_zones_crossed() -> None:
    assert zones_crossed(1, 1) == 1
    assert zones_crossed(1, 2) == 2
    assert zones_crossed(1, 3) == 3
    assert zones_crossed(3, 1) == 3


def test_taxi_formula_minimum_and_night_start(fixture_repo: Repository) -> None:
    fares = fixture_repo.fares()
    # Very short hop must still pay the street-hail minimum.
    day = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    short = taxi_fare_aed(fares, 0.5, depart_at=day, street_hail=True)
    assert short == Decimal("12.00")

    # Longer hop: base 5 + km * 2.45, above the minimum.
    longer = taxi_fare_aed(fares, 10.0, depart_at=day, street_hail=True)
    assert longer == Decimal("5.00") + Decimal("10") * Decimal("2.45")

    night = datetime(2026, 11, 1, 23, 0, tzinfo=UTC)
    night_short = taxi_fare_aed(fares, 0.2, depart_at=night, street_hail=True)
    assert night_short == Decimal("12.00")
    # Night start is 5.50; with enough km the base shows through above min.
    night_long = taxi_fare_aed(fares, 10.0, depart_at=night, street_hail=True)
    assert night_long == Decimal("5.50") + Decimal("10") * Decimal("2.45")


def test_metro_station_lookup_and_zone_fare(fixture_repo: Repository) -> None:
    stations = fixture_repo.metro_stations()
    fares = fixture_repo.fares()
    # Two Red-line stations in the mini fixture (Centrepoint zone 3 → GGICO zone 2).
    origin = GeoPoint(lat=25.2303111, lng=55.3911232)  # Centrepoint
    dest = GeoPoint(lat=25.2494824, lng=55.3399801)  # GGICO
    leg = estimate_metro(origin, dest, stations, fares)
    assert leg.mode is TransportMode.METRO
    assert leg.cost_aed == fares.nol_fare(2, "silver")
    assert leg.cost_provenance.kind is ProvenanceKind.VERIFIED
    assert leg.duration_minutes > 0


def test_walk_is_free_and_estimated(fixture_repo: Repository) -> None:
    a = GeoPoint(lat=25.26, lng=55.30)
    b = GeoPoint(lat=25.27, lng=55.31)
    leg = estimate_walk(a, b)
    assert leg.cost_aed == Decimal("0")
    assert leg.duration_minutes > 0
    assert leg.cost_provenance.kind is ProvenanceKind.ESTIMATED


def test_taxi_leg_provenance_is_estimated(fixture_repo: Repository) -> None:
    fares = fixture_repo.fares()
    a = GeoPoint(lat=25.26, lng=55.30)
    b = GeoPoint(lat=25.20, lng=55.27)
    leg = estimate_taxi(a, b, fares, depart_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC))
    assert leg.cost_provenance.kind is ProvenanceKind.ESTIMATED
    assert leg.cost_aed >= Decimal("12.00")


def test_compute_route_fallback_when_matrix_missing(fixture_repo: Repository) -> None:
    attractions = fixture_repo.attractions()
    assert len(attractions) >= 2
    a, b = attractions[0], attractions[1]
    result = compute_route(fixture_repo, a.id, b.id, TransportMode.TAXI)
    assert result.fallback_used is True
    assert result.from_cache is False
    assert result.data.source.kind is ProvenanceKind.ESTIMATED
    assert result.data.cost_aed >= Decimal("12.00")

    metro = compute_route(fixture_repo, a.id, b.id, TransportMode.METRO)
    assert metro.data.source.kind is ProvenanceKind.VERIFIED
    assert metro.fallback_used is True


def test_compute_route_uses_matrix_when_present(tmp_path: Path, fixture_repo: Repository) -> None:
    import json

    from planner.data.quality import QualityReport, check_attractions, check_restaurants
    from planner.data.travel_matrix import build_travel_matrix_from_repo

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
    matrix = build_travel_matrix_from_repo(fixture_repo)
    db_path = tmp_path / "with_matrix.db"
    write_sqlite(db_path, cleaned, travel_matrix=matrix)
    with Repository(db_path=db_path, seed_dir=FIXTURE_SEED) as repo:
        attractions = repo.attractions()
        a, b = attractions[0], attractions[1]
        hit = compute_route(repo, a.id, b.id, TransportMode.WALK)
        assert hit.from_cache is True
        assert hit.fallback_used is False
        row = repo.travel_matrix_lookup(a.id, b.id, "walk")
        assert row is not None
        assert hit.data.duration_minutes == row.minutes
