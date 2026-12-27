# Playbook — How the Dubai AI Travel Planner Is Called

This playbook shows the runtime call sequence for the system in [architecture.md](./architecture.md). It covers how a trip request enters the graph, how LangGraph invokes each agent, and how the two parallel branches call their services and tools.

Nodes and services are different things. A **node** is what LangGraph schedules. A **service** is the Python module the node calls. Tools and the LLM sit under the service.

| Agent | LangGraph nodes | Service the nodes call |
| --- | --- | --- |
| Orchestrator | `parse_request`, `orchestrator`, `finalize` | `services/parser.py`, orchestrator assembly in the finalize node |
| Destination Research | `destination_research` | `services/research.py` |
| Logistics | `logistics_prepare`, `logistics_plan` | `services/logistics.py` |
| Budget | `budget`, `budget_adjust` | `services/budget.py` |
| Review | `review`, `revision_router` | `services/review.py` |

`revision_router` is routing logic (`route_after_review`), not a planning agent. It chooses the next node and does not call a tool or the LLM.

## 1. How a run starts

Streamlit and the command-line entry point call the same graph. Neither one calls an agent directly.

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Entry as Streamlit or CLI
    participant Graph as LangGraph runtime
    participant Sink as Event sink

    User->>Entry: Natural-language trip request<br/>plus toggles (strict review, live weather)
    Entry->>Entry: Build initial PlannerState<br/>raw_request, iteration=0, empty lists
    Entry->>Graph: graph.stream(state, stream_mode=updates+custom)

    loop Each node the graph schedules
        Graph->>Sink: AgentEvent (start, tool_call, output, revision, end)
        Sink-->>Entry: Event for the live trace
    end

    Graph-->>Entry: Final state, including FinalItinerary
    Entry-->>User: Itinerary, budget, review, trace
```

`graph.stream` is the single entry point. The runtime then invokes node functions in the order defined in [architecture.md](./architecture.md) §6. Each node returns a **partial** state update. The `events` and `revision_notes` fields use append-only reducers, so the two parallel branches can both write events in the same step.

An optional checkpointer (in-memory or SQLite) records each step for the UI time-travel view. It sits beside this sequence and does not change who calls whom.

## 2. Happy path through the agents

This is the path when the request is in scope and the first draft passes review. No revision branch runs.

```mermaid
sequenceDiagram
    autonumber
    participant Graph as LangGraph runtime
    participant Parse as parse_request
    participant Orch as orchestrator
    participant Research as destination_research
    participant Prep as logistics_prepare
    participant Plan as logistics_plan
    participant Budget as budget
    participant Review as review
    participant Final as finalize

    Graph->>Parse: invoke(raw_request)
    Parse-->>Graph: request, assumptions, events

    Graph->>Orch: invoke(request)
    Orch-->>Graph: validated TripRequest

    par Same superstep
        Graph->>Research: invoke(request)
        Research-->>Graph: candidates, events
    and
        Graph->>Prep: invoke(request)
        Prep-->>Graph: hotel_options, transit_baseline, events
    end

    Note over Graph,Plan: Join. logistics_plan runs only after both branches have written state.

    Graph->>Plan: invoke(request, candidates, hotel_options, transit_baseline)
    Plan-->>Graph: hotel, day_plans, events

    Graph->>Budget: invoke(request, hotel, day_plans)
    Budget-->>Graph: budget, events

    Graph->>Review: invoke(request, hotel, day_plans, budget)
    Review-->>Graph: review.passed = true

    Graph->>Final: invoke(full draft)
    Final-->>Graph: final itinerary, events
```

`destination_research` and `logistics_prepare` do not call each other. LangGraph starts both after `orchestrator` returns, in one superstep. `logistics_plan` is the join: its incoming edges are the two branches, so it waits until `candidates`, `hotel_options`, and `transit_baseline` are all present.

## 3. Out-of-scope request

If the trip is not for Dubai, or it is longer than 7 days, the orchestrator stops the run before any specialist agent is called.

```mermaid
sequenceDiagram
    autonumber
    participant Graph as LangGraph runtime
    participant Parse as parse_request
    participant Orch as orchestrator
    participant Final as finalize
    participant Research as destination_research
    participant Prep as logistics_prepare

    Graph->>Parse: invoke(raw_request)
    Parse-->>Graph: request
    Graph->>Orch: invoke(request)
    Orch-->>Graph: refusal, scope issue SCP-001
    Graph->>Final: invoke(refusal)
    Final-->>Graph: readable refusal and suggestions

    Note over Research,Prep: Not called
```

## 4. What each parallel agent calls

### 4.1 Destination Research

The research node calls the research service. The service calls tools for facts and the LLM only to justify picks that already exist in the dataset.

```mermaid
sequenceDiagram
    autonumber
    participant Graph as LangGraph runtime
    participant Node as destination_research
    participant Svc as research service
    participant Places as Places tool
    participant Weather as Weather tool
    participant Repo as Curated dataset
    participant LLM as LLM

    Graph->>Node: state.request
    Node->>Svc: select_candidates(request)

    Svc->>Svc: Map interests to categories and tags
    Svc->>Places: search_places(category, tags, limit)
    Places->>Repo: read attractions, restaurants, neighborhoods
    Repo-->>Places: records with provenance
    Places-->>Svc: ToolResult list

    opt Live weather enabled and dates within 16 days
        Svc->>Weather: get_weather(dates)
        Weather-->>Svc: daily forecast or climate normals
    end

    Svc->>Svc: Score, filter crowd and must_avoid,<br/>keep must_include, retain spares
    Svc->>LLM: Justify the chosen places
    LLM-->>Svc: short reasons
    Svc->>Svc: Drop any place that is not a dataset id

    Svc-->>Node: CandidateSet
    Node-->>Graph: candidates + AgentEvents
```

Weather is the only call that can leave the machine. Places always read the local dataset. The LLM never supplies a price, a duration, or a new place.

### 4.2 Logistics prepare (the other side of the fan-out)

This branch starts in the same superstep as destination research. Its inputs are the trip request only, so it does not wait for candidates.

```mermaid
sequenceDiagram
    autonumber
    participant Graph as LangGraph runtime
    participant Node as logistics_prepare
    participant Svc as logistics service
    participant Hotels as Hotels tool
    participant Routes as Routes tool
    participant Repo as Curated dataset

    Graph->>Node: state.request
    Node->>Svc: prepare(request)

    Svc->>Hotels: search_hotels(tier, nights)
    Hotels->>Repo: read hotels and neighborhoods
    Repo-->>Hotels: hotels in the requested tier
    Hotels-->>Svc: hotel area options

    Svc->>Routes: baseline legs between areas and metro hubs
    Routes->>Repo: travel_matrix, else local transport model
    Repo-->>Routes: minutes, km, fare
    Routes-->>Svc: transit baseline

    Svc-->>Node: hotel_options, transit_baseline
    Node-->>Graph: partial state + AgentEvents
```

### 4.3 After the join: plan, budget, review

Once both branches have written state, the remaining agents run one after another. Each node calls its own service. Services call tools. Review calls the rule engine first and the LLM second.

```mermaid
sequenceDiagram
    autonumber
    participant Graph as LangGraph runtime
    participant Plan as logistics_plan
    participant LogSvc as logistics service
    participant Routes as Routes tool
    participant Budget as budget
    participant BudSvc as budget service
    participant Prices as Prices tool
    participant Review as review
    participant Rules as rule engine
    participant LLM as LLM

    Graph->>Plan: candidates + hotel_options + transit_baseline
    Plan->>LogSvc: plan(request, candidates, hotel_options)

    LogSvc->>LogSvc: choose_hotel by average travel time within tier
    LogSvc->>LogSvc: k-means cluster into num_days groups
    LogSvc->>LogSvc: nearest-neighbor sequence, opening hours, meals

    loop Each leg in each day
        LogSvc->>Routes: compute_route(origin, dest, depart_at)
        Routes-->>LogSvc: RouteLeg (mode, minutes, cost, provenance)
    end

    LogSvc-->>Plan: hotel + day_plans
    Plan-->>Graph: partial state

    Graph->>Budget: hotel + day_plans
    Budget->>BudSvc: estimate(request, hotel, day_plans)
    BudSvc->>Prices: estimate_costs(stay, meals, fares, tickets)
    Prices-->>BudSvc: CostItems
    BudSvc->>BudSvc: sum categories, add buffer, rank alternatives if over budget
    BudSvc-->>Budget: BudgetBreakdown
    Budget-->>Graph: partial state

    Graph->>Review: full draft
    Review->>Rules: run rules BUD-001 through SCP-001
    Rules-->>Review: blocker and warning issues
    Review->>LLM: qualitative critique (warning and info only)
    LLM-->>Review: extra issues
    Review-->>Graph: ReviewReport
```

`logistics_plan` is the part of the Logistics agent that needs research output: hotel choice, clustering, sequencing, and per-leg routes. `logistics_prepare` has already finished by this point and is not called again on the happy path.

## 5. How a revision calls agents again

Review does not edit the itinerary. It returns a report, and `route_after_review` names the next node. The graph increments `iteration` on every revision. `MAX_REVISIONS` defaults to 3.

```mermaid
sequenceDiagram
    autonumber
    participant Review as review
    participant Router as revision_router
    participant Research as destination_research
    participant Plan as logistics_plan
    participant Adjust as budget_adjust
    participant Budget as budget
    participant Final as finalize

    Review->>Router: ReviewReport

    alt passed, or iteration at MAX_REVISIONS
        Router->>Final: assemble best draft
        Note over Final: If blockers remain, review.passed stays false<br/>and the outstanding issues are listed
    else Highest-severity issue is budget
        Router->>Adjust: apply ranked AED savings
        Adjust->>Plan: rebuild days for the cheaper choices
        Plan->>Budget: re-estimate
        Budget->>Review: review again, iteration + 1
    else Highest-severity issue is schedule or duplicate
        Router->>Plan: re-cluster or re-sequence
        Plan->>Budget: re-estimate
        Budget->>Review: review again, iteration + 1
    else Highest-severity issue is preference or missing_info
        Router->>Research: pick again from spares
        Note over Research,Plan: logistics_prepare is not called again.<br/>The join continues with the hotel options and<br/>transit baseline already in state.
        Research->>Plan: plan with the new candidates
        Plan->>Budget: re-estimate
        Budget->>Review: review again, iteration + 1
    end
```

Routing by the top issue:

| Top issue category | Next node | Why that node |
| --- | --- | --- |
| `budget` | `budget_adjust`, then `logistics_plan` | Apply a cheaper hotel tier, free attractions, metro instead of taxi, or a cheaper food tier, then rebuild the days those swaps affect |
| `schedule`, `duplicate` | `logistics_plan` | The candidates still fit; the day order, hours, or repeated place does not |
| `preference`, `missing_info` | `destination_research`, then the join into `logistics_plan` | The place list itself is wrong, so research runs again and logistics re-plans from the new candidates |
| passed, or cap reached | `finalize` | Stop the loop and assemble `FinalItinerary` |

On a preference revision, only `destination_research` is re-entered. `logistics_prepare` stays idle because hotel-area options and the transit baseline are already in state. The join must treat that existing state as the second branch's input, so `logistics_plan` can run without both branches firing again.

`budget_adjust` calls the budget service's `adjust` function. It records the applied fix in `revision_notes` so the same swap is not applied twice if the loop comes back.

## 6. Call stack at a glance

```text
User
  └─ Streamlit or CLI
       └─ LangGraph runtime  (graph.stream)
            ├─ parse_request ───────────── parser service ── LLM
            ├─ orchestrator ────────────── scope check, defaults
            ├─ par
            │    ├─ destination_research ─ research service
            │    │     ├─ Places tool ──── curated dataset
            │    │     ├─ Weather tool ─── cache, else Open-Meteo, else climate normals
            │    │     └─ LLM (justification only)
            │    └─ logistics_prepare ──── logistics service
            │          ├─ Hotels tool ──── curated dataset
            │          └─ Routes tool ──── travel matrix, else local transport model
            ├─ logistics_plan ──────────── logistics service ── Routes tool (one call per leg)
            ├─ budget ──────────────────── budget service ── Prices tool
            ├─ review ──────────────────── rule engine, then LLM critique
            ├─ revision_router ─────────── one of budget_adjust | logistics_plan | destination_research | finalize
            └─ finalize ────────────────── LLM narrative over the structured itinerary
```

Every arrow that produces a price, a duration, or a place ends at a tool. The LLM is called from `parse_request`, from research (justification), from review (critique), and from `finalize` (narrative). Specialist nodes never call each other; LangGraph is the only caller of a node.
