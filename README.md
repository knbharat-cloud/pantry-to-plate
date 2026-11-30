# 🥕 Pantry-to-Plate

> A Google ADK multi-agent concierge that turns what's in your pantry into a weekly meal plan and
> a priced, aisle-grouped grocery list. It respects allergies, diet and budget, and remembers
> your preferences.

[![CI](https://github.com/knbharat-cloud/pantry-to-plate/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-Apache--2.0-green)

🎥 **Demo video:** _coming soon_ (`<link-to-demo-video>`)

## Problem

Planning a week of meals is tedious. You have to juggle allergies, diets, a budget, what's
already in the cupboard, and not eating the same thing twice. Generic chatbots make up recipes,
ignore constraints and forget your preferences the next time you talk to them.

## Solution

Pantry-to-Plate is a **multi-agent system** built with the
[Google Agent Development Kit (ADK)](https://google.github.io/adk-docs/):

- A **concierge** agent chats with you, saves your preferences in persistent `user:` state,
  manages your pantry, answers quick recipe questions and recalls past conversations.
- For full plans it hands off to a **sequential pipeline**. First a profile agent summarises
  your constraints. Then a **planner ↔ critic loop** drafts a plan, and deterministic tools check
  allergens, diet, dislikes, budget, calories and repeats. Finally a **grocery agent** subtracts
  your pantry and prices the shopping list.
- Every step uses typed tools over a synthetic recipe and price catalogue. Guardrail callbacks
  protect each step, and structured logs, metrics and OpenTelemetry traces make it fully
  observable.

## Track

**Concierge Agents**: a personal assistant that automates a recurring everyday chore.

## Architecture

```mermaid
flowchart TD
    U([User]) <--> G{{input guardrail}} <--> C["concierge (LlmAgent)<br/>prefs · pantry · search · load_memory"]
    C -- transfer --> P
    subgraph P["meal_plan_pipeline (SequentialAgent)"]
        PA[profile_agent] --> L
        subgraph L["plan_refinement_loop (LoopAgent ≤3)"]
            PL["planner_agent<br/>search · save_meal_plan"] --> CR["critic_agent<br/>evaluate_plan · approve_plan"]
            CR -- critique --> PL
        end
        L -- "approve_plan → escalate" --> GA["grocery_agent<br/>build_grocery_list · estimate_cost"]
    end
    GA --> O([Markdown plan + grocery list])
    C -. after_agent .-> M[(MemoryService)]
```

See **[docs/architecture.md](docs/architecture.md)** for the full design, including the memory
model, observability and guardrails.

## How it maps to the rubric

| Criterion | How Pantry-to-Plate addresses it |
|---|---|
| **Tool & Interface Design** | 11 typed tools with docstrings (`search_recipes`, `get_recipe`, `save_meal_plan`, `evaluate_plan`, `approve_plan`, `build_grocery_list`, `estimate_cost`, plus pantry and preference tools) plus ADK's `load_memory`. All of them return `{"status": "success" \| "error", ...}`. Allergen phrasing is normalised ("Peanuts" → `peanut`, "nuts" → `peanut` + `tree nut`). Three interfaces: `adk web`, a terminal CLI, and FastAPI on Cloud Run. |
| **Context & Memory** | Session state holds the working plan (`meal_plan`, `plan_evaluation`, `constraints`, `critique`). `user:` state holds preferences, pantry and recent meals, which carry across sessions. The coordinator's `after_agent` callback writes each conversation to the ADK `MemoryService`, which the `load_memory` tool can search. `SESSION_DB_URL` switches on `DatabaseSessionService` persistence. |
| **Orchestration & Logic** | The coordinator `LlmAgent` hands off to a `SequentialAgent`. Inside it is a generator–critic `LoopAgent` (max 3 rounds), which exits when the critic calls `approve_plan`. That tool escalates, but only once `evaluate_plan` has reported a valid plan. |
| **Observability & Tracing** | Callbacks on every agent, model and tool step write structured JSON logs (invocation and trace ids, latency, token usage, truncated tool I/O). In-process metrics are served at `/metrics` and via `/metrics` in the CLI. OpenTelemetry spans go to Cloud Trace when `ENABLE_CLOUD_TRACE=true`. |
| **Infrastructure & CI/CD** | `pyproject.toml`, a Makefile and a non-root Dockerfile. GitHub Actions CI runs ruff and offline pytest on Python 3.11/3.12, builds the Docker image, and runs the live eval only when its secret is set. Pushing a `v*` tag deploys to Cloud Run using Workload Identity Federation. Dependabot keeps dependencies current. |

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # then set GOOGLE_API_KEY (Google AI Studio)

adk web .                     # ADK dev UI with event/trace inspector; pick "pantry_to_plate"
python cli.py                 # interactive terminal session
```

CLI options:

```bash
python cli.py --prompt 'Plan 3 vegan dinners for 2 under $40'   # one-shot
python cli.py --user alice --session s-1234                      # resume a session
python cli.py --new-session                                      # fresh session, same user: prefs
# inside the chat:  /new  (new session)   /metrics  (counters & latencies)   /quit
```

By default sessions are kept **in memory**. To keep them across restarts, set
`SESSION_DB_URL=sqlite+aiosqlite:///./sessions.db`. The CLI and the server then switch to
ADK's `DatabaseSessionService`, so `user:` preferences survive a restart.

Using `make`? Run `make install`, `make web`, `make cli`, `make test` or `make eval`.

## Example prompts

- "Plan 5 dinners for 2 under $60, I'm allergic to peanuts."
- "I'm vegetarian and hate mushrooms. Remember that."
- "I just bought rice, eggs and spinach. Add them to my pantry."
- "What vegan dinners do you have?"
- "Make next week's plan, but don't repeat anything from last week."

## Guardrails

- **Input guardrail** (coordinator `before_model_callback`): blocks prompt-injection phrases,
  clearly harmful off-topic requests and inputs over 4,000 characters. It replies with a canned
  refusal and never calls the model.
- **Tool guardrail** (every agent's `before_tool_callback`): validates arguments (1–7 recipe
  ids, 1–12 servings, budget between \$0 and \$5000, search limit 1–30). It also limits each turn
  to **40 tool calls**, so a confused loop can't run away.
- **Tool-level validation**: the tools themselves reject unknown recipe ids and items, bad
  quantities and diets. `approve_plan` refuses any plan that `evaluate_plan` hasn't passed.

## Testing & Eval

```bash
make lint                     # ruff check .
make test                     # pytest -m "not live"  (offline, no API key, no ADK needed for most)
make eval                     # python -m tests.eval.run_eval  (live, needs GOOGLE_API_KEY)
```

| Suite | What it checks |
|---|---|
| `tests/test_tools.py`, `tests/test_planning.py` | Every tool: validation, allergen aliases, diet semantics, pantry subtraction, budget/allergen/duplicate blocking, loop escalation, past-meal cap. |
| `tests/test_callbacks.py` | Input and tool guardrails, the tool-call budget, metrics, latency and token tracking, JSON logs, the memory-save callback. |
| `tests/test_agent_structure.py` | The agent graph (types, order, `max_iterations=3`, tools, output keys, callbacks). Skipped if ADK isn't installed. |
| `tests/test_eval_scoring.py` | Golden scenario file validity and the eval scorer, offline. |
| `tests/eval/run_eval.py` | **Live** golden scenarios. Each one scores tool-trajectory recall, forbidden tools, required and forbidden text, and stored session state. Prints a table, writes `eval_report.json`, and exits non-zero below `--threshold` (default 0.8). |

In CI the live eval runs only on pushes to `main`, and only when the `GOOGLE_API_KEY` secret is
set. Without credentials, `run_eval` prints a skip message and exits 0.

## Deploy to Cloud Run

```bash
gcloud auth login && gcloud auth application-default login
PROJECT_ID=your-project REGION=us-central1 ./deploy/deploy.sh   # or: make deploy
```

The script enables the required APIs and runs `gcloud run deploy --source .`, with Vertex AI
Gemini and Cloud Trace switched on. The container serves `main.py`, which provides:

- the ADK API and web UI
- `GET /healthz` for liveness
- `GET /metrics` for in-process counters and latency averages

The service is **private by default** (`--no-allow-unauthenticated`). Set
`ALLOW_UNAUTHENTICATED=true` to make it public. You can also deploy with
`adk deploy cloud_run --trace_to_cloud ...`.

For automated deploys, push a `v*` tag. `.github/workflows/deploy.yml` authenticates with
Workload Identity Federation, using the `GCP_WIF_PROVIDER`, `GCP_SA_EMAIL` and `GCP_PROJECT_ID`
repository secrets.

To run the container locally:

```bash
make docker-build && make docker-run    # http://localhost:8080
```

## Project structure

```
pantry-to-plate/
├── pantry_to_plate/
│   ├── agent.py              # root_agent (concierge) + pipeline, loop and sub-agents
│   ├── prompts.py            # agent instructions
│   ├── callbacks.py          # guardrails composed with tracing callbacks
│   ├── observability.py      # JSON logging, metrics, OpenTelemetry setup
│   ├── tools/                # typed tools: profile, pantry, recipes, planning, grocery
│   └── data/                 # synthetic recipes.json, prices.json, default_pantry.json
├── tests/
│   ├── test_tools.py  test_planning.py  test_callbacks.py
│   ├── test_agent_structure.py  test_eval_scoring.py  test_eval_live.py
│   └── eval/                 # scenarios.json + run_eval.py (live)
├── scripts/                  # synthetic data generator, offline tool demo
├── docs/architecture.md
├── deploy/deploy.sh
├── .github/                  # CI, deploy workflow, dependabot
├── cli.py                    # terminal runner
├── main.py                   # FastAPI app (get_fast_api_app) + /healthz, /metrics
├── Dockerfile  Makefile  pyproject.toml
└── requirements.txt  requirements-dev.txt  .env.example
```

## Security note

- All recipes, prices and pantry data are **synthetic** and for demonstration only. They aren't
  nutritional or medical advice.
- No secrets are committed. API keys come from environment variables (`.env` is git-ignored).
  On Cloud Run the app reaches Vertex AI through the service's IAM identity, and CI uses Workload
  Identity Federation rather than long-lived keys.

## License

[Apache-2.0](LICENSE) © 2026 knbharat
