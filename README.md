# AI Travel Planner For Dubai

A multi-agent LangGraph app that turns a natural-language Dubai trip request into a budget-checked, day-by-day itinerary — with a live agent trace you can watch.

![Dubai AI Travel Planner — agent trace and itinerary](docs/screenshots/planner.png)

## Features

- **Five cooperating agents** orchestrated with LangGraph: orchestrator, destination research, logistics, budget, and review.
- **Parallel fan-out** — destination research and logistics preparation run concurrently, then merge into day planning.
- **Bounded review loop** — the review agent checks budget, schedule feasibility, preferences, and duplicates, and routes back for revisions (up to `MAX_REVISIONS`).
- **Deterministic where it matters** — distances, travel times, fares, and budget math are plain Python over a curated Dubai dataset; the LLM handles parsing, ranking, and narrative.
- **Provenance on every fact** — prices and durations are tagged `verified`, `api`, or `estimated` so the UI shows how trustworthy each value is.
- **Offline-first** — runs end to end with a fake LLM (`--fake`) and the bundled seed data; no API key or network needed for tests or demos.
- **Observable** — every agent step emits an event; the Streamlit UI renders a live trace, and each run writes `runs/<run_id>.jsonl`.
- **Two interfaces** — a CLI (`python -m planner`) that prints the final itinerary as JSON, and a Streamlit UI.

| Budget breakdown |
| --- |
| ![Budget panel](docs/screenshots/budget.png) |

## Tech stack

| Layer | Technology |
| --- | --- |
| Orchestration | LangGraph, LangChain Core |
| LLMs | Groq (orchestrator, research, logistics, budget, parser, narrative); Ollama Cloud `nemotron-3-ultra` for review; Gemini supported via `langchain-google-genai` |
| Schemas | Pydantic v2, pydantic-settings |
| Data | Curated JSON seed data in `planner/data/seed/`, optional SQLite build (`planner.db`) |
| UI | Streamlit, PyDeck |
| Tooling | pytest, ruff, mypy (strict), GitHub Actions CI |

## Setup and run

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env
```

For real LLM calls, set `GROQ_API_KEY` and `OLLAMA_API_KEY` in `.env`. Leave them empty to use the fake provider (tests and `--fake` demos never need keys).

### Command line

```bash
python -m planner "Plan a 4-day trip to Dubai with a budget of AED 5,000 ..."
python -m planner --example --fake          # problem-statement example, offline fake LLM
python -m planner --demo --fake             # over-budget demo: BUD-001 → budget_adjust
python -m planner --example --fake --strict # 10-hour day cap → schedule revision
```

Agent events stream to stderr while the graph runs; the final `FinalItinerary` is printed as JSON on stdout. Each run also writes `runs/<run_id>.jsonl` (disable with `--no-log`). Exit codes: `0` planned, `2` out of scope, `1` error.

### Streamlit UI

```bash
streamlit run app/streamlit_app.py
```

The page has an input panel (free-text request, sample prompts, offline fake LLM / strict review / live weather toggles), a live **Agent trace**, and **Itinerary**, **Budget**, and **Review** panels.

### Curated dataset (optional)

The app reads the JSON seeds in `planner/data/seed/` directly. To build the SQLite mirror used for faster queries:

```bash
python scripts/build_dataset.py --skip-travel-matrix   # writes planner.db after quality checks
python scripts/build_dataset.py                        # also builds the travel matrix
```

### Checks

```bash
ruff check .
ruff format --check .
mypy
pytest
```

CI runs the same commands on Python 3.11 with `LLM_PROVIDER=fake` and no LLM keys.

## How it works

```text
                ┌────────────────────┐
                │   parse_request    │  natural language → TripRequest
                └─────────┬──────────┘
                          ▼
                ┌────────────────────┐
                │    orchestrator    │  scope check + dispatch
                └───┬────────────┬───┘
                    ▼            ▼        (parallel fan-out)
        ┌─────────────────┐  ┌──────────────────┐
        │ destination_    │  │ logistics_       │
        │ research        │  │ prepare          │
        └────────┬────────┘  └────────┬─────────┘
                 └──────────┬─────────┘
                            ▼
                ┌────────────────────┐
                │   logistics_plan   │  cluster, sequence, travel legs
                └─────────┬──────────┘
                          ▼
                ┌────────────────────┐
                │       budget       │  cost estimate + alternatives
                └─────────┬──────────┘
                          ▼
                ┌────────────────────┐      fail      ┌────────────────┐
                │       review       │ ─────────────► │ revision_router│
                └─────────┬──────────┘                └───┬────────┬───┘
                     pass │                               │        │
                          ▼                               ▼        ▼
                ┌────────────────────┐          budget_adjust / logistics_plan /
                │      finalize      │          research / prepare (bounded loop)
                └────────────────────┘
```

- **Domain services** (`planner/services/`) are independent of the graph and fully unit-tested: `parser`, `research`, `logistics`, `budget`, `review`, `revision`, `narrative`.
- **Tools** (`planner/tools/`) wrap the dataset and optional APIs (places, routes, hotels, prices, weather, transport) behind a typed protocol with provenance.
- **Observability** (`planner/observability/`) emits `AgentEvent`s to console, JSONL, and the Streamlit live trace; optional LangSmith tracing via `LANGSMITH_TRACING=true`.

More detail: [architecture](docs/architecture.md) · [playbook (runtime call sequence)](docs/playbook.md) · [research notes](docs/research.md) · [implementation plan](docs/implementationPlan.md).

## Project structure

```text
langgraph-travel-planner/
├── app/
│   └── streamlit_app.py         # Streamlit UI entry point
├── planner/
│   ├── __main__.py              # CLI entry: python -m planner
│   ├── config.py                # Settings (env vars, providers, limits)
│   ├── llm.py, llm_fake.py      # LLM factory + offline fake model
│   ├── graph/                   # state, nodes, graph wiring, runner
│   ├── services/                # parser, research, logistics, budget, review, revision, narrative
│   ├── tools/                   # places, routes, hotels, prices, weather, transport, geo
│   ├── schemas/                 # Pydantic models (request, places, logistics, budget, review, itinerary)
│   ├── data/                    # repository, build, quality, seed/*.json
│   ├── observability/           # events, metrics, sinks, tracer
│   └── ui/view.py               # view-model helpers for the Streamlit panels
├── scripts/                     # build_dataset.py, generate_seed_data.py
├── tests/                       # unit + integration tests (fake LLM, offline)
├── docs/                        # architecture, playbook, research, plan, screenshots
├── .github/workflows/ci.yml
├── pyproject.toml
└── .env.example
```

## Environment variables

See [`.env.example`](.env.example) for the full list. Main ones:

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `LLM_PROVIDER` | No | `groq` | Default provider for all roles (`groq`, `ollama`, `google`, `fake`) |
| `LLM_MODEL` | No | `openai/gpt-oss-120b` | Default model |
| `GROQ_API_KEY` | For live runs | — | Groq API key |
| `OLLAMA_API_KEY` | For live runs | — | Ollama Cloud key (review agent) |
| `LLM_PROVIDER_REVIEW` / `LLM_MODEL_REVIEW` | No | `ollama` / `nemotron-3-ultra` | Review-role override |
| `MAX_REVISIONS` | No | `3` | Hard cap on review-revise iterations |
| `BUDGET_BUFFER_PCT` | No | `0.10` | Budget tolerance |
| `ENABLE_WEATHER_API` | No | `true` | Live weather toggle (climate normals until enabled) |
| `LANGSMITH_TRACING` / `LANGSMITH_API_KEY` | No | off | Optional LangSmith traces |

## License

MIT — see [LICENSE](LICENSE).
