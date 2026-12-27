# Implementation Plan — Dubai AI Travel Planner

This plan breaks the system described in [architecture.md](./architecture.md) into phases that each end in a working, tested increment. It satisfies the goals and success criteria in [problemStatement.md](./problemStatement.md) and uses the data sources catalogued in [research.md](./research.md).

## 1. Approach

- **Build bottom-up, prove early.** Schemas, data, and deterministic logic come first because every agent depends on them and they can be tested without an LLM. The graph wires already-tested services together.
- **Offline first.** Every phase up to Phase 7 runs entirely on the curated local dataset. The only network dependency, Open-Meteo weather, arrives in Phase 8 behind an existing tool interface.
- **A thin vertical slice early.** Phase 6 ends with an end-to-end run from raw text to `FinalItinerary` on the command line, before any UI work starts.
- **Every phase has exit criteria.** A phase is done when its tests pass and its deliverable can be demonstrated, not when its code is written.

## 2. Phase Overview

```mermaid
flowchart LR
    P0[P0 Project setup] --> P1[P1 Schemas & config]
    P1 --> P2[P2 Curated dataset]
    P1 --> P5[P5 LLM layer]
    P2 --> P3[P3 Tools & transport model]
    P3 --> P4[P4 Deterministic services & rules]
    P4 --> P6[P6 LangGraph graph & events]
    P5 --> P6
    P6 --> P7[P7 Streamlit UI]
    P3 --> P8[P8 Weather & Dubai Pulse]
    P8 --> P9[P9 Polish, metrics & demo]
    P7 --> P9
```

| Phase | Name | Main output | Estimate |
| --- | --- | --- | --- |
| P0 | Project setup | Repo skeleton, tooling, CI | 0.5 day |
| P1 | Schemas and configuration | All Pydantic contracts, settings | 1 day |
| P2 | Curated dataset | Seed JSON, SQLite build, data-quality checks | 2–3 days |
| P3 | Tool layer and local transport model | Five typed tools with provenance, travel matrix | 2 days |
| P4 | Deterministic services and rule engine | Research scoring, logistics, budget, review rules | 3 days |
| P5 | LLM layer | LLM factory, request parser, critique, narrative, fake LLM | 1.5 days |
| P6 | LangGraph orchestration and events | Graph with fan-out, join, review loop, streaming | 2 days |
| P7 | Streamlit UI | Input, live trace, itinerary, budget, review panels | 2 days |
| P8 | Weather and Dubai Pulse | Open-Meteo adapter, cache, climate normals, ADR calibration | 1 day |
| P9 | Polish, metrics, and demo | Map, revision diff, run metrics, golden scenarios | 2 days |

Estimates assume one developer. P2 and P5 can run in parallel with other work, as the diagram shows.

---

## Phase 0 — Project Setup

**Goal:** a reproducible Python project that matches the repository layout in architecture §3.

**Tasks**

1. Create `pyproject.toml` (Python 3.11+) with dependencies: `langgraph`, `langchain-core`, a LangChain provider package for the chosen LLM, `pydantic>=2`, `pydantic-settings`, `httpx`, `streamlit`, `pydeck` or `folium`, `numpy`, `scikit-learn` (k-means). Dev dependencies: `pytest`, `pytest-cov`, `ruff`, `mypy`, `respx` for HTTP mocking.
2. Create the package skeleton: `app/`, `planner/{schemas,services,tools,data,graph,observability}/`, `scripts/`, `tests/{unit,integration,scenarios}/`, `runs/` (git-ignored).
3. Add `.env.example` from architecture §12 and a `.gitignore` covering `.env`, `runs/`, `planner.db`, and caches.
4. Configure `ruff`, `mypy`, and `pytest`, and add a CI workflow that runs lint, type checks, and tests without network access or LLM keys.
5. Add a short `README.md` with setup and run commands.

**Exit criteria**

- `pytest` passes on an empty test suite, and `ruff` and `mypy` pass in CI.
- `streamlit run app/streamlit_app.py` opens a placeholder page.

---

## Phase 1 — Schemas and Configuration

**Goal:** lock the contracts shared by tools, services, graph nodes, and the UI (architecture §4).

**Tasks**

1. `planner/schemas/common.py`: `Provenance`, `GeoPoint`, `PriceInfo`, `PriceRange`, `OpeningHours`, and the enums `HotelTier`, `CrowdTolerance`, `CrowdLevel`, `TransportMode`, `Severity`, `IssueCategory`.
2. `request.py`: `TripRequest` and `TravelerPreferences`, with validators for 1–7 days, a positive AED budget, and at least one traveler.
3. `places.py`: `Attraction`, `Restaurant`, `Neighborhood`, `Hotel`, and a `CandidateSet` container that holds ranked picks plus spares.
4. `logistics.py`: `RouteLeg`, `ScheduledActivity` (start and end time, activity reference, meal slot flag), `DayPlan`, `TravelMatrix`.
5. `budget.py`: `CostItem`, `BudgetBreakdown`, and `BudgetAlternative` (description, AED saving, change to apply).
6. `review.py`: `ReviewIssue(rule_id, severity, category, target, message, suggested_fix)` and `ReviewReport`.
7. `itinerary.py`: `FinalItinerary` and `RunMetadata`.
8. `planner/observability/events.py`: `AgentEvent` and `TokenUsage` (architecture §9). Only the model is needed here; the sinks come in Phase 6.
9. `planner/config.py`: a `pydantic-settings` `Settings` class for every variable in `.env.example`, including per-role model overrides such as `LLM_MODEL_REVIEW`.
10. Use `Decimal` for all money and round to 2 decimal places only at display time.

**Exit criteria**

- Unit tests cover validators, enum parsing, and JSON round-trips for every schema.
- The JSON schema of `FinalItinerary` is exported to `tests/fixtures/` so later contract tests can compare against it.

---

## Phase 2 — Curated Dataset and Repository

**Goal:** a reliable local dataset large enough for realistic 1–7 day plans (research §13 target).

**Tasks**

1. Write the seed files in `planner/data/seed/`:
   - `neighborhoods.json`: about 10 neighborhoods (research §4.1), with vibe tags and nearest metro station.
   - `attractions.json`: about 50 attractions with category, tags, coordinates, visit minutes, `price_aed`, `price_source`, `crowd_level`, `peak_hours`, `opening_hours_json`, and an `outdoor` flag.
   - `restaurants.json`: about 80 restaurants with cuisine, tier, and per-person price range.
   - `hotels.json`: about 30 hotels across budget, mid-range, and upscale tiers.
   - `fares.json`: RTA nol zone fares, the nol card cost, 7-day passes, and the taxi fare formula constants (research §2.3).
   - `price_ranges.json`: food tiers and category defaults (research §7).
   - `metro_stations.json`: stations with coordinates, line order, and zone.
   - `calendar.json`: Ramadan, Eid, National Day, major events, and Friday prayer timing.
   - `climate_normals.json`: monthly highs, lows, and precipitation for Dubai (used as the weather fallback in Phase 8).
2. Every record carries provenance: source name, source URL, and `as_of` date.
3. `scripts/build_dataset.py`:
   - Optional Overpass extract to bootstrap coordinates (research §3.1), cached to disk so it runs once.
   - Merge, deduplicate (normalized name plus distance under 50 m), and load into `planner.db` (SQLite).
   - Run the data-quality checks from research §11: Dubai bounding box, provenance present, non-negative AED with min ≤ max, parseable opening hours, visit minutes between 15 and 360, and a warning for records older than 6 months.
4. `planner/data/repository.py`: read-only access with methods such as `attractions(filter)`, `hotels(area, tier)`, `fares()`, and `neighborhood(id)`. It loads from SQLite and falls back to the JSON seed files if the database is missing.

**Exit criteria**

- `python scripts/build_dataset.py` builds `planner.db` from seed files with zero quality-check errors.
- Repository unit tests run against a small fixture dataset.
- The dataset covers every interest in the example request (culture, local food, beaches) with enough low-crowd options for a 4-day plan.

**Risk:** manual curation is the slowest part of the project. Start with a 20-attraction, 30-restaurant, 12-hotel subset so Phase 3 and Phase 4 are not blocked, then grow the dataset in parallel.

---

## Phase 3 — Tool Layer and Local Transport Model

**Goal:** typed, provenance-tagged tools over local data (architecture §8, research §5).

**Tasks**

1. `planner/tools/base.py`: the generic `ToolResult[T]` model and a small helper that wraps results with provenance and records `from_cache` and `fallback_used`.
2. `places.py` — `search_places(category, tags, near?, limit)`: tag filtering and optional distance sort.
3. `routes.py` — `compute_route(origin, dest, mode, depart_at?)`:
   - Look up the precomputed travel matrix first.
   - Fall back to the local transport model: walk, metro (walk to station, stations × 2.5 min, transfer penalty, walk from station), bus, and taxi with peak and off-peak speeds.
   - Price each leg with RTA zone fares or the taxi formula `max(min_fare, base + km × 2.45 + surcharges)`.
4. `hotels.py` — `search_hotels(area?, tier, nights)`.
5. `prices.py` — `estimate_costs(items)`: published prices first, curated ranges as the fallback.
6. `weather.py` — the interface plus a climate-normals-only implementation for now; Phase 8 adds the live API.
7. Extend `build_dataset.py` to precompute `travel_matrix` between all attractions, hotels, and restaurant clusters for each mode.

**Exit criteria**

- Unit tests for haversine distance, metro station lookup, zone fare calculation, the taxi formula (including the minimum fare and night start fare), and matrix-versus-fallback behavior.
- Each tool returns correct provenance: fares are `verified`, computed legs and taxi fares are `estimated`.

---

## Phase 4 — Deterministic Domain Services and Rule Engine

**Goal:** a complete itinerary can be produced and validated in plain Python, with no LLM (architecture §5 and §7). This is the most important phase for correctness.

**Seed-data decisions (locked from `planner/data/seed/`)**

- **No ratings in seed.** Attractions have no `rating` field. Keep optional `Attraction.rating` for later, but set research weight `w3 = 0` so the score never depends on missing data.
- **Interest vocabulary matches seed tags/categories**, not free prose:
  - `culture` → categories `museum`, `heritage`, `mosque`, `gallery`, `district` and tags `culture`, `heritage`, `history`, `architecture`
  - `local food` / `food` → restaurant tags `local_food`, `dining` (and emirati/lebanese/… cuisines as soft boosts)
  - `beaches` / `beach` → categories `beach`, `waterfront` and tags `beaches`, `outdoor`, `waterfront`
- **Restaurant placement.** Seed restaurants have no opening hours. Insert lunch (~12:30–13:30) and dinner (~19:00–20:00) by picking the nearest unused restaurant of the traveler’s food tier (default: hotel tier) that matches food interests when present; `SCH-003` only checks attractions.
- **Friday prayer.** Use `calendar.json` → `friday_prayer` (`12:15`–`13:30`) via `Repository.friday_prayer_window()` so mosque visits do not overlap that window on Fridays.
- **Fares.** Budget uses `fares.json` `nol_card_cost_aed` per traveler and compares `nol_passes_7_day` vs pay-per-trip when `num_days >= 4`.
- **Demo over-budget path.** Prefer a mid-range (or upscale) hotel on a deliberately tight AED budget so `BUD-001` fires before `budget.adjust`; the example problem-statement request (budget hotels, AED 5,000, 4 days) is the happy-path integration fixture.

**Tasks**

1. **Research service** (`services/research.py`)
   - Interest-to-category and tag mapping table aligned with the seed vocabulary above.
   - Scoring: `interest_match × w1 + (1 − crowd_penalty) × w2 + rating × w3 − price_penalty × w4`, with weights in config (`w3` defaults to 0; rating term is 0 when `rating` is null).
   - Honor `must_include` and `must_avoid` (match against place id, name substring, tag, or category).
   - Return 3–4 attraction candidates per day plus spares in a `CandidateSet`, plus ranked restaurants and neighborhoods.
2. **Logistics service** (`services/logistics.py`)
   - `prepare`: hotel-area options and a transit baseline. This step does not depend on research results, so it can run in parallel in the graph.
   - `choose_hotel`: minimize average travel time to the top candidates within the requested tier.
   - `cluster`: k-means on coordinates with k equal to `num_days` and a fixed random seed, then rebalance clusters that are too large or too small.
   - `sequence`: nearest-neighbor ordering from the hotel, starting at 09:00, inserting lunch and dinner windows (nearest matching restaurant; see seed decision above), respecting attraction opening hours, Friday prayer timing for mosques, and the hot-month outdoor window (May–Sep: prefer outdoor slots outside 11:00–16:00).
   - `choose_mode`: pick metro, bus, taxi, or walk for each leg by duration and cost.
3. **Budget service** (`services/budget.py`)
   - Accommodation, food, transport, activities, and buffer as defined in architecture §5.
   - Add the nol card cost per traveler, and compare the 7-day pass with pay-per-trip for trips of 4 days or more.
   - When over budget, generate ranked alternatives (cheaper hotel tier, free attraction swaps, metro instead of taxi, cheaper food tier), each with its AED saving.
   - `adjust`: apply the best alternatives until the plan fits, or report the minimum feasible budget.
   - Report the verified, API, and estimated share of the total.
4. **Rule engine** (`services/review.py`)
   - One pure function per rule from `BUD-001` to `SCP-001`, registered in a table with its ID, category, and severity.
   - A `strict` mode that tightens thresholds, such as a 10-hour day cap.
   - `run_rules(draft) -> ReviewReport`, with `passed` false if any issue is a blocker.
   - `SCH-003` validates attraction hours only; meal restaurants are treated as open in their fixed lunch/dinner windows because seed restaurants lack hours.
5. **Revision routing** (`graph/routing.py`, kept outside the graph so it can be unit-tested): `route_after_review` exactly as in architecture §6.

**Exit criteria**

- Unit tests for every rule, each with one passing and one failing fixture.
- Unit tests for budget math, alternatives ordering, clustering determinism, and sequencing against opening hours.
- An integration test chains research, logistics, budget, and rules on a hand-built `TripRequest` for the example trip and produces a valid draft.
- The demo scenario fixture fires `BUD-001`, and after `budget.adjust` the rules pass.

---

## Phase 5 — LLM Layer

**Goal:** the LLM handles only language tasks, always through validated structured output (architecture §11, research §10).

**Tasks**

1. `planner/llm.py` — `get_chat_model(role)`: reads provider, model, and temperature from settings, with per-role overrides. Temperature is 0 for `parser` and `review`, and slightly higher for `narrative`.
2. A `structured_call(model, schema, prompt)` helper that uses `with_structured_output`, validates with Pydantic, and retries once with the validation error included in the prompt.
3. **Parser** (`services/parser.py`): raw text to `TripRequest`. Fill defaults (1 traveler, mid-range hotel, 10% buffer) and record each default in `assumptions`. Detect out-of-scope requests (not Dubai, more than 7 days).
4. **Research justification**: a short reason per pick. Any place the LLM names must resolve to a dataset ID or be discarded.
5. **Review critique**: a qualitative check of preference fit and variety that may only add `warning` or `info` issues.
6. **Narrative**: a final trip summary written from the structured itinerary. The prompt forbids inventing prices or durations.
7. **Fake LLM** for tests and CI: returns canned structured outputs keyed by prompt type, so the whole system runs without an API key.
8. **Parser evaluation set**: about 20 phrasings of trip requests with expected `TripRequest` fields, run on demand against a real model.

**Exit criteria**

- With the fake LLM, parser tests pass for the example request, a missing-budget request, and an out-of-scope request.
- With a real model, the parser evaluation reaches at least 90% field accuracy.
- A test confirms that the critique cannot add a `blocker` issue.

---

## Phase 6 — LangGraph Orchestration and Events

**Goal:** the five agents run as a LangGraph graph with parallel fan-out, a join, and a bounded review loop (architecture §6). This phase delivers the first full end-to-end slice.

**Tasks**

1. `graph/state.py`: `PlannerState` with append-only reducers for `revision_notes` and `events`.
2. `graph/nodes.py`: one thin function per node, each calling a service and returning a partial state update:
   - `parse_request`, `orchestrator`, `destination_research`, `logistics_prepare`, `logistics_plan`, `budget`, `budget_adjust`, `review`, `revision_router`, `finalize`.
3. `graph/graph.py`: build the `StateGraph`:
   - Fan-out from `orchestrator` to `destination_research` and `logistics_prepare`.
   - Join both into `logistics_plan` with a multi-source edge.
   - Conditional edges from `review` using `route_after_review`, and `iteration` incremented on each revision.
   - An early exit from `orchestrator` to `finalize` for out-of-scope requests.
   - An optional checkpointer (in-memory or SQLite) for step-through replay.
4. Event emission: each node emits `start`, `tool_call`, `output`, `revision`, and `end` events through the LangGraph stream writer, with summary, payload snapshot, latency, and token usage.
5. Event sinks: an in-memory queue for the UI and a JSONL log per run in `runs/<run_id>.jsonl`.
6. A command-line entry point, `python -m planner "Plan a 4-day trip..."`, that streams events to the terminal and prints the final itinerary as JSON.
7. Optional LangSmith or OpenTelemetry tracing behind an environment flag.

**Exit criteria**

- A contract test: the graph, run with the fake LLM, returns a valid `FinalItinerary` for the example request.
- A test asserts that `destination_research` and `logistics_prepare` run in the same superstep.
- The demo scenario completes with at least one revision through `budget_adjust`, and the run log shows the change.
- A test with a permanently failing rule confirms the loop stops at `MAX_REVISIONS` and returns `review.passed=false` with outstanding issues listed.

---

## Phase 7 — Streamlit UI

**Goal:** visualize which agent is running, what it produced, and how the plan changes during review (architecture §10).

**Tasks**

1. **Input panel:** free-text request, sample prompts (including the demo scenario), optional start date, strict-review toggle, and live-weather toggle.
2. **Live trace panel:** consume streamed events, highlight the active agent, show tool calls, and mark revisions with `st.status` containers.
3. **Itinerary panel:** day-by-day cards with time slots, travel legs (mode, duration, cost), and provenance badges for verified, API, and estimated values.
4. **Budget panel:** category bar chart, budget gauge, alternatives table with AED savings, and the verified, API, and estimated share.
5. **Review panel:** issues grouped by iteration and rule ID.
6. Readable error states for out-of-scope requests, LLM validation failures, and infeasible budgets.
7. Attribution footer: "© OpenStreetMap contributors" and "Weather data by Open-Meteo.com".

**Exit criteria**

- The example request runs end to end in the browser, and the trace updates live while agents execute.
- The demo scenario visibly shows the budget revision in both the trace and the review panel.
- The strict-review toggle triggers a schedule revision.

---

## Phase 8 — Weather and Dubai Pulse Calibration

**Goal:** add the only runtime network dependency, with safe fallbacks (architecture §8, research §2.2 and §6).

**Tasks**

1. `planner/data/cache.py`: a SQLite response cache keyed by `(provider, normalized_params_hash)` with a TTL, 6 hours for weather.
2. `planner/data/providers/open_meteo.py`: an `httpx` client with a 5-second timeout and two retries with exponential backoff.
3. Complete `get_weather`: use the forecast for dates within 16 days, otherwise climate normals. On any error, fall back to normals and set `fallback_used=true`.
4. Use weather in the research and logistics services: prefer indoor activities in the afternoon when the high exceeds 35 °C. Feed it into rule `SCH-005`.
5. `planner/data/providers/dubai_pulse.py`: load the DTCM hotel performance CSV during the dataset build, compute monthly ADR multipliers, and apply them to hotel prices when a start date is given.
6. Wire the `ENABLE_WEATHER_API` flag and the UI toggle.

**Exit criteria**

- Tool tests use recorded Open-Meteo responses and cover a cache hit, a cache miss, a timeout, and a date beyond 16 days.
- With networking disabled, the app still completes a full run using normals.
- A start date in peak season (November–March) raises the hotel estimate compared with a low-season date.

---

## Phase 9 — Polish, Metrics, and Demo

**Goal:** make the prototype demonstrable and measurable for technical and nontechnical audiences.

**Tasks**

1. **Map panel:** `pydeck` or `folium` map with the day's route and the hotel pin.
2. **Revision diff:** show what changed between drafts (hotel, swapped attractions, mode changes, budget delta).
3. **Run summary:** end-to-end and per-agent latency, LLM calls, tokens, tool calls, weather source, revisions, rule-pass rate, and budget headroom (architecture §15).
4. **Time-travel view:** step through checkpoints to show how the plan evolved.
5. **Golden scenarios** in `tests/scenarios/`: budget-tight, culture-heavy, family, 1-day, 7-day, low crowd tolerance, and the demo scenario. Each asserts properties: rules pass, interests are covered, no duplicates, and at least one revision in the demo scenario.
6. A demo script for a 5-minute walkthrough, and a final README update with screenshots.

**Exit criteria**

- All golden scenarios pass with the fake LLM in CI and with a real model locally.
- A fresh clone can be set up and run with the documented commands in under 10 minutes.

---

## 3. Success Criteria Traceability

| Success criterion (problemStatement §9) | Delivered in | Verified by |
| --- | --- | --- |
| Accept natural-language requests and produce a structured Dubai itinerary | P5 parser, P6 graph | Contract test on `FinalItinerary`; parser evaluation |
| Demonstrate meaningful collaboration among specialized agents | P6 parallel fan-out, join, and revision routing | Superstep test; live trace in P7 |
| Generate realistic schedules and estimated budgets | P2 data, P3 transport model, P4 services | Rule tests `SCH-*` and `BUD-*`; golden scenarios |
| Detect and revise at least one constraint violation | P4 rules and budget adjust, P6 loop | Demo scenario fires `BUD-001` and passes after revision |
| Visualize agent execution and how the plan changes | P6 events, P7 trace and review panels, P9 diff | Manual demo; event log assertions |

## 4. Cross-Cutting Practices

- **Testing pyramid:** most tests are pure unit tests on services and rules; graph tests use the fake LLM; real-LLM tests run only on demand.
- **No LLM-invented facts:** every price, duration, and place comes from a tool, and every place the LLM names must resolve to a dataset record.
- **Secrets:** API keys come only from the environment or Streamlit secrets, and are never logged or written to run logs.
- **Determinism:** fixed seeds for clustering, temperature 0 for parsing and review, and rule-based pass/fail.
- **Definition of done for each phase:** tests pass in CI, types check, and the phase's exit criteria are demonstrated.

## 5. Risks and Mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Manual data curation takes longer than planned | Blocks P3 and P4 | Start with a minimal subset; grow the dataset in parallel |
| LLM structured output is unreliable on some providers | Parser failures | One retry with the validation error; fake LLM in CI; parser evaluation set |
| k-means produces unbalanced or geographically odd days | Infeasible schedules | Rebalancing step, then `SCH-001` and `SCH-002` force a re-plan |
| Revision loop oscillates between two fixes | Wasted iterations | Hard `MAX_REVISIONS` cap; record applied fixes in `revision_notes` and skip repeats |
| Parallel nodes overwrite shared state | Lost data | Append-only reducers; nodes return partial updates only |
| Curated prices go stale | Inaccurate budgets | `as_of` dates on every record; build script warns on data older than 6 months |

## 6. Open Questions

1. ~~**Ratings in the scoring formula.**~~ **Resolved in Phase 4:** seed attractions have no ratings; `w3 = 0` for the MVP and a null rating contributes 0.
2. **Extra seed files.** `research.md` relies on `metro_stations.json`, `calendar.json`, and climate normals, which are not listed in the architecture's `seed/` folder. This plan adds them in Phase 2; the architecture doc should be updated to match. *(Phase 2 seed files are present; architecture §8 table still needs a doc sync.)*
3. ~~**Restaurant placement.**~~ **Resolved in Phase 4:** nearest unused restaurant of the traveler’s food tier (defaulting to hotel tier), preferring `local_food` / food-interest tags when those interests are stated. Seed restaurants have no hours, so meal slots use fixed windows.
4. **LLM provider for the demo.** The provider is configurable, but one should be chosen and tested before Phase 5 exit.
