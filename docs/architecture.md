# Architecture — Dubai AI Travel Planner

This document describes the technical architecture for the Dubai AI Travel Planner defined in [problemStatement.md](./problemStatement.md). Data-source details are covered in [research.md](./research.md).

## 1. Goals and Design Principles

| Principle | What it means in practice |
| --- | --- |
| One orchestrator, shared domain | LangGraph owns sequencing. Schemas, tools, and data stay independent of the graph so services can be tested without running the graph. |
| Deterministic where possible | Budget math, distance/time lookups, and validation rules are plain Python. The LLM handles language understanding, recommendation, and synthesis. |
| Provenance on every fact | Every price, duration, or place carries a `source` tag (`verified`, `api`, `estimated`) so the UI can show how trustworthy each value is. |
| Offline-first | The app runs end-to-end on the curated local dataset. External APIs are optional enhancements behind the same tool interface. |
| Observable | Every agent step emits an event that the UI renders live, showing which agent is executing, what it produced, and how the plan changed. |
| Bounded loops | The review-revise loop has a hard iteration cap so runs always terminate. |

## 2. High-Level Architecture

```mermaid
flowchart TB
    subgraph UI["Presentation Layer (Streamlit)"]
        Input[Trip request form / chat]
        Trace[Live agent trace panel]
        Output[Itinerary, budget, map views]
    end

    subgraph Orchestration["Orchestration Layer"]
        LG[LangGraph graph]
    end

    subgraph Core["Domain Core"]
        Schemas[Pydantic schemas]
        Services[Domain services:<br/>research, logistics, budget, review]
        Rules[Rule engine:<br/>budget + feasibility checks]
        Events[Event bus / tracer]
    end

    subgraph Tools["Tool Layer"]
        PlacesTool[Places tool]
        RoutesTool[Routes tool]
        HotelTool[Hotel tool]
        PriceTool[Price tool]
        WeatherTool[Weather tool]
    end

    subgraph Data["Data Layer"]
        Curated[(Curated JSON / SQLite)]
        Cache[(API response cache)]
        Providers[Provider adapters:<br/>OSM extract, Open-Meteo, Dubai Pulse CSV]
    end

    LLM[[Configurable LLM provider]]

    Input --> LG
    LG --> Services
    LG -.-> LLM
    Services --> Tools
    Services --> Rules
    Services --> Schemas
    Tools --> Curated
    Tools --> Cache
    Tools --> Providers
    LG --> Events
    Events --> Trace
    LG --> Output
```

### Layer responsibilities

| Layer | Responsibility |
| --- | --- |
| Presentation | Collect the trip request and render the live trace and final itinerary |
| Orchestration | LangGraph graph: nodes, shared state, parallel branches, and conditional revision routing |
| Domain core | Schemas, business logic, rules, and events |
| Tools | Typed functions the graph nodes call to fetch data |
| Data | Curated dataset, cache, and external provider clients |

## 3. Repository Layout

```text
multi-agent/
├── docs/
│   ├── problemStatement.md
│   ├── architecture.md
│   └── research.md
├── app/
│   └── streamlit_app.py            # UI entry point
├── planner/
│   ├── config.py                   # Settings (env vars, LLM provider, API keys, feature flags)
│   ├── llm.py                      # LLM factory
│   ├── schemas/
│   │   ├── request.py              # TripRequest, TravelerPreferences
│   │   ├── places.py               # Attraction, Restaurant, Neighborhood, Hotel
│   │   ├── logistics.py            # RouteLeg, DayPlan, ScheduledActivity
│   │   ├── budget.py               # CostItem, BudgetBreakdown, BudgetAlternative
│   │   ├── review.py               # ReviewIssue, ReviewReport
│   │   └── itinerary.py            # FinalItinerary output contract
│   ├── services/
│   │   ├── parser.py               # NL request -> TripRequest
│   │   ├── research.py             # candidate selection & ranking
│   │   ├── logistics.py            # hotel area choice, clustering, sequencing
│   │   ├── budget.py               # cost estimation & alternatives
│   │   └── review.py               # rule checks + LLM critique
│   ├── tools/
│   │   ├── base.py                 # Tool protocol, provenance wrapper
│   │   ├── places.py
│   │   ├── routes.py
│   │   ├── hotels.py
│   │   ├── prices.py
│   │   └── weather.py
│   ├── data/
│   │   ├── providers/              # overpass.py, open_meteo.py, dubai_pulse.py
│   │   ├── repository.py           # read access to curated dataset
│   │   ├── cache.py                # SQLite-backed HTTP response cache
│   │   └── seed/                   # attractions.json, restaurants.json, hotels.json, neighborhoods.json, fares.json, travel_matrix.json
│   ├── graph/
│   │   ├── state.py                # PlannerState TypedDict
│   │   ├── nodes.py                # node functions wrapping services
│   │   └── graph.py                # StateGraph construction
│   └── observability/
│       └── events.py               # AgentEvent model, event sink, callbacks
├── scripts/
│   └── build_dataset.py            # one-off ingestion to refresh seed data
├── tests/
│   ├── unit/
│   ├── integration/
│   └── scenarios/                  # golden trip requests & expected properties
├── .env.example
└── pyproject.toml
```

## 4. Domain Model (Pydantic Schemas)

The schemas are the contract shared by the graph nodes, the tools, and the UI.

```mermaid
classDiagram
    class TripRequest {
        +int num_days
        +date? start_date
        +Decimal budget_aed
        +bool excludes_flights
        +int travelers
        +list~str~ interests
        +HotelTier hotel_preference
        +CrowdTolerance crowd_tolerance
        +list~str~ must_include
        +list~str~ must_avoid
        +str raw_text
    }
    class Attraction {
        +str id
        +str name
        +str category
        +GeoPoint location
        +str neighborhood
        +int avg_visit_minutes
        +PriceInfo entry_price
        +CrowdLevel crowd_level
        +list~str~ tags
        +OpeningHours hours
        +Provenance source
    }
    class Hotel {
        +str id
        +str name
        +str neighborhood
        +HotelTier tier
        +PriceRange nightly_aed
        +GeoPoint location
        +Provenance source
    }
    class RouteLeg {
        +str from_id
        +str to_id
        +TransportMode mode
        +int duration_minutes
        +float distance_km
        +Decimal cost_aed
        +Provenance source
    }
    class DayPlan {
        +int day
        +str theme
        +list~ScheduledActivity~ activities
        +list~RouteLeg~ legs
    }
    class BudgetBreakdown {
        +Decimal accommodation
        +Decimal food
        +Decimal transport
        +Decimal activities
        +Decimal buffer
        +Decimal total
        +bool within_budget
        +list~BudgetAlternative~ alternatives
    }
    class ReviewReport {
        +bool passed
        +list~ReviewIssue~ issues
        +int iteration
    }
    class FinalItinerary {
        +TripRequest request
        +Hotel hotel
        +list~DayPlan~ days
        +BudgetBreakdown budget
        +ReviewReport review
        +list~str~ assumptions
        +RunMetadata metadata
    }
    FinalItinerary --> TripRequest
    FinalItinerary --> Hotel
    FinalItinerary --> DayPlan
    FinalItinerary --> BudgetBreakdown
    FinalItinerary --> ReviewReport
    DayPlan --> RouteLeg
    DayPlan --> Attraction
```

### Provenance

```python
class Provenance(BaseModel):
    kind: Literal["verified", "api", "estimated"]
    source_name: str            # e.g. "RTA fare table", "Open-Meteo", "curated price range"
    retrieved_at: datetime | None
    reference_url: str | None
```

- **verified**: a published official value, such as an RTA fare or an attraction's published ticket price, with its retrieval date.
- **api**: returned by a live external API during this run, or served from the cache.
- **estimated**: derived from curated ranges or heuristics, for example a mid-range restaurant price of AED 60–120 per person.

The UI renders a badge per value, and the budget breakdown reports what share of the total is verified, API-derived, or estimated.

## 5. Agents

All five agents are LangGraph nodes that call the same domain services. The graph decides **when** and **in what order** they run. The services decide **what** they compute.

| Agent | Inputs | Outputs | Tools | LLM role | Deterministic logic |
| --- | --- | --- | --- | --- | --- |
| Orchestrator | Raw user text, review feedback | `TripRequest`, task plan, `FinalItinerary` | — | Parse the request into constraints; write the final narrative | Default values, constraint validation |
| Destination Research | `TripRequest` | Ranked `Attraction` / `Restaurant` / `Neighborhood` candidates | Places, Weather | Map interests to categories; justify picks | Tag matching, crowd filtering, scoring |
| Logistics | `TripRequest`, candidates | Hotel area + `Hotel`, `DayPlan` list with `RouteLeg`s | Routes, Hotels | Explain trade-offs | Geographic clustering, nearest-neighbor sequencing, opening-hours fitting |
| Budget | Day plans, hotel | `BudgetBreakdown`, alternatives | Prices, Hotels | Phrase alternatives | Cost summation, buffer, swap search |
| Review | Full draft itinerary | `ReviewReport` with typed issues | — | Qualitative critique: preference fit, variety | Rule checks (see §7) |

### Agent responsibilities in detail

**Orchestrator**

1. Uses the LLM with structured output to parse the request into `TripRequest`.
2. Fills defaults for missing fields (for example 1 traveler, mid-range hotel, 10% budget buffer) and records each one in `assumptions`.
3. Rejects out-of-scope requests, such as non-Dubai trips or more than 7 days, with a clear message.
4. Assembles the `FinalItinerary` once review passes or the iteration cap is reached.

**Destination Research**

1. Maps interests (culture, food, beaches) to dataset categories and tags.
2. Pulls candidates from the Places tool, which reads the curated dataset.
3. Scores each candidate: `score = interest_match × w1 + (1 − crowd_penalty) × w2 + rating × w3 − price_penalty × w4`.
4. Returns about 3–4 candidates per day plus spares, so revisions have alternatives to swap in.

**Logistics**

1. Picks a hotel area by minimizing average travel time to the top candidates within the hotel tier.
2. Clusters candidates by neighborhood into day groups using k-means on coordinates, with k equal to `num_days`.
3. Orders activities within each day using nearest-neighbor ordering with opening-hour constraints, including Friday-prayer timing at mosques.
4. Calls the Routes tool for each leg and picks a mode (metro, bus, taxi, or walk) by duration and cost.
5. Produces a `DayPlan` for each day with time slots, starting from a 09:00 default with meal windows inserted.

**Budget**

1. Accommodation is the nightly rate × nights × rooms.
2. Food is the per-meal price by restaurant tier × meals × travelers.
3. Transport is the sum of `RouteLeg.cost_aed`, priced from RTA zone fares for metro and bus and from the taxi fare formula for taxis.
4. Activities are entry prices × travelers.
5. A buffer, 10% by default, covers incidentals.
6. If the total exceeds the budget, the agent generates ranked alternatives: a cheaper hotel tier, free attractions instead of paid ones, metro instead of taxi, or cheaper food tiers. Each alternative shows its AED saving.

**Review**

1. Runs the deterministic rule checks in §7.
2. Runs an LLM critique for subjective fit, such as whether the plan honors "avoid crowds".
3. Emits `ReviewIssue(severity, category, target, message, suggested_fix)`.
4. Fails the plan if any issue has `severity == "blocker"`.

## 6. LangGraph Orchestration

### Graph topology

```mermaid
flowchart TD
    START((START)) --> parse[parse_request]
    parse --> orchestrate[orchestrator]
    orchestrate --> research[destination_research]
    orchestrate --> logistics_prep[logistics_prepare<br/>hotel areas + transit baseline]
    research --> join{{join}}
    logistics_prep --> join
    join --> logistics_plan[logistics_plan<br/>cluster + sequence + routes]
    logistics_plan --> budget[budget]
    budget --> review[review]
    review -->|passed| finalize[finalize]
    review -->|blocker & iteration < MAX| revise[revision_router]
    review -->|iteration >= MAX| finalize
    revise -->|budget issue| budget_fix[budget_adjust]
    revise -->|schedule issue| logistics_plan
    revise -->|preference issue| research
    budget_fix --> logistics_plan
    finalize --> END((END))
```

- **Parallel fan-out:** `destination_research` and `logistics_prepare` run in the same superstep after `orchestrator`. Logistics prep computes hotel-area options and a baseline transit matrix that don't depend on the research output.
- **Join:** `logistics_plan` waits for both branches through a multi-source edge.
- **Conditional routing:** `review` returns a routing key. `revision_router` sends control to the node that owns the failing constraint.
- **Feedback loop:** each revision increments `iteration`. `MAX_REVISIONS` defaults to 3.

### Shared state

```python
class PlannerState(TypedDict):
    raw_request: str
    request: TripRequest | None
    candidates: CandidateSet | None
    hotel_options: list[Hotel]
    transit_baseline: TravelMatrix | None
    day_plans: list[DayPlan]
    hotel: Hotel | None
    budget: BudgetBreakdown | None
    review: ReviewReport | None
    iteration: int
    revision_notes: Annotated[list[str], operator.add]    # append-only reducer
    events: Annotated[list[AgentEvent], operator.add]     # append-only reducer
    final: FinalItinerary | None
```

- The append-only reducers let the parallel branches write events without overwriting each other.
- Each node returns a partial state update. Nodes never mutate the state in place.
- An optional checkpointer, the in-memory saver or SQLite saver, enables step-through replay in the UI ("time-travel" view of how the plan evolved).

### Revision routing logic

```python
def route_after_review(state: PlannerState) -> str:
    report = state["review"]
    if report.passed or state["iteration"] >= MAX_REVISIONS:
        return "finalize"
    top = max(report.issues, key=lambda i: SEVERITY_RANK[i.severity])
    return {
        "budget": "budget_adjust",
        "schedule": "logistics_plan",
        "duplicate": "logistics_plan",
        "preference": "destination_research",
        "missing_info": "destination_research",
    }[top.category]
```

### Tool binding

Each tool in `planner/tools/` is a plain typed function. Graph nodes call the domain services directly. LLM-driven sub-steps bind those functions with `@tool` from `langchain_core.tools`.

## 7. Validation and Review Rules

Deterministic checks run before the LLM critique and are the source of truth for pass/fail.

| Rule ID | Category | Check | Severity |
| --- | --- | --- | --- |
| `BUD-001` | budget | `budget.total <= request.budget_aed` | blocker |
| `BUD-002` | budget | Buffer ≥ 5% of total | warning |
| `SCH-001` | schedule | Each day's activities + travel ≤ 12 hours | blocker |
| `SCH-002` | schedule | No single leg > 60 minutes, unless it is a day trip | warning |
| `SCH-003` | schedule | Every activity falls within its opening hours | blocker |
| `SCH-004` | schedule | Lunch and dinner slots present each day | warning |
| `SCH-005` | schedule | Outdoor or beach activities avoid 11:00–16:00 in hot months (May–Sep) | warning |
| `DUP-001` | duplicate | No attraction appears twice across the trip | blocker |
| `PRF-001` | preference | Each stated interest is covered at least once | blocker |
| `PRF-002` | preference | With `crowd_tolerance == low`, at most one `high` crowd attraction per day, scheduled off-peak | warning |
| `PRF-003` | preference | Hotel tier matches the preference | warning |
| `MIS-001` | missing_info | Every activity has a location, duration, and cost | blocker |
| `SCP-001` | scope | 1 ≤ days ≤ 7 and the destination is Dubai | blocker |

The LLM critique can add only `warning` or `info` issues, so the pass/fail decision stays reproducible.

### Guaranteed demonstration of a revision

To meet the success criterion "detect and revise at least one constraint violation", the system includes:

- A **demo scenario** in which the first draft deliberately uses the user's preferred hotel tier, which pushes the total over budget, so `BUD-001` fires and the budget-adjust path runs.
- A **"strict review" toggle** in the UI that tightens thresholds, such as a 10-hour day cap, to trigger schedule revisions on demand.

## 8. Tool and Data Layer

### Tool interface

```python
class ToolResult(BaseModel, Generic[T]):
    data: T
    provenance: Provenance
    from_cache: bool
    fallback_used: bool
    warnings: list[str] = []
```

| Tool | Signature (simplified) | Primary source | Fallback |
| --- | --- | --- | --- |
| `search_places` | `(category, tags, near?, limit) -> list[Place]` | Curated dataset (OSM coordinates plus official hours and prices) | — |
| `compute_route` | `(origin, dest, mode, depart_at?) -> RouteLeg` | Precomputed `travel_matrix` | Local transport model: haversine × mode speed, metro graph, RTA fares |
| `search_hotels` | `(area?, tier, nights) -> list[Hotel]` | Curated hotel dataset | Dubai Pulse ADR benchmark × tier multiplier |
| `estimate_costs` | `(items) -> list[CostItem]` | Published prices + RTA fare table | Curated AED ranges |
| `get_weather` | `(dates) -> list[DailyWeather]` | Open-Meteo forecast (within 16 days) | Monthly climate normals |

Places, routes, hotels, and prices are read from local data. Weather is the only tool that calls the network.

### Weather resolution

```mermaid
flowchart LR
    Call[get_weather] --> Window{Dates within<br/>16 days?}
    Window -- no --> Normals[Monthly climate normals<br/>provenance=estimated]
    Window -- yes --> CacheHit{Cache hit<br/>and fresh?}
    CacheHit -- yes --> Cached[Return cached<br/>provenance=api, from_cache=true]
    CacheHit -- no --> API[Open-Meteo<br/>timeout + retry]
    API -- success --> Store[Store in cache] --> Return[Return<br/>provenance=api]
    API -- error --> Normals
```

- **Timeouts and retries:** 5-second timeout, two retries with exponential backoff, then monthly climate normals.
- **Cache:** a SQLite table keyed by `(provider, normalized_params_hash)`. Weather responses are kept for 6 hours.
- The travel matrix is built once by `scripts/build_dataset.py` from the local transport model, or from a one-time OSRM run, and is read locally at runtime.

### Curated dataset (SQLite tables, mirrored as JSON seed files)

| Table | Key columns |
| --- | --- |
| `neighborhoods` | id, name, lat, lng, vibe_tags, avg_hotel_tier, nearest_metro |
| `attractions` | id, name, category, tags, lat, lng, neighborhood_id, visit_minutes, price_aed, price_source, crowd_level, peak_hours, opening_hours_json, outdoor |
| `restaurants` | id, name, cuisine, tier, price_per_person_min/max, lat, lng, neighborhood_id |
| `hotels` | id, name, neighborhood_id, tier, nightly_min/max_aed, lat, lng, nearest_metro |
| `fares` | mode, zone_rule, card_type, fare_aed, effective_date, source_url |
| `travel_matrix` | from_id, to_id, mode, minutes, km, source, computed_at |
| `price_ranges` | category, tier, min_aed, max_aed, source, as_of |

## 9. Observability and Live Trace

```python
class AgentEvent(BaseModel):
    run_id: str
    agent: str
    step: str                        # "start" | "tool_call" | "output" | "revision" | "end"
    iteration: int
    timestamp: datetime
    summary: str                     # human-readable one-liner for the UI
    payload: dict | None             # structured output snapshot
    tokens: TokenUsage | None
    latency_ms: int | None
```

- Events come from `graph.stream(..., stream_mode=["updates", "custom"])`. Nodes also emit custom events through the stream writer.
- **Sink:** an in-memory queue consumed by Streamlit (`st.status` / `st.empty` containers), plus a JSONL log per run in `runs/`.
- **Optional:** LangSmith or OpenTelemetry tracing, toggled by environment variable.

## 10. Presentation Layer (Streamlit)

| Panel | Contents |
| --- | --- |
| Input | Free-text request, sample prompts, optional start date, strict-review toggle, live-weather toggle |
| Live trace | Timeline of `AgentEvent`s, with the active agent highlighted, tool calls shown, and revisions marked |
| Itinerary | Day-by-day cards with time slots, travel legs, and provenance badges |
| Map | `pydeck` or `folium` map with the day's route and the hotel pin |
| Budget | Category bar chart, budget gauge, alternatives table with savings, and the verified/API/estimated share |
| Review | Issues by iteration, with a diff of what changed between drafts |
| Run summary | Latency, LLM calls, tokens, revisions, rule-pass rate, and total cost |

## 11. LLM Configuration

- `planner/llm.py` exposes `get_chat_model(role: str)`, which returns a LangChain chat model used by the graph nodes.
- Settings come from environment variables: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_TEMPERATURE`, and per-role overrides such as `LLM_MODEL_REVIEW`.
- Temperature is 0 for parsing and review, and slightly higher for narrative writing.
- Structured output uses provider-native JSON schema, tool calling, or `with_structured_output`, always validated with Pydantic and retried once on validation failure.

## 12. Configuration and Secrets

```text
# .env.example
LLM_PROVIDER=groq             # or google_genai/gemini, ollama, openai, fake
LLM_MODEL=openai/gpt-oss-120b
LLM_API_KEY=
ENABLE_WEATHER_API=true
MAX_REVISIONS=3
BUDGET_BUFFER_PCT=0.10
```

- Secrets come only from the environment or the Streamlit secrets store. They are never committed and never logged.

## 13. Error Handling

| Failure | Behavior |
| --- | --- |
| LLM output fails schema validation | One automatic retry with the validation error in the prompt, then surface a readable error |
| Open-Meteo timeout or error | Fall back to monthly climate normals and set `fallback_used=true` |
| Request out of scope | Orchestrator returns a scoped refusal with suggestions, such as a 7-day maximum |
| Revision cap reached with blockers remaining | Return the best draft with the outstanding issues clearly listed and `review.passed=false` |
| Infeasible budget (below the minimum possible cost) | Budget agent reports the minimum feasible budget and the cheapest plan |

## 14. Testing Strategy

| Level | What is tested | Approach |
| --- | --- | --- |
| Unit | Budget math, rule engine, clustering, sequencing, fare calculation | Pure-function tests on fixtures |
| Tool | Weather adapter, travel-matrix lookup, and local fallbacks | Recorded Open-Meteo responses; simulated timeouts |
| Contract | The graph emits a valid `FinalItinerary` | Schema validation on outputs |
| Scenario | Golden requests (budget-tight, culture-heavy, family, 1-day, 7-day) | Property assertions: rules pass, interests covered, ≥ 1 revision in the demo scenario |
| LLM | Parser accuracy on varied phrasings | Small evaluation set with expected `TripRequest` fields; a fake LLM in CI |

## 15. Run Metrics

Each run records:

- End-to-end latency and per-agent latency
- Number of LLM calls and total tokens
- Number of tool calls and whether weather came from Open-Meteo or climate normals
- Number of review iterations and the issues resolved
- Final rule-pass rate and the budget headroom

## 16. Out of Scope (MVP)

- Live booking of hotels or tickets, and guaranteed real-time prices
- Flights
- Destinations other than Dubai, and trips longer than 7 days
- Multi-user accounts and persistence beyond local run logs

## 17. Implementation Milestones

1. **Foundation:** schemas, curated seed dataset, repository, rule engine, and budget service with tests.
2. **Tools:** tool interface, curated-only implementations, and the travel matrix.
3. **LangGraph graph:** parallel branches, review loop, and streaming events.
4. **Streamlit UI:** input form, live trace, itinerary, and budget panels.
5. **Weather:** Open-Meteo adapter with a cache and a climate-normal fallback. Dubai Pulse ADR is loaded from a CSV during the dataset build.
6. **Polish:** run metrics, map, revision diff, and demo scenarios.
