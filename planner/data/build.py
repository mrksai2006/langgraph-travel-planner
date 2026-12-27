"""Load seed JSON, run quality checks, and write planner.db."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from planner.data.paths import SEED_DIR
from planner.data.quality import (
    QualityReport,
    check_attractions,
    check_calendar,
    check_climate_normals,
    check_fares,
    check_hotels,
    check_metro_stations,
    check_neighborhoods,
    check_price_ranges,
    check_restaurants,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS neighborhoods (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attractions (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS restaurants (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hotels (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metro_stations (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price_ranges (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    name TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS travel_matrix (
    from_id TEXT NOT NULL,
    to_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    km REAL NOT NULL,
    source TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (from_id, to_id, mode)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def load_seed_list(seed_dir: Path, name: str) -> list[dict[str, Any]]:
    payload = json.loads((seed_dir / name).read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and "items" in payload:
        return list(payload["items"])
    raise TypeError(f"{name} must be a JSON array")


def load_seed_object(seed_dir: Path, name: str) -> dict[str, Any]:
    payload = json.loads((seed_dir / name).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"{name} must be a JSON object")
    return payload


def run_quality_checks(seed_dir: Path | None = None) -> tuple[QualityReport, dict[str, Any]]:
    root = seed_dir or SEED_DIR
    report = QualityReport()
    cleaned: dict[str, Any] = {
        "neighborhoods": check_neighborhoods(load_seed_list(root, "neighborhoods.json"), report),
        "attractions": check_attractions(load_seed_list(root, "attractions.json"), report),
        "restaurants": check_restaurants(load_seed_list(root, "restaurants.json"), report),
        "hotels": check_hotels(load_seed_list(root, "hotels.json"), report),
        "metro_stations": check_metro_stations(load_seed_list(root, "metro_stations.json"), report),
        "price_ranges": check_price_ranges(load_seed_list(root, "price_ranges.json"), report),
        "fares": check_fares(load_seed_object(root, "fares.json"), report),
        "calendar": check_calendar(load_seed_object(root, "calendar.json"), report),
        "climate_normals": check_climate_normals(
            load_seed_object(root, "climate_normals.json"), report
        ),
    }
    return report, cleaned


def write_sqlite(
    db_path: Path,
    cleaned: dict[str, Any],
    *,
    built_from: Path | None = None,
    travel_matrix: list[dict[str, Any]] | None = None,
) -> None:
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA_SQL)
        for table in (
            "neighborhoods",
            "attractions",
            "restaurants",
            "hotels",
            "metro_stations",
            "price_ranges",
        ):
            rows = cleaned[table]
            conn.executemany(
                f"INSERT INTO {table} (id, payload) VALUES (?, ?)",
                [(str(row["id"]), json.dumps(row)) for row in rows],
            )
        for name in ("fares", "calendar", "climate_normals"):
            conn.execute(
                "INSERT INTO documents (name, payload) VALUES (?, ?)",
                (name, json.dumps(cleaned[name])),
            )
        matrix_rows = travel_matrix or []
        if matrix_rows:
            conn.executemany(
                """
                INSERT INTO travel_matrix
                    (from_id, to_id, mode, minutes, km, source, computed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(row["from_id"]),
                        str(row["to_id"]),
                        str(row["mode"]),
                        int(row["minutes"]),
                        float(row["km"]),
                        str(row.get("source", "local_transport_model")),
                        str(row.get("computed_at", "")),
                    )
                    for row in matrix_rows
                ],
            )
        counts = {
            "neighborhoods": len(cleaned["neighborhoods"]),
            "attractions": len(cleaned["attractions"]),
            "restaurants": len(cleaned["restaurants"]),
            "hotels": len(cleaned["hotels"]),
            "metro_stations": len(cleaned["metro_stations"]),
            "price_ranges": len(cleaned["price_ranges"]),
            "travel_matrix": len(matrix_rows),
        }
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            ("counts", json.dumps(counts)),
        )
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            ("built_from", str(built_from or SEED_DIR)),
        )
        conn.commit()
    finally:
        conn.close()
