"""Unit tests for curated-dataset quality checks."""

from __future__ import annotations

from planner.data.quality import (
    QualityReport,
    check_attractions,
    haversine_m,
    normalize_name,
    opening_hours_parseable,
)


def test_normalize_name_strips_noise() -> None:
    assert normalize_name("  Al-Fahidi Historical!") == "alfahidihistorical"


def test_haversine_same_point_is_zero() -> None:
    assert haversine_m(25.2, 55.3, 25.2, 55.3) == 0.0


def test_opening_hours_parseable_rejects_inverted_window() -> None:
    bad = {
        "always_open": False,
        "monday": [{"start": "18:00", "end": "09:00"}],
    }
    assert opening_hours_parseable(bad) is False


def test_attraction_missing_provenance_is_error() -> None:
    report = QualityReport()
    check_attractions(
        [
            {
                "id": "a1",
                "name": "Test",
                "category": "museum",
                "lat": 25.2,
                "lng": 55.3,
                "neighborhood_id": "n1",
                "visit_minutes": 60,
                "price_aed": "0",
                "crowd_level": "low",
                "opening_hours": {"always_open": True},
                "outdoor": False,
            }
        ],
        report,
    )
    assert not report.ok
    assert any(issue.code == "missing_provenance" for issue in report.errors)
