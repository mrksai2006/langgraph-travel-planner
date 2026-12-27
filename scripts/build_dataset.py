#!/usr/bin/env python3
"""Build planner.db from curated seed JSON with optional Overpass bootstrap.

Usage:
  python scripts/build_dataset.py
  python scripts/build_dataset.py --fetch-overpass
  python scripts/build_dataset.py --db path/to/planner.db
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from planner.data.build import run_quality_checks, write_sqlite  # noqa: E402
from planner.data.paths import DEFAULT_DB_PATH, OVERPASS_CACHE_DIR, SEED_DIR  # noqa: E402
from planner.data.repository import Repository  # noqa: E402
from planner.data.travel_matrix import build_travel_matrix_from_repo  # noqa: E402

OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

OVERPASS_QUERIES = {
    "metro_stations.json": """
[out:json][timeout:120];
(
  nwr["railway"="station"]["station"="subway"](24.8,54.9,25.4,55.6);
  nwr["railway"="station"]["subway"="yes"](24.8,54.9,25.4,55.6);
);
out center tags;
""",
    "tourism_pois.json": """
[out:json][timeout:120];
(
  nwr["tourism"~"museum|attraction|gallery|viewpoint|theme_park"](24.9,55.0,25.3,55.45);
  nwr["natural"="beach"](24.9,55.0,25.3,55.45);
);
out center tags;
""",
    "restaurants.json": """
[out:json][timeout:120];
(
  nwr["amenity"="restaurant"]["cuisine"~"arab|emirati|lebanese|indian|seafood|middle_eastern"](25.05,55.12,25.28,55.36);
);
out center tags;
""",
    "hotels.json": """
[out:json][timeout:120];
(
  nwr["tourism"="hotel"]["stars"](25.05,55.12,25.28,55.36);
);
out center tags;
""",
}


def _httpx() -> Any:
    import httpx

    return httpx


def fetch_overpass(*, force: bool = False) -> None:
    """Download Overpass extracts into ``.cache/overpass`` (optional bootstrap)."""
    OVERPASS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": "dubai-travel-planner/0.1 (educational; local dataset build)",
        "Accept": "application/json",
    }
    client = _httpx()
    for name, query in OVERPASS_QUERIES.items():
        path = OVERPASS_CACHE_DIR / name
        if path.exists() and path.stat().st_size > 1000 and not force:
            print(f"cache hit {path}")
            continue
        last_error: str | None = None
        for attempt in range(4):
            for url in OVERPASS_URLS:
                try:
                    print(f"fetching {name} via {url} (attempt {attempt + 1})")
                    response = client.post(
                        url,
                        data={"data": query},
                        headers=headers,
                        timeout=180.0,
                    )
                    if response.status_code == 200:
                        path.write_text(response.text, encoding="utf-8")
                        elements = len(response.json().get("elements", []))
                        print(f"  saved {elements} elements -> {path}")
                        break
                    last_error = f"{response.status_code}: {response.text[:160]}"
                except Exception as exc:  # noqa: BLE001 - build script surfaces any failure
                    last_error = str(exc)
                time.sleep(2)
            else:
                time.sleep(4)
                continue
            break
        else:
            raise RuntimeError(f"Overpass fetch failed for {name}: {last_error}")
        time.sleep(1)
    _write_name_indexes()


def _write_name_indexes() -> None:
    for raw_name, index_name in (
        ("metro_stations.json", "metro_index.json"),
        ("tourism_pois.json", "tourism_index.json"),
        ("restaurants.json", "restaurant_index.json"),
        ("hotels.json", "hotel_index.json"),
    ):
        raw_path = OVERPASS_CACHE_DIR / raw_name
        if not raw_path.exists():
            continue
        data = json.loads(raw_path.read_text(encoding="utf-8"))
        index: dict[str, dict[str, Any]] = {}
        for element in data.get("elements", []):
            tags = element.get("tags", {})
            name = tags.get("name:en") or tags.get("name")
            if not name:
                continue
            lat = element.get("lat") or (element.get("center") or {}).get("lat")
            lng = element.get("lon") or (element.get("center") or {}).get("lon")
            if lat is None or lng is None:
                continue
            index[str(name)] = {"lat": float(lat), "lng": float(lng), "tags": tags}
        (OVERPASS_CACHE_DIR / index_name).write_text(
            json.dumps(index, indent=2),
            encoding="utf-8",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch-overpass",
        action="store_true",
        help="Refresh Overpass caches (optional bootstrap; seed JSON is authoritative).",
    )
    parser.add_argument(
        "--force-overpass",
        action="store_true",
        help="Re-download Overpass caches even when present.",
    )
    parser.add_argument(
        "--regenerate-seed",
        action="store_true",
        help="Run scripts/generate_seed_data.py before building.",
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Output SQLite path.")
    parser.add_argument(
        "--skip-travel-matrix",
        action="store_true",
        help="Skip precomputing the travel matrix (faster smoke builds).",
    )
    args = parser.parse_args(argv)

    if args.fetch_overpass or args.force_overpass:
        fetch_overpass(force=args.force_overpass)

    if args.regenerate_seed:
        import importlib.util

        gen_path = ROOT / "scripts" / "generate_seed_data.py"
        spec = importlib.util.spec_from_file_location("generate_seed_data", gen_path)
        if spec is None or spec.loader is None:
            print(f"Could not load {gen_path}")
            return 1
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        code = module.main()
        if not isinstance(code, int):
            print("generate_seed_data.main() did not return an int")
            return 1
        if code != 0:
            return code

    missing = [
        name
        for name in (
            "neighborhoods.json",
            "attractions.json",
            "restaurants.json",
            "hotels.json",
            "fares.json",
            "price_ranges.json",
            "metro_stations.json",
            "calendar.json",
            "climate_normals.json",
        )
        if not (SEED_DIR / name).exists()
    ]
    if missing:
        print("Missing seed files:", ", ".join(missing))
        print("Run: python scripts/generate_seed_data.py")
        return 1

    report, cleaned = run_quality_checks()
    for warning in report.warnings:
        print(
            f"WARNING [{warning.collection}/{warning.record_id}] {warning.code}: {warning.message}"
        )
    if not report.ok:
        for error in report.errors:
            print(f"ERROR [{error.collection}/{error.record_id}] {error.code}: {error.message}")
        print(f"Quality checks failed with {len(report.errors)} error(s).")
        return 1

    # Write places first so the matrix builder can read them through Repository.
    write_sqlite(args.db, cleaned)
    matrix: list[dict[str, Any]] = []
    if not args.skip_travel_matrix:
        print("Precomputing travel matrix (attractions, hotels, restaurant clusters)...")
        with Repository(db_path=args.db, seed_dir=SEED_DIR) as repo:
            matrix = build_travel_matrix_from_repo(repo)
        write_sqlite(args.db, cleaned, travel_matrix=matrix)
        print(f"  travel_matrix entries: {len(matrix)}")

    print(f"Built {args.db} with zero quality-check errors.")
    print(
        "counts:",
        f"neighborhoods={len(cleaned['neighborhoods'])}",
        f"attractions={len(cleaned['attractions'])}",
        f"restaurants={len(cleaned['restaurants'])}",
        f"hotels={len(cleaned['hotels'])}",
        f"metro={len(cleaned['metro_stations'])}",
        f"travel_matrix={len(matrix)}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
