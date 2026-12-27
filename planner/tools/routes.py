"""Route computation: travel matrix first, local transport model as fallback."""

from __future__ import annotations

from datetime import UTC, datetime, time

from planner.data.repository import Repository
from planner.schemas.common import GeoPoint, Provenance, ProvenanceKind, TransportMode
from planner.schemas.logistics import RouteLeg
from planner.tools.base import ToolResult, wrap_result
from planner.tools.transport import (
    estimate_leg,
    matrix_provenance,
    model_provenance,
    parse_depart_time,
)


def _resolve_point(repo: Repository, value: str | GeoPoint) -> tuple[str, GeoPoint]:
    if isinstance(value, GeoPoint):
        return (f"geo:{value.lat:.5f},{value.lng:.5f}", value)
    return value, repo.place_location(value)


def _cost_source(
    mode: TransportMode,
    fares_url: str | None,
    priced_source: Provenance,
    *,
    from_matrix: bool,
) -> Provenance:
    if mode is TransportMode.TAXI:
        return Provenance(
            kind=ProvenanceKind.ESTIMATED,
            source_name="RTA taxi formula (estimated distance)",
            retrieved_at=datetime.now(UTC),
            reference_url=fares_url,
        )
    if priced_source.kind is ProvenanceKind.VERIFIED:
        # Metro/bus zone fares come from the RTA table.
        return priced_source
    if from_matrix:
        return matrix_provenance()
    return model_provenance()


def compute_route(
    repo: Repository,
    origin: str | GeoPoint,
    dest: str | GeoPoint,
    mode: TransportMode | str,
    depart_at: datetime | time | None = None,
) -> ToolResult[RouteLeg]:
    """Return a priced ``RouteLeg`` for ``mode``.

    Looks up the precomputed travel matrix first. On a miss, falls back to the
    local transport model (walk / metro / bus / taxi).

    Provenance: RTA zone fares are ``verified``; computed legs and taxi fares are
    ``estimated``.
    """
    resolved_mode = TransportMode(mode)
    from_id, origin_pt = _resolve_point(repo, origin)
    to_id, dest_pt = _resolve_point(repo, dest)
    when = parse_depart_time(depart_at)

    stations = repo.metro_stations()
    fares = repo.fares()
    taxi_url = str(fares.payload.get("taxi", {}).get("source_url") or "") or None

    matrix_row = None
    if isinstance(origin, str) and isinstance(dest, str):
        matrix_row = repo.travel_matrix_lookup(from_id, to_id, resolved_mode.value)

    priced = estimate_leg(
        origin_pt,
        dest_pt,
        resolved_mode,
        stations,
        fares,
        depart_at=when,
    )

    if matrix_row is not None:
        source = _cost_source(
            resolved_mode,
            taxi_url,
            priced.cost_provenance,
            from_matrix=True,
        )
        leg = RouteLeg(
            from_id=from_id,
            to_id=to_id,
            mode=resolved_mode,
            duration_minutes=matrix_row.minutes,
            distance_km=matrix_row.km,
            cost_aed=priced.cost_aed,
            source=source,
        )
        return wrap_result(
            leg,
            source,
            from_cache=True,
            fallback_used=False,
            warnings=list(priced.notes),
        )

    source = _cost_source(
        resolved_mode,
        taxi_url,
        priced.cost_provenance,
        from_matrix=False,
    )
    leg = RouteLeg(
        from_id=from_id,
        to_id=to_id,
        mode=resolved_mode,
        duration_minutes=priced.duration_minutes,
        distance_km=priced.distance_km,
        cost_aed=priced.cost_aed,
        source=source,
    )
    # Id-based calls check the matrix first; a miss means the local model is the fallback.
    used_fallback = isinstance(origin, str) and isinstance(dest, str)
    return wrap_result(
        leg,
        source,
        from_cache=False,
        fallback_used=used_fallback,
        warnings=list(priced.notes),
    )
