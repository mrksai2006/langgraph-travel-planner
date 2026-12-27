"""Local Dubai transport model (research §5) and RTA fare pricing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any

from planner.data.repository import FareTable, MetroStation
from planner.schemas.common import (
    GeoPoint,
    Provenance,
    ProvenanceKind,
    TransportMode,
)
from planner.tools.geo import haversine_km, nearest

WALK_SPEED_KMH = 4.5
WALK_DETOUR = 1.3
ROAD_DETOUR = 1.35
BUS_SPEED_KMH = 18.0
BUS_WAIT_MINUTES = 8.0
METRO_MINUTES_PER_STATION = 2.5
METRO_TRANSFER_PENALTY_MINUTES = 5.0
TAXI_PEAK_KMH = 30.0
TAXI_OFFPEAK_KMH = 45.0

# Morning and evening peaks in Dubai local time (hour of day, inclusive start).
_PEAK_HOURS = frozenset({7, 8, 17, 18, 19})

_ESTIMATED_MODEL = Provenance(
    kind=ProvenanceKind.ESTIMATED,
    source_name="Local transport model (research §5)",
    retrieved_at=None,
    reference_url=None,
)


@dataclass(frozen=True)
class PricedLeg:
    """Duration, distance, and cost produced by the local transport model."""

    mode: TransportMode
    duration_minutes: int
    distance_km: float
    cost_aed: Decimal
    cost_provenance: Provenance
    notes: tuple[str, ...] = ()


def walk_minutes(distance_km: float) -> float:
    """Walking time in minutes for a haversine distance (with path detour)."""
    return (distance_km * WALK_DETOUR / WALK_SPEED_KMH) * 60.0


def road_km(haversine: float) -> float:
    return haversine * ROAD_DETOUR


def is_taxi_peak(depart_at: datetime | None) -> bool:
    if depart_at is None:
        return False
    return depart_at.hour in _PEAK_HOURS


def is_taxi_night(depart_at: datetime | None, taxi: dict[str, Any]) -> bool:
    """Night window uses street-hail night start fare (default 22:00–06:00)."""
    if depart_at is None:
        return False
    night_start = int(taxi.get("night_start_hour", 22))
    night_end = int(taxi.get("night_end_hour", 6))
    hour = depart_at.hour
    if night_start > night_end:
        return hour >= night_start or hour < night_end
    return night_start <= hour < night_end


def zones_crossed(zone_a: int, zone_b: int) -> int:
    """RTA-style zone count: same zone → 1, neighbours → 2, else 3+."""
    return abs(zone_a - zone_b) + 1


def nol_fare_for_zones(fares: FareTable, zone_a: int, zone_b: int) -> Decimal:
    return fares.nol_fare(zones_crossed(zone_a, zone_b), card_type="silver")


def verified_fare_provenance(fares: FareTable) -> Provenance:
    source = fares.source
    return Provenance(
        kind=ProvenanceKind.VERIFIED,
        source_name=source.source_name,
        retrieved_at=source.retrieved_at,
        reference_url=source.reference_url,
    )


def taxi_fare_aed(
    fares: FareTable,
    distance_km: float,
    *,
    depart_at: datetime | None = None,
    waiting_minutes: float = 0.0,
    salik_aed: Decimal = Decimal("0"),
    surcharges_aed: Decimal = Decimal("0"),
    street_hail: bool = True,
) -> Decimal:
    """RTA taxi formula: ``max(min_fare, base + km × 2.45 + waiting + salik + surcharges)``."""
    taxi = fares.payload["taxi"]
    per_km = Decimal(str(taxi["per_km_aed"]))
    waiting_rate = Decimal(str(taxi["waiting_per_minute_aed"]))
    if street_hail:
        if is_taxi_night(depart_at, taxi):
            base = Decimal(str(taxi["street_hail_night_start_aed"]))
        else:
            base = Decimal(str(taxi["street_hail_day_start_aed"]))
        min_fare = Decimal(str(taxi["street_hail_min_fare_aed"]))
    else:
        if is_taxi_night(depart_at, taxi):
            base = Decimal(str(taxi["ehail_overnight_start_aed"]))
        elif is_taxi_peak(depart_at):
            base = Decimal(str(taxi["ehail_peak_start_aed"]))
        else:
            base = Decimal(str(taxi["ehail_offpeak_start_aed"]))
        min_fare = Decimal(str(taxi["ehail_min_fare_aed"]))

    raw = (
        base
        + Decimal(str(distance_km)) * per_km
        + Decimal(str(waiting_minutes)) * waiting_rate
        + salik_aed
        + surcharges_aed
    )
    return max(min_fare, raw)


def _nearest_station(point: GeoPoint, stations: list[MetroStation]) -> MetroStation:
    station, _ = nearest(point, stations, location_of=lambda s: s.location)
    return station


def _interchanges(stations: list[MetroStation]) -> list[tuple[MetroStation, MetroStation]]:
    """Pairs of stations that share a name across different lines (transfer hubs)."""
    by_name: dict[str, list[MetroStation]] = {}
    for station in stations:
        by_name.setdefault(station.name.casefold(), []).append(station)
    pairs: list[tuple[MetroStation, MetroStation]] = []
    for group in by_name.values():
        for i, left in enumerate(group):
            for right in group[i + 1 :]:
                if left.line != right.line:
                    pairs.append((left, right))
                    pairs.append((right, left))
    return pairs


def _metro_station_hops(
    origin_station: MetroStation,
    dest_station: MetroStation,
    stations: list[MetroStation],
) -> tuple[int, float, tuple[str, ...]]:
    """Return (station hops, transfer penalty minutes, notes)."""
    if origin_station.line == dest_station.line:
        hops = abs(origin_station.line_order - dest_station.line_order)
        return hops, 0.0, ()

    best: tuple[int, float, tuple[str, ...]] | None = None
    for hub_a, hub_b in _interchanges(stations):
        if hub_a.line != origin_station.line or hub_b.line != dest_station.line:
            continue
        hops = abs(origin_station.line_order - hub_a.line_order) + abs(
            hub_b.line_order - dest_station.line_order
        )
        notes = (f"transfer at {hub_a.name}",)
        candidate = (hops, METRO_TRANSFER_PENALTY_MINUTES, notes)
        if best is None or candidate[0] < best[0]:
            best = candidate

    if best is not None:
        return best

    # No shared hub in the dataset: approximate via order-distance plus a transfer.
    hops = abs(origin_station.line_order - dest_station.line_order) + 2
    return hops, METRO_TRANSFER_PENALTY_MINUTES, ("approximate cross-line transfer",)


def estimate_walk(origin: GeoPoint, dest: GeoPoint) -> PricedLeg:
    straight = haversine_km(origin, dest)
    minutes = walk_minutes(straight)
    return PricedLeg(
        mode=TransportMode.WALK,
        duration_minutes=max(0, round(minutes)),
        distance_km=straight * WALK_DETOUR,
        cost_aed=Decimal("0"),
        cost_provenance=_ESTIMATED_MODEL,
    )


def estimate_metro(
    origin: GeoPoint,
    dest: GeoPoint,
    stations: list[MetroStation],
    fares: FareTable,
) -> PricedLeg:
    if not stations:
        raise ValueError("metro estimate requires at least one station")
    origin_st = _nearest_station(origin, stations)
    dest_st = _nearest_station(dest, stations)
    hops, transfer_min, notes = _metro_station_hops(origin_st, dest_st, stations)
    walk_to = walk_minutes(haversine_km(origin, origin_st.location))
    walk_from = walk_minutes(haversine_km(dest_st.location, dest))
    duration = walk_to + hops * METRO_MINUTES_PER_STATION + transfer_min + walk_from
    cost = nol_fare_for_zones(fares, origin_st.zone, dest_st.zone)
    straight = haversine_km(origin, dest)
    return PricedLeg(
        mode=TransportMode.METRO,
        duration_minutes=max(0, round(duration)),
        distance_km=straight * WALK_DETOUR,
        cost_aed=cost,
        cost_provenance=verified_fare_provenance(fares),
        notes=(
            f"via {origin_st.name} → {dest_st.name}",
            f"zones={zones_crossed(origin_st.zone, dest_st.zone)}",
            *notes,
        ),
    )


def estimate_bus(
    origin: GeoPoint,
    dest: GeoPoint,
    stations: list[MetroStation],
    fares: FareTable,
) -> PricedLeg:
    straight = haversine_km(origin, dest)
    km = road_km(straight)
    duration = (km / BUS_SPEED_KMH) * 60.0 + BUS_WAIT_MINUTES
    if stations:
        origin_st = _nearest_station(origin, stations)
        dest_st = _nearest_station(dest, stations)
        cost = nol_fare_for_zones(fares, origin_st.zone, dest_st.zone)
        zone_note = f"zones={zones_crossed(origin_st.zone, dest_st.zone)}"
    else:
        cost = fares.nol_fare(1, card_type="silver")
        zone_note = "zones=1 (default)"
    return PricedLeg(
        mode=TransportMode.BUS,
        duration_minutes=max(0, round(duration)),
        distance_km=km,
        cost_aed=cost,
        cost_provenance=verified_fare_provenance(fares),
        notes=(zone_note,),
    )


def estimate_taxi(
    origin: GeoPoint,
    dest: GeoPoint,
    fares: FareTable,
    *,
    depart_at: datetime | None = None,
) -> PricedLeg:
    straight = haversine_km(origin, dest)
    km = road_km(straight)
    speed = TAXI_PEAK_KMH if is_taxi_peak(depart_at) else TAXI_OFFPEAK_KMH
    duration = (km / speed) * 60.0
    cost = taxi_fare_aed(fares, km, depart_at=depart_at, street_hail=True)
    return PricedLeg(
        mode=TransportMode.TAXI,
        duration_minutes=max(0, round(duration)),
        distance_km=km,
        cost_aed=cost,
        cost_provenance=_ESTIMATED_MODEL,
        notes=(f"speed={speed:.0f} km/h",),
    )


def estimate_leg(
    origin: GeoPoint,
    dest: GeoPoint,
    mode: TransportMode | str,
    stations: list[MetroStation],
    fares: FareTable,
    *,
    depart_at: datetime | None = None,
) -> PricedLeg:
    """Estimate a single leg with the local transport model."""
    resolved = TransportMode(mode)
    if resolved is TransportMode.WALK:
        return estimate_walk(origin, dest)
    if resolved is TransportMode.METRO:
        return estimate_metro(origin, dest, stations, fares)
    if resolved is TransportMode.BUS:
        return estimate_bus(origin, dest, stations, fares)
    if resolved is TransportMode.TAXI:
        return estimate_taxi(origin, dest, fares, depart_at=depart_at)
    raise ValueError(f"unsupported mode: {mode!r}")


def model_provenance(*, retrieved_at: datetime | None = None) -> Provenance:
    return Provenance(
        kind=ProvenanceKind.ESTIMATED,
        source_name="Local transport model (research §5)",
        retrieved_at=retrieved_at or datetime.now(UTC),
        reference_url=None,
    )


def matrix_provenance(*, computed_at: datetime | None = None) -> Provenance:
    return Provenance(
        kind=ProvenanceKind.ESTIMATED,
        source_name="Precomputed travel matrix",
        retrieved_at=computed_at or datetime.now(UTC),
        reference_url=None,
    )


def parse_depart_time(value: datetime | time | None) -> datetime | None:
    """Normalize an optional depart-at into a timezone-aware datetime for peak/night checks."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    # Bare time: attach a fixed reference date so hour-based checks still work.
    return datetime(2026, 1, 1, value.hour, value.minute, value.second, tzinfo=UTC)
