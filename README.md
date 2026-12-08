# Nimbus — a research agent for LLM observability experiments

A small multi-turn agent (Claude + 9 tools in a loop) instrumented via
OpenLLMetry, used to compare LLM observability products on the same
conversations, traces, metrics, and evaluations. It started as the
[observe-takehome](https://github.com/aditicha7/observe-takehome) agent.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # then add your ANTHROPIC_API_KEY
set -a; source .env; set +a
.venv/bin/python agent.py
```

## Files

- `agent.py` — the agent loop. A `Conversation` keeps the full message
  history (including tool calls and results) for one session, so follow-ups
  work. Each user turn sends messages + tool defs to Claude, executes any
  requested tool calls, feeds results back, and repeats until Claude gives a
  final answer (capped at 8 model calls per turn). Run `python agent.py` for
  an interactive chat (`/new` starts a fresh session), or
  `python agent.py "question"` for a single turn.
- `tools.py` — tool schemas and dispatch:
  - `calculator` (local, instant), `get_weather` (2 real calls to Open-Meteo),
    `wikipedia_lookup` (1 real call to Wikipedia).
  - `search_docs` / `read_doc` — retrieval over NewCo's internal docs in
    `docs/` (see `knowledge_base.py`). Some questions are deliberately not
    covered, to test whether the agent admits it doesn't know.
  - `save_note` / `list_notes` / `delete_note` — a persistent, per-user SQLite
    notes store (see `notes_store.py`). Notes survive across sessions.
  - `get_exchange_rate` — real ECB rates from Frankfurter, behind injected
    503s, timeouts, and slow responses, retried with exponential backoff (see
    `flaky_service.py`). Each attempt is its own span. Tune it with the
    `FLAKY_*` variables in `.env.example`.
- `load_generator.py` — runs 7 scripted multi-turn conversations (travel
  budgeting, policy Q&A, an on-call incident, cross-session note recall,
  currency errors, mixed research, and doc gaps). It resets the notes DB
  first unless you pass `--keep-notes`; `--only NAME ...` runs a subset.
- `.env.example` — copy to `.env` and fill in.
