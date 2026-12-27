# Dubai AI Travel Planner

A multi-agent system that turns a natural-language Dubai trip request into a practical itinerary. LangGraph coordinates destination research, logistics, budget, and review. The design lives in `docs/`.

Phases 0–7 are in place: schemas, curated Dubai seed data, tools/transport, deterministic domain services, the LLM layer (Groq for orchestrator/research/logistics/budget; Ollama Cloud `nemotron-3-ultra` for review), the LangGraph orchestration with a parallel research/logistics fan-out, a bounded review-revise loop, and streamed agent events, and a Streamlit UI with a live agent trace. The default test suite uses a fake LLM and does not need an API key or network access.

## Requirements

- Python 3.11 or newer

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

For real LLM calls, set `GROQ_API_KEY` (parser/research/logistics/budget/narrative) and
`OLLAMA_API_KEY` (review via Ollama Cloud). Leave keys empty to keep using the fake provider in tests.
`ENABLE_WEATHER_API` can stay `true`; live weather arrives in Phase 8.

Optional on-demand parser evaluation (needs Groq + network):

```bash
LLM_PROVIDER=groq GROQ_API_KEY=... pytest -m network tests/integration/test_parser_eval.py
```

## Run

### Command line

```bash
python -m planner "Plan a 4-day trip to Dubai with a budget of AED 5,000 ..."
python -m planner --example --fake          # problem-statement example, offline fake LLM
python -m planner --demo --fake             # over-budget demo: BUD-001 → budget_adjust
python -m planner --example --fake --strict # 10-hour day cap → schedule revision
```

Agent events stream to stderr while the graph runs, and the final `FinalItinerary` is printed as JSON on stdout. Every run also writes `runs/<run_id>.jsonl` (disable with `--no-log`). Exit codes: 0 planned, 2 out of scope, 1 error.

Set `CHECKPOINTER=memory` to keep LangGraph checkpoints for step-through replay, and `LANGSMITH_TRACING=true` plus `LANGSMITH_API_KEY` to send traces to LangSmith.

### Streamlit

```bash
streamlit run app/streamlit_app.py
```

The page has five panels:

- **Input:** a free-text request, sample prompts (the example, the over-budget demo, and an out-of-scope request), and sidebar options for the offline fake LLM, strict review, live weather, and an optional start date.
- **Agent trace:** updates live while the graph runs. One status box per node execution shows its tool calls and outputs, the active agents are highlighted, and revisions are marked by iteration.
- **Itinerary:** day-by-day cards with time slots, travel legs (mode, duration, distance, cost), and provenance badges (verified, API, estimated).
- **Budget:** a budget gauge, a category chart, the verified/API/estimated share, the alternatives table with AED savings, and every line item.
- **Review:** issues grouped by iteration and rule ID, plus the revisions that were applied.

The fake LLM is on by default when an API key is missing. It recognizes the sample prompts and parses any other text as the example request. The live-weather toggle is wired through settings, but runs use climate normals until Phase 8 adds the Open-Meteo forecast.

### Curated dataset

Seed JSON lives in `planner/data/seed/`. Build the local SQLite database (no network required once seeds exist):

```bash
python scripts/generate_seed_data.py   # optional: refresh seeds from Overpass cache + curation
python scripts/build_dataset.py        # writes planner.db + travel_matrix after quality checks
```

Use `--skip-travel-matrix` for a faster smoke build without the route matrix.

Optional Overpass bootstrap (cached under `.cache/overpass/`):

```bash
python scripts/build_dataset.py --fetch-overpass --regenerate-seed
```

## Checks

```bash
ruff check .
ruff format --check .
mypy
pytest
```

CI runs these same commands on Python 3.11 and does not inject an LLM key.
