"""Offline data-quality checks for curated seed records (research §11)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any

# Dubai bounding box from research §11.
DUBAI_LAT_MIN = 24.6
DUBAI_LAT_MAX = 25.4
DUBAI_LNG_MIN = 54.9
DUBAI_LNG_MAX = 55.7

VISIT_MINUTES_MIN = 15
VISIT_MINUTES_MAX = 360
STALE_DAYS = 183  # ~6 months
DEDUP_DISTANCE_M = 50.0

_NAME_NOISE = re.compile(r"[^a-z0-9]+")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")


@dataclass
class QualityIssue:
    """One quality finding. Errors block the build; warnings do not."""

    level: str  # "error" | "warning"
    code: str
    message: str
    record_id: str | None = None
    collection: str | None = None


@dataclass
class QualityReport:
    errors: list[QualityIssue] = field(default_factory=list)
    warnings: list[QualityIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add_error(
        self,
        code: str,
        message: str,
        *,
        record_id: str | None = None,
        collection: str | None = None,
    ) -> None:
        self.errors.append(
            QualityIssue("error", code, message, record_id=record_id, collection=collection)
        )

    def add_warning(
        self,
        code: str,
        message: str,
        *,
        record_id: str | None = None,
        collection: str | None = None,
    ) -> None:
        self.warnings.append(
            QualityIssue("warning", code, message, record_id=record_id, collection=collection)
        )


def normalize_name(name: str) -> str:
    """Lowercase alphanumeric-only form used for deduplication."""
    return _NAME_NOISE.sub("", name.strip().lower())


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres."""
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def parse_as_of(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            try:
                return datetime.fromisoformat(text).date()
            except ValueError:
                return None
    return None


def _parse_clock(value: str) -> time | None:
    match = _TIME_RE.match(value.strip())
    if not match:
        return None
    hour, minute, second = match.groups()
    return time(int(hour), int(minute), int(second or 0))


def opening_hours_parseable(hours: Any) -> bool:
    """True when ``hours`` matches the seed opening-hours shape and intervals are valid."""
    if not isinstance(hours, dict):
        return False
    if hours.get("always_open") is True:
        return True
    days = (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )
    saw_day = False
    for day in days:
        intervals = hours.get(day, [])
        if intervals is None:
            continue
        if not isinstance(intervals, list):
            return False
        for interval in intervals:
            saw_day = True
            if not isinstance(interval, dict):
                return False
            start = interval.get("start")
            end = interval.get("end")
            if not isinstance(start, str) or not isinstance(end, str):
                return False
            start_t = _parse_clock(start)
            end_t = _parse_clock(end)
            if start_t is None or end_t is None or end_t <= start_t:
                return False
    return saw_day or hours.get("always_open") is True


def _money_ok(value: Any) -> bool:
    if value is None:
        return False
    try:
        return float(value) >= 0
    except (TypeError, ValueError):
        return False


def _require_provenance(record: dict[str, Any], report: QualityReport, collection: str) -> None:
    rid = str(record.get("id", "?"))
    for key in ("source_name", "source_url", "as_of", "provenance_kind"):
        if not record.get(key):
            report.add_error(
                "missing_provenance",
                f"missing {key}",
                record_id=rid,
                collection=collection,
            )
    kind = record.get("provenance_kind")
    if kind not in (None, "verified", "api", "estimated"):
        report.add_error(
            "bad_provenance_kind",
            f"provenance_kind={kind!r}",
            record_id=rid,
            collection=collection,
        )
    as_of = parse_as_of(record.get("as_of"))
    if record.get("as_of") and as_of is None:
        report.add_error(
            "bad_as_of",
            f"unparseable as_of={record.get('as_of')!r}",
            record_id=rid,
            collection=collection,
        )
    elif as_of is not None:
        age_days = (datetime.now(UTC).date() - as_of).days
        if age_days > STALE_DAYS:
            report.add_warning(
                "stale_as_of",
                f"as_of {as_of.isoformat()} is {age_days} days old (> {STALE_DAYS})",
                record_id=rid,
                collection=collection,
            )


def _require_coords(record: dict[str, Any], report: QualityReport, collection: str) -> None:
    rid = str(record.get("id", "?"))
    try:
        lat = float(record["lat"])
        lng = float(record["lng"])
    except (KeyError, TypeError, ValueError):
        report.add_error(
            "missing_coords",
            "lat/lng missing or not numeric",
            record_id=rid,
            collection=collection,
        )
        return
    if not (DUBAI_LAT_MIN <= lat <= DUBAI_LAT_MAX and DUBAI_LNG_MIN <= lng <= DUBAI_LNG_MAX):
        report.add_error(
            "outside_dubai_bbox",
            f"coords ({lat}, {lng}) outside Dubai bounding box",
            record_id=rid,
            collection=collection,
        )


def _dedupe_places(
    records: list[dict[str, Any]],
    report: QualityReport,
    collection: str,
    *,
    identity_fields: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Drop near-duplicates (same normalized name within 50 m). Keeps first occurrence.

    When ``identity_fields`` is set (for example ``("line",)`` for metro interchanges),
    records that differ on those fields are not treated as duplicates.
    """
    kept: list[dict[str, Any]] = []
    for record in records:
        name = normalize_name(str(record.get("name", "")))
        try:
            lat = float(record["lat"])
            lng = float(record["lng"])
        except (KeyError, TypeError, ValueError):
            kept.append(record)
            continue
        duplicate = False
        for prior in kept:
            if normalize_name(str(prior.get("name", ""))) != name:
                continue
            if any(record.get(field) != prior.get(field) for field in identity_fields):
                continue
            try:
                plat = float(prior["lat"])
                plng = float(prior["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            if haversine_m(lat, lng, plat, plng) < DEDUP_DISTANCE_M:
                report.add_warning(
                    "duplicate_place",
                    f"dropping duplicate of {prior.get('id')} ({record.get('name')})",
                    record_id=str(record.get("id", "?")),
                    collection=collection,
                )
                duplicate = True
                break
        if not duplicate:
            kept.append(record)
    return kept


def check_neighborhoods(
    records: list[dict[str, Any]], report: QualityReport
) -> list[dict[str, Any]]:
    collection = "neighborhoods"
    cleaned = _dedupe_places(records, report, collection)
    for record in cleaned:
        rid = str(record.get("id", "?"))
        _require_provenance(record, report, collection)
        _require_coords(record, report, collection)
        if not record.get("name"):
            report.add_error("missing_name", "name required", record_id=rid, collection=collection)
        if not record.get("nearest_metro"):
            report.add_error(
                "missing_metro",
                "nearest_metro required",
                record_id=rid,
                collection=collection,
            )
        if not record.get("vibe_tags"):
            report.add_error(
                "missing_category",
                "vibe_tags required",
                record_id=rid,
                collection=collection,
            )
    return cleaned


def check_attractions(records: list[dict[str, Any]], report: QualityReport) -> list[dict[str, Any]]:
    collection = "attractions"
    cleaned = _dedupe_places(records, report, collection)
    for record in cleaned:
        rid = str(record.get("id", "?"))
        _require_provenance(record, report, collection)
        _require_coords(record, report, collection)
        if not record.get("category"):
            report.add_error(
                "missing_category",
                "category required",
                record_id=rid,
                collection=collection,
            )
        if not record.get("neighborhood_id"):
            report.add_error(
                "missing_neighborhood",
                "neighborhood_id required",
                record_id=rid,
                collection=collection,
            )
        minutes = record.get("visit_minutes")
        if not isinstance(minutes, int) or not (VISIT_MINUTES_MIN <= minutes <= VISIT_MINUTES_MAX):
            report.add_error(
                "bad_visit_minutes",
                f"visit_minutes={minutes!r} must be int in "
                f"[{VISIT_MINUTES_MIN}, {VISIT_MINUTES_MAX}]",
                record_id=rid,
                collection=collection,
            )
        if not _money_ok(record.get("price_aed")):
            report.add_error(
                "bad_price",
                f"price_aed={record.get('price_aed')!r} must be non-negative",
                record_id=rid,
                collection=collection,
            )
        if not opening_hours_parseable(record.get("opening_hours")):
            report.add_error(
                "bad_opening_hours",
                "opening_hours missing or unparseable",
                record_id=rid,
                collection=collection,
            )
        if record.get("crowd_level") not in {"low", "medium", "high"}:
            report.add_error(
                "bad_crowd_level",
                f"crowd_level={record.get('crowd_level')!r}",
                record_id=rid,
                collection=collection,
            )
    return cleaned


def check_restaurants(records: list[dict[str, Any]], report: QualityReport) -> list[dict[str, Any]]:
    collection = "restaurants"
    cleaned = _dedupe_places(records, report, collection)
    for record in cleaned:
        rid = str(record.get("id", "?"))
        _require_provenance(record, report, collection)
        _require_coords(record, report, collection)
        if not record.get("cuisine"):
            report.add_error(
                "missing_category",
                "cuisine required",
                record_id=rid,
                collection=collection,
            )
        if not record.get("neighborhood_id"):
            report.add_error(
                "missing_neighborhood",
                "neighborhood_id required",
                record_id=rid,
                collection=collection,
            )
        if record.get("tier") not in {"budget", "mid_range", "upscale"}:
            report.add_error(
                "bad_tier",
                f"tier={record.get('tier')!r}",
                record_id=rid,
                collection=collection,
            )
        low = record.get("price_per_person_min_aed")
        high = record.get("price_per_person_max_aed")
        if not _money_ok(low) or not _money_ok(high):
            report.add_error(
                "bad_price",
                f"price range invalid: {low!r}–{high!r}",
                record_id=rid,
                collection=collection,
            )
        elif float(str(low)) > float(str(high)):
            report.add_error(
                "bad_price_order",
                f"min {low} > max {high}",
                record_id=rid,
                collection=collection,
            )
    return cleaned


def check_hotels(records: list[dict[str, Any]], report: QualityReport) -> list[dict[str, Any]]:
    collection = "hotels"
    cleaned = _dedupe_places(records, report, collection)
    for record in cleaned:
        rid = str(record.get("id", "?"))
        _require_provenance(record, report, collection)
        _require_coords(record, report, collection)
        if not record.get("neighborhood_id"):
            report.add_error(
                "missing_neighborhood",
                "neighborhood_id required",
                record_id=rid,
                collection=collection,
            )
        if record.get("tier") not in {"budget", "mid_range", "upscale"}:
            report.add_error(
                "bad_tier",
                f"tier={record.get('tier')!r}",
                record_id=rid,
                collection=collection,
            )
        low = record.get("nightly_min_aed")
        high = record.get("nightly_max_aed")
        if not _money_ok(low) or not _money_ok(high):
            report.add_error(
                "bad_price",
                f"nightly range invalid: {low!r}–{high!r}",
                record_id=rid,
                collection=collection,
            )
        elif float(str(low)) > float(str(high)):
            report.add_error(
                "bad_price_order",
                f"min {low} > max {high}",
                record_id=rid,
                collection=collection,
            )
    return cleaned


def check_metro_stations(
    records: list[dict[str, Any]], report: QualityReport
) -> list[dict[str, Any]]:
    collection = "metro_stations"
    cleaned = _dedupe_places(records, report, collection, identity_fields=("line",))
    for record in cleaned:
        rid = str(record.get("id", "?"))
        _require_provenance(record, report, collection)
        _require_coords(record, report, collection)
        if record.get("zone") is None:
            report.add_error("missing_zone", "zone required", record_id=rid, collection=collection)
        if record.get("line_order") is None:
            report.add_error(
                "missing_line_order",
                "line_order required",
                record_id=rid,
                collection=collection,
            )
    return cleaned


def check_price_ranges(
    records: list[dict[str, Any]], report: QualityReport
) -> list[dict[str, Any]]:
    collection = "price_ranges"
    for record in records:
        rid = str(record.get("id", record.get("category", "?")))
        _require_provenance(record, report, collection)
        low = record.get("min_aed")
        high = record.get("max_aed")
        if not _money_ok(low) or not _money_ok(high):
            report.add_error(
                "bad_price",
                f"range invalid: {low!r}–{high!r}",
                record_id=rid,
                collection=collection,
            )
        elif float(str(low)) > float(str(high)):
            report.add_error(
                "bad_price_order",
                f"min {low} > max {high}",
                record_id=rid,
                collection=collection,
            )
    return records


def check_fares(payload: dict[str, Any], report: QualityReport) -> dict[str, Any]:
    collection = "fares"
    _require_provenance(payload, report, collection)
    for row in payload.get("nol_zone_fares", []):
        if not _money_ok(row.get("fare_aed")):
            report.add_error(
                "bad_price",
                f"nol fare invalid: {row}",
                record_id=str(row.get("id", "?")),
                collection=collection,
            )
    taxi = payload.get("taxi", {})
    for key in ("per_km_aed", "street_hail_day_start_aed", "street_hail_min_fare_aed"):
        if not _money_ok(taxi.get(key)):
            report.add_error(
                "bad_price",
                f"taxi.{key}={taxi.get(key)!r}",
                record_id="taxi",
                collection=collection,
            )
    return payload


def check_calendar(payload: dict[str, Any], report: QualityReport) -> dict[str, Any]:
    collection = "calendar"
    _require_provenance(payload, report, collection)
    events = payload.get("events", [])
    if not isinstance(events, list) or not events:
        report.add_error(
            "missing_events",
            "calendar.events must be a non-empty list",
            collection=collection,
        )
    return payload


def check_climate_normals(payload: dict[str, Any], report: QualityReport) -> dict[str, Any]:
    collection = "climate_normals"
    _require_provenance(payload, report, collection)
    months = payload.get("months", [])
    if not isinstance(months, list) or len(months) != 12:
        report.add_error(
            "bad_months",
            "climate_normals.months must have 12 entries",
            collection=collection,
        )
        return payload
    for row in months:
        for key in ("high_c", "low_c", "precip_mm"):
            try:
                float(row[key])
            except (KeyError, TypeError, ValueError):
                report.add_error(
                    "bad_climate_value",
                    f"month {row.get('month')} missing numeric {key}",
                    collection=collection,
                )
    return payload
