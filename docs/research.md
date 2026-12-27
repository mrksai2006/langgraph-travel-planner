# Data Research — Dubai AI Travel Planner

This document catalogs every way the project can obtain data, what each source provides, how to access it, its limits, and how it maps to the agents and tools described in [architecture.md](./architecture.md).

> **Research date:** 31 Oct 2026. Prices, quotas, and API availability change, so re-verify before relying on any figure. Every value used at runtime carries a `retrieved_at` / `as_of` date and a source URL in its provenance record.

## 1. Summary

| # | Data need | Primary approach | Secondary / enrichment | Fallback | Used by |
| --- | --- | --- | --- | --- | --- |
| 1 | Attractions & cultural experiences | Curated dataset, built from Visit Dubai, official attraction sites, and OpenStreetMap | — | OpenStreetMap / Overpass extract | Destination Research |
| 2 | Restaurants & food | Curated dataset with price tiers and OSM coordinates | OSM cuisine tags | Category defaults | Destination Research, Budget |
| 3 | Neighborhoods | Curated dataset | OSM boundaries; Dubai Pulse | — | Research, Logistics |
| 4 | Routes & travel times | Local transport model, stored as a precomputed travel matrix | Optional one-time OSRM or GraphHopper build on OSM data | Haversine distance × mode speed factor | Logistics |
| 5 | Public transport fares | RTA nol fare table (manually curated) | — | — | Budget |
| 6 | Taxi fares | RTA / Dubai Taxi fare formula using estimated road distance | — | Haversine distance × road factor | Budget |
| 7 | Accommodation | Curated hotel dataset (area × tier × price range) | Dubai Pulse DTCM average daily rate (ADR) benchmark | Tier-based price ranges | Logistics, Budget |
| 8 | Activity & food costs | Published attraction prices + curated AED ranges | — | Category defaults | Budget |
| 9 | Weather | Open-Meteo Forecast API (≤ 16 days ahead) | Open-Meteo Climate / Historical API | Curated monthly climate normals | Destination Research, Review |
| 10 | Crowd levels | Curated crowd level + peak hours per attraction | — | Category heuristics | Research, Review |
| 11 | Public holidays & events | Curated calendar (Ramadan, Eid, national days, major events) | Visit Dubai events pages | — | Research, Logistics |

**Guiding rule:** places, routes, hotels, and prices come from the curated local dataset and free public sources. The only runtime API is the free Open-Meteo weather API. Paid place, routing, and hotel APIs are not used.

## 2. Official and Open Government Sources

### 2.1 Visit Dubai (Dubai Department of Economy and Tourism)

- **What:** the official tourism portal ([visitdubai.com](https://www.visitdubai.com)), with attractions, neighborhoods, cultural experiences, events, and practical travel guides.
- **Access:** website only. No public developer API is known.
- **How we use it:**
  - Hand-curate attraction lists, descriptions, neighborhood characteristics, and cultural etiquette notes, such as mosque visiting rules and dress codes.
  - Seed the events and holidays calendar.
- **Constraints:** respect the site's terms of use. Store facts (names, categories, hours) and short summaries written in our own words, never copied long-form content. Record the source URL for each item.
- **Provenance tag:** `verified`, with the URL and retrieval date.

### 2.2 Dubai Pulse / Data.Dubai

- **What:** Dubai's government data platform. [Dubai Pulse](https://www.dubaipulse.gov.ae) hosts datasets from government entities, and [Data.Dubai](https://www.digitaldubai.ae/apps-services/details/data.dubai) is the unified portal for official statistics, open data, and data exchange.
- **Relevant datasets (tourism category, about 8 datasets):**
  - `dtcm_hotel_establishment_performance-open`: hotel rooms by star category, occupancy, **average daily rate (ADR) in AED**, RevPAR, and length of stay by month and year. Last updated Dec 2025.
  - DTCM visitor demographics and visitors-by-region datasets. Useful for context only, and some are marked obsolete.
  - RTA and Dubai Municipality transport and location datasets, such as stations and stops. Availability needs to be checked dataset by dataset.
- **Access:**
  - Open datasets can be downloaded as **CSV**.
  - The **API** needs an API key and secret, issued by email when a dataset is granted. Get a token through OAuth client credentials, then call the dataset endpoint with a Bearer token:

```bash
curl -X POST "https://api.dubaipulse.gov.ae/oauth/client_credential/accesstoken?grant_type=client_credentials" \
  -d "client_id=$DUBAI_PULSE_CLIENT_ID&client_secret=$DUBAI_PULSE_CLIENT_SECRET"

curl -H "Authorization: Bearer $TOKEN" \
  "https://api.dubaipulse.gov.ae/shared/dtcm/dtcm_hotel_establishment_performance-open-api?limit=10"
```

  - Tokens expire, for example after about 30 minutes, so refresh them as needed. Responses support `filter`, `limit`, `offset`, `order_by`, and column projection.
- **How we use it:**
  - Use the **ADR by month** figures to sanity-check and seasonally adjust curated hotel price ranges. For example, if December ADR is about 1.3× the annual mean, scale the estimates.
  - Optionally use transport datasets for metro and bus station coordinates.
- **Recommendation:** for the MVP, **download the CSV once** in `scripts/build_dataset.py` instead of calling the API at runtime. The data changes monthly or annually, not in real time.
- **Provenance tag:** `verified`, citing the dataset name and update date.

### 2.3 RTA — Roads & Transport Authority

- **What:** the official public transport authority for Metro, Tram, Bus, and Water transport, plus taxi regulation.
- **Access:** website pages. Fares are static tables that change rarely, so curate them manually into `fares.json` with an `effective_date` and `source_url`.
- **nol fares** ([RTA nol fares page](https://www.rta.ae/wps/portal/rta/ae/public-transport/Nol-Fares/)), with Dubai divided into 7 zones:

| Journey | Silver card (AED) | Gold card (AED) | Red ticket (AED) |
| --- | --- | --- | --- |
| Within 1 zone | 3.00 | 6.00 | 4.00 |
| 2 adjacent zones | 5.00 | 10.00 | 6.00 |
| More than 2 zones | 7.50 | 15.00 | 8.50 |

  - Transfers between modes within 30 minutes count as one journey, priced by the total zones crossed, with a 180-minute maximum journey and up to 3 transfers.
  - Children aged 5 and under travel free.
  - The nol Silver card costs AED 25, including AED 19 of credit, so the Budget agent should add this one-time cost per traveler.
  - A **7-day Silver pass** is AED 50 for 1 zone, AED 80 for 2 zones, or AED 110 for all zones. The Budget agent should compare it with pay-per-trip pricing for trips of 4 days or longer.
- **Taxi fares** ([RTA taxi fare page](https://www.rta.ae/wps/portal/rta/ae/home/promotion/taxi-fare), [Dubai Taxi](https://www.dubaitaxi.ae/en/our-services/taxi)):
  - Street hail starting fare: AED 5 from 06:00–22:00, AED 5.50 from 22:00–06:00.
  - E-hail starting fare through Careem, Bolt, or S'hail: AED 9 off-peak, AED 13 at peak, AED 10 overnight.
  - Per-km rate: **AED 2.45**. Minimum fare: AED 12 for street hail, AED 13 for e-hail.
  - Airport pickups start at AED 20, or AED 25 for a van. Waiting time is AED 0.50 per minute. Salik toll gates add extra charges, and trips through Sharjah add AED 20.
  - Formula: `fare = max(min_fare, base + km × 2.45 + waiting + salik + surcharges)`
- **Provenance tag:** `verified` for fare tables. Computed taxi fares are `estimated` because the distance is approximate and tolls depend on the route.

### 2.4 Official attraction websites

- **What:** published ticket prices and opening hours for paid attractions, such as the Dubai Frame, the Museum of the Future, Al Shindagha Museum, and the Etihad Museum.
- **Access:** manual curation from each official site.
- **How we use it:** fill `attractions.price_aed`, `opening_hours_json`, and `price_source`.
- **Provenance tag:** `verified` with the URL and date. Refresh quarterly.

## 3. Open Map Data

### 3.1 OpenStreetMap via the Overpass API

- **What:** community-maintained map data, including POIs (`tourism=*`, `amenity=restaurant`, `leisure=beach_resort`, `natural=beach`, `historic=*`), coordinates, cuisine tags, and sometimes opening hours.
- **Access:** Overpass QL over HTTP. The public instance (`overpass-api.de`) is free with fair-use limits. Commercial hosted instances, such as overpass.ch, offer free tiers for development and educational or non-profit use.

```text
[out:json][timeout:60];
area["name:en"="Dubai"]["admin_level"="4"]->.dubai;
(
  nwr["tourism"~"museum|attraction|viewpoint|gallery"](area.dubai);
  nwr["amenity"="restaurant"]["cuisine"~"arab|emirati|lebanese|indian"](area.dubai);
  nwr["natural"="beach"](area.dubai);
);
out center tags;
```

- **License:** ODbL. Data can be stored and redistributed with attribution ("© OpenStreetMap contributors"), and derived databases must stay under ODbL.
- **How we use it:**
  - Build the permanent curated dataset. The ODbL license allows storing the extract.
  - Bulk-extract POIs once with `scripts/build_dataset.py`, then hand-review and enrich them with tags, prices, crowd levels, and opening hours from official sites.
- **Limitations:** opening hours and price data are inconsistent, and there are no ratings. Coverage of tourist POIs in Dubai is generally good but needs review. Prices and hours in the curated dataset come from official sites, not from OSM alone.
- **Provenance tag:** `verified` for coordinates and names after review; `estimated` for any inferred fields.

### 3.2 OpenStreetMap routing (optional, build time only)

- **OSRM** or **GraphHopper**, self-hosted, can fill `travel_matrix` once from OSM road data for driving, walking, and cycling distances. The app then reads that matrix locally.
- **OpenTripPlanner** with an RTA GTFS feed can produce transit legs, if a GTFS feed is available on Dubai Pulse.
- Public demo servers are for light use. The default path is the local transport model in §5, which needs no routing service.
- **Provenance tag:** `estimated`, with the tool name and the date the matrix was built.

## 4. Accommodation Data

### 4.1 Curated hotel dataset

- **Build approach:**
  1. List 8–12 neighborhoods suited to the use cases: Al Fahidi / Bur Dubai, Deira, Al Karama, Downtown, Dubai Marina, JBR, Jumeirah, Al Barsha, Business Bay, and Al Seef.
  2. For each neighborhood, pick 2–4 hotels across tiers (budget, mid-range, upscale), with coordinates from OSM (`tourism=hotel`) and the nearest metro station.
  3. Assign each a `nightly_min_aed` and `nightly_max_aed` from manual checks of public listing sites. Record `as_of` and mark the values as `estimated`.
  4. Calibrate the ranges seasonally using the Dubai Pulse ADR by month (§2.2).
- **Seasonality:** Dubai's peak season runs from November to March, with low season in June through August. The Budget agent applies a month multiplier when a start date is given.
- Hotel nightly ranges are hand-checked from public listing pages and stored as estimates. The build script does not call a hotel API and does not scrape booking sites.

## 5. Local Transport Model

The Logistics agent estimates every leg locally. Runtime routing does not call an external API.

| Mode | Time estimate | Cost estimate |
| --- | --- | --- |
| Walk | `haversine_km × 1.3 / 4.5 km/h` | Free |
| Metro | Walk to nearest station + `stations × 2.5 min` + transfer penalty (5 min) + walk from station | Zone fare from `fares.json` |
| Bus | `road_km / 18 km/h` + 8 min average wait | Zone fare |
| Taxi | `haversine_km × 1.35 / speed(time_of_day)`, with 30 km/h at peak and 45 km/h off-peak | RTA taxi formula (§2.3) |

- Metro station coordinates and line sequences come from OSM (`railway=station`, `route=subway`) or Dubai Pulse, and are stored in `metro_stations.json`.
- Zones are assigned to stations from the RTA zone map, curated manually.
- All values from this model are tagged `estimated`.

## 6. Weather

### 6.1 Open-Meteo

- **Forecast endpoint:** `GET https://api.open-meteo.com/v1/forecast`. No API key is needed. Forecasts are 7 days by default and up to 16 days with `forecast_days=16`.

```text
https://api.open-meteo.com/v1/forecast?latitude=25.2048&longitude=55.2708
  &daily=temperature_2m_max,temperature_2m_min,precipitation_sum,uv_index_max
  &timezone=Asia/Dubai&start_date=2026-11-15&end_date=2026-11-18
```

- **Historical and climate APIs** can supply typical conditions for dates beyond 16 days. Alternatively, precompute monthly normals once.
- **Terms:** the free tier is for **non-commercial use only**. Limits are 10,000 calls per day, 5,000 per hour, 600 per minute, and 300,000 per month. **CC BY 4.0 attribution is required**, so show "Weather data by Open-Meteo.com" in the UI.
- **How we use it:**
  - Within 16 days, use the real forecast. Further out, use curated monthly normals, for example May–September daytime highs of 38–45 °C.
  - The Research agent prefers indoor activities in the afternoon when highs exceed 35 °C. The Review agent enforces rule `SCH-005`.
- **Provenance tag:** `api` for forecasts, `estimated` for climate normals.

## 7. Cost Data for Food and Activities

| Category | Source | Example structure |
| --- | --- | --- |
| Paid attractions | Official attraction websites (§2.4) | `price_aed: 50`, `price_source: verified` |
| Free attractions | Curated, marked `price_aed: 0` (for example Al Fahidi district, public beaches, Dubai Creek walk) | `verified` |
| Abra (water taxi) crossing | RTA | AED 1 per crossing for the traditional abra; verify before use |
| Food by tier | Curated ranges per person per meal: street/cafeteria AED 15–35, casual AED 40–90, mid-range AED 90–200, fine dining AED 250+ | `estimated`, with `as_of` date |
| Incidentals | Configurable buffer (default 10%) | `estimated` |

Collection process: a one-time manual pass over 40–80 attractions and 60–120 restaurants, stored in JSON, then loaded into SQLite by `scripts/build_dataset.py`. Each record carries a source URL and date.

## 8. Crowd and Popularity Data

- No free official real-time crowd API exists for Dubai.
- **Curated approach:** assign `crowd_level` (low, medium, high) and `peak_hours` per attraction, based on its category and general guidance such as the Visit Dubai tips and the official sites' advice on quieter times.
- **Heuristics:**
  - Malls and fountain shows are crowded in the evenings and at weekends.
  - Beaches are crowded on Friday and Saturday afternoons.
  - Old Dubai heritage sites are quieter in the early morning.
- **Provenance tag:** `estimated`.

## 9. Calendar, Holidays, and Events

- A curated `calendar.json` lists:
  - Ramadan dates, which change daytime dining norms and opening hours.
  - Eid holidays and UAE National Day (2 December).
  - Major events such as the Dubai Shopping Festival and the Dubai Fitness Challenge.
  - Friday prayer timing, which affects mosque visits.
- **Sources:** Visit Dubai event listings and official UAE government holiday announcements. Islamic holiday dates are confirmed close to the date, so mark them `estimated` until announced.

## 10. LLM Knowledge as a Data Source

- The LLM may **propose** places or explain context, but its output is never used as a fact without grounding.
- **Grounding rule:** any place recommended by the LLM must resolve to a record in the curated dataset. Otherwise it is discarded, or shown as "unverified suggestion" without price or time.
- The LLM must never generate prices or durations. Those always come from tools.

## 11. Data Pipeline

```mermaid
flowchart LR
    subgraph Offline["Offline build (scripts/build_dataset.py)"]
        OSM[Overpass extract] --> Merge[Merge & dedupe]
        Manual[Manual curation:<br/>Visit Dubai, official sites,<br/>RTA fares, hotel ranges] --> Merge
        Pulse[Dubai Pulse CSV:<br/>ADR by month] --> Calib[Seasonal calibration]
        Merge --> Calib
        Calib --> Matrix[Precompute travel matrix<br/>local model or optional OSRM]
        Matrix --> Seed[(seed/*.json + planner.db)]
    end

    subgraph Runtime["Runtime (tools)"]
        Seed --> Tools[Tool layer]
        Weather[Open-Meteo forecast] --> Cache[(Weather cache)] --> Tools
    end
```

### Data quality checks (run in the build script)

- Coordinates must fall inside the Dubai bounding box, roughly latitude 24.6–25.4 and longitude 54.9–55.7.
- No duplicate places: deduplicate by normalized name plus distance under 50 m.
- Every record has a category, neighborhood, and provenance.
- Prices are in AED, non-negative, and record minimum ≤ maximum.
- Opening hours parse correctly, and the visit duration is between 15 and 360 minutes.
- Flag records whose `as_of` date is more than 6 months old.

## 12. Licensing and Compliance

| Source | License / terms highlight | Implication |
| --- | --- | --- |
| OpenStreetMap | ODbL | Can be stored; attribute "© OpenStreetMap contributors"; share-alike for derived databases |
| Open-Meteo (free) | Non-commercial; CC BY 4.0 | Use the free API and attribute "Weather data by Open-Meteo.com" in the UI |
| Dubai Pulse open datasets | Dataset-specific (often "not specified") | Check each dataset's terms; cite the source |
| Visit Dubai / official sites | Website terms of use | Store facts and summaries in our own words with the source URL; no bulk scraping |
| RTA fares | Public information | Cite the page and effective date |

## 13. Open Questions and Next Steps

1. **RTA GTFS availability:** search Dubai Pulse for an RTA GTFS dataset. If one exists, a one-time OpenTripPlanner build can replace parts of the local metro model.
2. **Hotel price refresh cadence:** refresh the curated ranges quarterly and before demos.
3. **Seed dataset size target for the MVP:** about 10 neighborhoods, 50 attractions, 80 restaurants, 30 hotels, all metro stations, and a fare table.

## 14. References

- Dubai Pulse data catalog: <https://www.dubaipulse.gov.ae/data/category>
- Dubai Pulse — DTCM hotel establishment performance: <https://www.dubaipulse.gov.ae/data/dtcm-general/dtcm_hotel_establishment_performance-open>
- Data.Dubai platform: <https://www.digitaldubai.ae/apps-services/details/data.dubai>
- RTA nol fares: <https://www.rta.ae/wps/portal/rta/ae/public-transport/Nol-Fares/>
- RTA taxi fares: <https://www.rta.ae/wps/portal/rta/ae/home/promotion/taxi-fare>
- Dubai Taxi Company fares: <https://www.dubaitaxi.ae/en/our-services/taxi>
- Open-Meteo docs: <https://open-meteo.com/en/docs>
- Open-Meteo terms: <https://open-meteo.com/en/terms>
- Overpass (hosted) terms: <https://overpass.ch/legal/terms>
- Visit Dubai: <https://www.visitdubai.com>
