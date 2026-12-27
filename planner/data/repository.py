"""Read-only access to the curated Dubai dataset (SQLite with JSON seed fallback)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from planner.data.paths import DEFAULT_DB_PATH, SEED_DIR
from planner.schemas.common import (
    CrowdLevel,
    GeoPoint,
    HotelTier,
    OpeningHours,
    PriceInfo,
    PriceRange,
    Provenance,
    ProvenanceKind,
    TimeInterval,
)
from planner.schemas.places import Attraction, Hotel, Neighborhood, Restaurant


def _parse_time(value: str) -> time:
    parts = value.split(":")
    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) > 2 else 0
    return time(hour, minute, second)


def _opening_hours_from_seed(raw: dict[str, Any] | str | None) -> OpeningHours:
    if raw is None:
        return OpeningHours()
    data = json.loads(raw) if isinstance(raw, str) else raw
    if data.get("always_open"):
        return OpeningHours(always_open=True)

    def intervals(day: str) -> list[TimeInterval]:
        out: list[TimeInterval] = []
        for item in data.get(day, []) or []:
            out.append(TimeInterval(start=_parse_time(item["start"]), end=_parse_time(item["end"])))
        return out

    return OpeningHours(
        always_open=False,
        monday=intervals("monday"),
        tuesday=intervals("tuesday"),
        wednesday=intervals("wednesday"),
        thursday=intervals("thursday"),
        friday=intervals("friday"),
        saturday=intervals("saturday"),
        sunday=intervals("sunday"),
    )


def _peak_hours_from_seed(raw: list[dict[str, Any]] | str | None) -> list[TimeInterval]:
    if raw is None:
        return []
    data = json.loads(raw) if isinstance(raw, str) else raw
    return [
        TimeInterval(start=_parse_time(item["start"]), end=_parse_time(item["end"]))
        for item in data or []
    ]


def _as_of_to_datetime(value: str | date | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 10:
        parsed = date.fromisoformat(text)
        return datetime(parsed.year, parsed.month, parsed.day, tzinfo=UTC)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _provenance(record: dict[str, Any]) -> Provenance:
    return Provenance(
        kind=ProvenanceKind(str(record["provenance_kind"])),
        source_name=str(record["source_name"]),
        retrieved_at=_as_of_to_datetime(record.get("as_of")),
        reference_url=str(record["source_url"]) if record.get("source_url") else None,
    )


def _tags(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        parsed = json.loads(value)
        return [str(v) for v in parsed]
    raise TypeError(f"unsupported tags payload: {type(value)!r}")


@dataclass(frozen=True)
class AttractionFilter:
    """Optional filters for ``Repository.attractions``."""

    category: str | None = None
    tags: tuple[str, ...] = ()
    neighborhood_id: str | None = None
    outdoor: bool | None = None
    crowd_level: CrowdLevel | None = None
    max_price_aed: Decimal | None = None


@dataclass(frozen=True)
class MetroStation:
    id: str
    name: str
    location: GeoPoint
    line: str
    line_order: int
    zone: int
    source: Provenance


@dataclass(frozen=True)
class FareTable:
    """Curated RTA nol and taxi constants."""

    payload: dict[str, Any]
    source: Provenance

    def nol_fare(self, zones_crossed: int, card_type: str = "silver") -> Decimal:
        """Look up a Silver/Gold/Red fare by zones crossed (1, 2, or 3+)."""
        if zones_crossed <= 1:
            journey = "1_zone"
        elif zones_crossed == 2:
            journey = "2_zones"
        else:
            journey = "3_plus_zones"
        for row in self.payload.get("nol_zone_fares", []):
            if row.get("journey") == journey and row.get("card_type") == card_type:
                return Decimal(str(row["fare_aed"]))
        raise KeyError(f"no nol fare for journey={journey} card={card_type}")


@dataclass(frozen=True)
class PriceRangeRow:
    id: str
    category: str
    tier: str | None
    min_aed: Decimal
    max_aed: Decimal
    source: Provenance


@dataclass(frozen=True)
class CalendarEvent:
    id: str
    name: str
    kind: str
    start_date: date
    end_date: date
    notes: str | None = None


@dataclass(frozen=True)
class ClimateMonth:
    month: int
    high_c: float
    low_c: float
    precip_mm: float


@dataclass(frozen=True)
class TravelMatrixRow:
    from_id: str
    to_id: str
    mode: str
    minutes: int
    km: float
    source: str
    computed_at: str


class Repository:
    """Load curated places from SQLite when present, otherwise from seed JSON."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        seed_dir: Path | str | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.seed_dir = Path(seed_dir) if seed_dir is not None else SEED_DIR
        self._conn: sqlite3.Connection | None = None
        self._json_cache: dict[str, Any] = {}
        # Graph branches run in worker threads and share one read-only connection.
        self._lock = threading.Lock()
        if self.db_path.is_file():
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        if self._conn is None:
            raise RuntimeError("repository has no SQLite connection")
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    @property
    def using_sqlite(self) -> bool:
        return self._conn is not None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> Repository:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _load_json(self, name: str) -> Any:
        if name not in self._json_cache:
            path = self.seed_dir / name
            self._json_cache[name] = json.loads(path.read_text(encoding="utf-8"))
        return self._json_cache[name]

    def _rows(self, table: str) -> list[dict[str, Any]]:
        if self._conn is not None:
            return [
                json.loads(row["payload"]) for row in self._query(f"SELECT payload FROM {table}")
            ]
        data = self._load_json(f"{table}.json")
        if isinstance(data, dict) and "items" in data:
            return list(data["items"])
        if isinstance(data, list):
            return list(data)
        raise TypeError(f"unexpected seed shape for {table}")

    def _document(self, name: str) -> dict[str, Any]:
        if self._conn is not None:
            rows = self._query("SELECT payload FROM documents WHERE name = ?", (name,))
            if not rows:
                raise KeyError(name)
            payload = json.loads(rows[0]["payload"])
            if not isinstance(payload, dict):
                raise TypeError(f"document {name} must be a JSON object")
            return payload
        data = self._load_json(f"{name}.json")
        if not isinstance(data, dict):
            raise TypeError(f"expected object document for {name}")
        return data

    def neighborhood(self, neighborhood_id: str) -> Neighborhood:
        for record in self._rows("neighborhoods"):
            if record["id"] == neighborhood_id:
                return self._to_neighborhood(record)
        raise KeyError(f"unknown neighborhood_id={neighborhood_id!r}")

    def neighborhoods(self) -> list[Neighborhood]:
        return [self._to_neighborhood(r) for r in self._rows("neighborhoods")]

    def attractions(self, filt: AttractionFilter | None = None) -> list[Attraction]:
        filt = filt or AttractionFilter()
        out: list[Attraction] = []
        for record in self._rows("attractions"):
            item = self._to_attraction(record)
            if filt.category and item.category != filt.category:
                continue
            if filt.neighborhood_id and item.neighborhood_id != filt.neighborhood_id:
                continue
            if filt.outdoor is not None and item.outdoor != filt.outdoor:
                continue
            if filt.crowd_level is not None and item.crowd_level != filt.crowd_level:
                continue
            if filt.tags and not set(filt.tags).intersection(item.tags):
                continue
            if filt.max_price_aed is not None and item.entry_price.amount_aed > filt.max_price_aed:
                continue
            out.append(item)
        return out

    def restaurants(
        self,
        *,
        neighborhood_id: str | None = None,
        cuisine: str | None = None,
        tier: HotelTier | None = None,
        tags: Iterable[str] = (),
    ) -> list[Restaurant]:
        wanted = set(tags)
        out: list[Restaurant] = []
        for record in self._rows("restaurants"):
            item = self._to_restaurant(record)
            if neighborhood_id and item.neighborhood_id != neighborhood_id:
                continue
            if cuisine and item.cuisine.lower() != cuisine.lower():
                continue
            if tier is not None and item.tier != tier:
                continue
            if wanted and not wanted.intersection(item.tags):
                continue
            out.append(item)
        return out

    def hotels(
        self,
        area: str | None = None,
        tier: HotelTier | None = None,
    ) -> list[Hotel]:
        """``area`` matches ``neighborhood_id`` or case-insensitive neighborhood name."""
        out: list[Hotel] = []
        for record in self._rows("hotels"):
            item = self._to_hotel(record)
            if tier is not None and item.tier != tier:
                continue
            if area is not None:
                area_l = area.strip().lower()
                if item.neighborhood_id != area and item.neighborhood.lower() != area_l:
                    continue
            out.append(item)
        return out

    def metro_stations(self, line: str | None = None) -> list[MetroStation]:
        out: list[MetroStation] = []
        for record in self._rows("metro_stations"):
            item = self._to_metro(record)
            if line and item.line != line:
                continue
            out.append(item)
        return sorted(out, key=lambda s: (s.line, s.line_order, s.name))

    def fares(self) -> FareTable:
        payload = self._document("fares")
        return FareTable(payload=payload, source=_provenance(payload))

    def price_ranges(self, category: str | None = None) -> list[PriceRangeRow]:
        rows = self._rows("price_ranges")
        out: list[PriceRangeRow] = []
        for record in rows:
            if category and record.get("category") != category:
                continue
            out.append(
                PriceRangeRow(
                    id=str(record["id"]),
                    category=str(record["category"]),
                    tier=str(record["tier"]) if record.get("tier") is not None else None,
                    min_aed=Decimal(str(record["min_aed"])),
                    max_aed=Decimal(str(record["max_aed"])),
                    source=_provenance(record),
                )
            )
        return out

    def calendar_events(self) -> list[CalendarEvent]:
        payload = self._document("calendar")
        events: list[CalendarEvent] = []
        for row in payload.get("events", []):
            events.append(
                CalendarEvent(
                    id=str(row["id"]),
                    name=str(row["name"]),
                    kind=str(row["kind"]),
                    start_date=date.fromisoformat(str(row["start_date"])),
                    end_date=date.fromisoformat(str(row["end_date"])),
                    notes=str(row["notes"]) if row.get("notes") else None,
                )
            )
        return events

    def friday_prayer_window(self) -> TimeInterval:
        payload = self._document("calendar")
        window = payload["friday_prayer"]
        return TimeInterval(
            start=_parse_time(str(window["start"])),
            end=_parse_time(str(window["end"])),
        )

    def climate_normals(self) -> list[ClimateMonth]:
        payload = self._document("climate_normals")
        return [
            ClimateMonth(
                month=int(row["month"]),
                high_c=float(row["high_c"]),
                low_c=float(row["low_c"]),
                precip_mm=float(row["precip_mm"]),
            )
            for row in payload["months"]
        ]

    def climate_for_month(self, month: int) -> ClimateMonth:
        if not 1 <= month <= 12:
            raise ValueError("month must be 1 through 12")
        for row in self.climate_normals():
            if row.month == month:
                return row
        raise KeyError(f"no climate normal for month={month}")

    def climate_source(self) -> Provenance:
        """Provenance for the climate-normals document."""
        return _provenance(self._document("climate_normals"))

    def attraction(self, attraction_id: str) -> Attraction:
        for item in self.attractions():
            if item.id == attraction_id:
                return item
        raise KeyError(f"unknown attraction_id={attraction_id!r}")

    def restaurant(self, restaurant_id: str) -> Restaurant:
        for item in self.restaurants():
            if item.id == restaurant_id:
                return item
        raise KeyError(f"unknown restaurant_id={restaurant_id!r}")

    def hotel(self, hotel_id: str) -> Hotel:
        for item in self.hotels():
            if item.id == hotel_id:
                return item
        raise KeyError(f"unknown hotel_id={hotel_id!r}")

    def place_location(self, place_id: str) -> GeoPoint:
        """Resolve an attraction, hotel, restaurant, neighborhood, or metro id to coordinates."""
        for loader in (
            self.attractions,
            self.hotels,
            self.restaurants,
            self.neighborhoods,
        ):
            for item in loader():
                if item.id == place_id:
                    return item.location
        for station in self.metro_stations():
            if station.id == place_id:
                return station.location
        raise KeyError(f"unknown place_id={place_id!r}")

    def travel_matrix_lookup(
        self,
        from_id: str,
        to_id: str,
        mode: str,
    ) -> TravelMatrixRow | None:
        """Look up a precomputed matrix row, or ``None`` when the matrix is missing."""
        mode_key = str(mode).strip().lower()
        if self._conn is not None:
            if not self._query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='travel_matrix'"
            ):
                return None
            rows = self._query(
                """
                SELECT from_id, to_id, mode, minutes, km, source, computed_at
                FROM travel_matrix
                WHERE from_id = ? AND to_id = ? AND mode = ?
                """,
                (from_id, to_id, mode_key),
            )
            if not rows:
                return None
            row = rows[0]
            return TravelMatrixRow(
                from_id=str(row["from_id"]),
                to_id=str(row["to_id"]),
                mode=str(row["mode"]),
                minutes=int(row["minutes"]),
                km=float(row["km"]),
                source=str(row["source"]),
                computed_at=str(row["computed_at"]),
            )

        path = self.seed_dir / "travel_matrix.json"
        if not path.is_file():
            return None
        payload = self._load_json("travel_matrix.json")
        entries = payload.get("entries", payload) if isinstance(payload, dict) else payload
        for entry in entries:
            if (
                entry.get("from_id") == from_id
                and entry.get("to_id") == to_id
                and str(entry.get("mode", "")).lower() == mode_key
            ):
                return TravelMatrixRow(
                    from_id=str(entry["from_id"]),
                    to_id=str(entry["to_id"]),
                    mode=str(entry["mode"]),
                    minutes=int(entry["minutes"]),
                    km=float(entry["km"]),
                    source=str(entry.get("source", "local_transport_model")),
                    computed_at=str(entry.get("computed_at", "")),
                )
        return None

    def _neighborhood_name(self, neighborhood_id: str) -> str:
        for record in self._rows("neighborhoods"):
            if record["id"] == neighborhood_id:
                return str(record["name"])
        return neighborhood_id

    def _to_neighborhood(self, record: dict[str, Any]) -> Neighborhood:
        return Neighborhood(
            id=str(record["id"]),
            name=str(record["name"]),
            location=GeoPoint(lat=float(record["lat"]), lng=float(record["lng"])),
            vibe_tags=_tags(record.get("vibe_tags")),
            avg_hotel_tier=HotelTier(str(record["avg_hotel_tier"])),
            nearest_metro=str(record["nearest_metro"]),
            source=_provenance(record),
        )

    def _to_attraction(self, record: dict[str, Any]) -> Attraction:
        neighborhood_id = str(record["neighborhood_id"])
        price_kind = ProvenanceKind(str(record.get("price_source", record["provenance_kind"])))
        price_prov = Provenance(
            kind=price_kind,
            source_name=str(record.get("price_source_name", record["source_name"])),
            retrieved_at=_as_of_to_datetime(record.get("as_of")),
            reference_url=str(record["source_url"]) if record.get("source_url") else None,
        )
        return Attraction(
            id=str(record["id"]),
            name=str(record["name"]),
            category=str(record["category"]),
            location=GeoPoint(lat=float(record["lat"]), lng=float(record["lng"])),
            neighborhood_id=neighborhood_id,
            neighborhood=str(
                record.get("neighborhood") or self._neighborhood_name(neighborhood_id)
            ),
            avg_visit_minutes=int(record["visit_minutes"]),
            entry_price=PriceInfo(
                amount_aed=Decimal(str(record["price_aed"])),
                provenance=price_prov,
            ),
            crowd_level=CrowdLevel(str(record["crowd_level"])),
            tags=_tags(record.get("tags")),
            hours=_opening_hours_from_seed(record.get("opening_hours")),
            outdoor=bool(record.get("outdoor", False)),
            peak_hours=_peak_hours_from_seed(record.get("peak_hours")),
            rating=float(record["rating"]) if record.get("rating") is not None else None,
            source=_provenance(record),
        )

    def _to_restaurant(self, record: dict[str, Any]) -> Restaurant:
        neighborhood_id = str(record["neighborhood_id"])
        return Restaurant(
            id=str(record["id"]),
            name=str(record["name"]),
            cuisine=str(record["cuisine"]),
            tier=HotelTier(str(record["tier"])),
            price_per_person=PriceRange(
                min_aed=Decimal(str(record["price_per_person_min_aed"])),
                max_aed=Decimal(str(record["price_per_person_max_aed"])),
                provenance=_provenance(record),
            ),
            location=GeoPoint(lat=float(record["lat"]), lng=float(record["lng"])),
            neighborhood_id=neighborhood_id,
            neighborhood=str(
                record.get("neighborhood") or self._neighborhood_name(neighborhood_id)
            ),
            tags=_tags(record.get("tags")),
            source=_provenance(record),
        )

    def _to_hotel(self, record: dict[str, Any]) -> Hotel:
        neighborhood_id = str(record["neighborhood_id"])
        return Hotel(
            id=str(record["id"]),
            name=str(record["name"]),
            neighborhood_id=neighborhood_id,
            neighborhood=str(
                record.get("neighborhood") or self._neighborhood_name(neighborhood_id)
            ),
            tier=HotelTier(str(record["tier"])),
            nightly_aed=PriceRange(
                min_aed=Decimal(str(record["nightly_min_aed"])),
                max_aed=Decimal(str(record["nightly_max_aed"])),
                provenance=_provenance(record),
            ),
            location=GeoPoint(lat=float(record["lat"]), lng=float(record["lng"])),
            nearest_metro=str(record["nearest_metro"]) if record.get("nearest_metro") else None,
            source=_provenance(record),
        )

    def _to_metro(self, record: dict[str, Any]) -> MetroStation:
        return MetroStation(
            id=str(record["id"]),
            name=str(record["name"]),
            location=GeoPoint(lat=float(record["lat"]), lng=float(record["lng"])),
            line=str(record["line"]),
            line_order=int(record["line_order"]),
            zone=int(record["zone"]),
            source=_provenance(record),
        )
