"""Filesystem locations for seed JSON and the SQLite dataset."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
SEED_DIR = PACKAGE_DIR / "seed"
REPO_ROOT = PACKAGE_DIR.parents[1]
DEFAULT_DB_PATH = REPO_ROOT / "planner.db"
OVERPASS_CACHE_DIR = REPO_ROOT / ".cache" / "overpass"

SEED_FILES = (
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
