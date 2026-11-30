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
  manages your pantry, answers quick recipe questions, recalls past conversations and places
  (synthetic) grocery orders, **only after you approve them** (human-in-the-loop).
- For full plans it hands off to a **sequential pipeline**. First a profile agent summarises
  your constraints. Then a **planner ↔ critic loop** drafts a plan, and deterministic tools check
  allergens, diet, dislikes, budget, calories and repeats. Next, **nutrition and savings analysts
  run in parallel**. Finally a **grocery agent** subtracts your pantry and prices the list.
- **Strategic model routing** matches each agent to a fast, balanced or smart Gemini tier and
  escalates the planner to the smart tier when the critic rejects a draft. Unavailable models
  fall back gracefully.
- Context stays small and relevant thanks to **events compaction, a sliding window and Gemini
  context caching**. Guardrails protect every step, **PII is scrubbed** from logs, traces and model
  input, and structured logs, metrics and OpenTelemetry traces make it fully observable.
- The cloud footprint is declared in **Terraform** and deployed by GitHub Actions using Workload
  Identity Federation.

## Track

**Concierge Agents**: a personal assistant that automates a recurring everyday chore.

## Architecture

```mermaid
flowchart TD
    U([User]) <--> G{{"input guardrail · PII scrub · sliding window"}} <--> C["concierge (balanced tier)<br/>prefs · pantry · search · memory"]
    C -- "place_grocery_order" --> H{{"Human approval<br/>(adk_request_confirmation)"}}
    C -- transfer --> P
    subgraph P["meal_plan_pipeline (SequentialAgent)"]
        PA["profile_agent (fast)"] --> L
        subgraph L["plan_refinement_loop (LoopAgent ≤3)"]
            PL["planner_agent<br/>balanced → smart on retry"] --> CR["critic_agent (fast)<br/>evaluate_plan · approve_plan"]
            CR -- critique --> PL
        end
        L -- "approve_plan → escalate" --> I
        subgraph I["plan_insights (ParallelAgent)"]
            N["nutrition_agent (fast)"]
            S["savings_agent (fast)"]
        end
        I --> GA["grocery_agent (fast)<br/>build_grocery_list · estimate_cost"]
    end
    GA --> O([Markdown plan + grocery list])
    C -. after_agent .-> M[(MemoryService)]
    APP[["App: events compaction + context cache"]] -.- C
```

See **[docs/architecture.md](docs/architecture.md)** for the full design, including the memory
model, observability and guardrails.

## How it maps to the rubric

| Criterion | How Pantry-to-Plate addresses it |
|---|---|
| **Tool & Interface Design** | 15 typed tools with docstrings (`search_recipes`, `get_recipe`, `save_meal_plan`, `evaluate_plan`, `approve_plan`, `build_grocery_list`, `estimate_cost`, `nutrition_report`, `find_cheaper_swaps`, `place_grocery_order`, `list_orders`, plus pantry and preference tools) plus ADK's `preload_memory` / `load_memory`. All of them return `{"status": "success" \| "error", ...}` with actionable error messages. Allergen phrasing is normalised ("Peanuts" → `peanut`, "nuts" → `peanut` + `tree nut`). Three interfaces: `adk web`, a terminal CLI with approval prompts, and FastAPI on Cloud Run. |
| **Context & Memory** | Session state holds the working plan; `user:` state holds preferences, pantry, recent meals and orders across sessions. Long-term memory: the coordinator's async `after_agent` callback saves each conversation to the ADK `MemoryService`, `preload_memory` recalls relevant past conversations every turn and `load_memory` searches on demand. Context-window management ([context.py](pantry_to_plate/context.py)): ADK **events compaction** (summaries by the fast model every 4 turns, plus a token-threshold trigger), a **sliding window** that never splits function-call pairs, and **Gemini context caching** of the static prompt prefix. `SESSION_DB_URL` switches on `DatabaseSessionService` persistence. |
| **Orchestration & Logic** | Coordinator → `SequentialAgent` → generator–critic `LoopAgent` (exits when `approve_plan` escalates, which it only does after `evaluate_plan` passes) → `ParallelAgent` (nutrition ∥ savings) → grocery agent. **Strategic model routing** ([routing.py](pantry_to_plate/routing.py)): fast / balanced / smart tiers per agent, dynamic escalation of the planner after a critic rejection or for highly constrained profiles, HTTP retry with backoff, and an `on_model_error` fallback to the balanced tier. **Human-in-the-loop**: `place_grocery_order` always needs approval (`require_confirmation=True`), and removing a saved allergy needs approval through a dynamic confirmation policy. |
| **Observability & Tracing** | Callbacks on every agent, model and tool step write structured JSON logs (invocation and trace ids, latency, token usage, routing decisions, truncated tool I/O). In-process metrics are served at `/metrics` and in the CLI. OpenTelemetry spans go to Cloud Trace when `ENABLE_CLOUD_TRACE=true`. **PII redaction** ([pii.py](pantry_to_plate/pii.py)) scrubs emails, phone numbers, Luhn-valid card numbers, SSNs, IPs, street addresses and API keys/tokens from logs, from the text sent to Gemini, and from exported spans (redacting span exporter; ADK message-content capture in spans is switched off). |
| **Infrastructure & CI/CD** | **Terraform IaC** ([deploy/terraform](deploy/terraform)): APIs, Artifact Registry, least-privilege runtime service account, Cloud Run v2 service with health probes, IAM invokers and GitHub OIDC Workload Identity Federation, with dev/prod tfvars. GitHub Actions CI runs ruff, offline pytest on Python 3.11/3.12, `terraform fmt`/`validate`, a Docker build and the live eval when its secret is set. Pushing a `v*` tag builds the image and runs `terraform apply`, then a smoke test, using WIF (no long-lived keys). Non-root Dockerfile, Makefile, Dependabot. |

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
python cli.py --prompt '...' --auto-approve                      # approve HITL requests (default: reject)
# inside the chat:  /new  (new session)   /metrics  (counters & latencies)   /quit
```

When an action needs your approval (placing an order, removing a saved allergy), the CLI shows
the pending tool call and asks `Approve? [y/N]`. The ADK web UI shows the same request as an
`adk_request_confirmation` event.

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
- "Order the groceries for Saturday." (asks for your approval first)

## Guardrails

- **Input guardrail** (coordinator `before_model_callback`): blocks prompt-injection phrases,
  clearly harmful off-topic requests and inputs over 4,000 characters. It replies with a canned
  refusal and never calls the model.
- **Tool guardrail** (every agent's `before_tool_callback`): validates arguments (1–7 recipe
  ids, 1–12 servings, budget between \$0 and \$5000, search limit 1–30). It also limits each turn
  to **40 tool calls**, so a confused loop can't run away.
- **Tool-level validation**: the tools themselves reject unknown recipe ids and items, bad
  quantities and diets. `approve_plan` refuses any plan that `evaluate_plan` hasn't passed.
- **Human-in-the-loop**: ordering groceries always pauses for approval, and so does removing a
  saved allergy. Without approval the tool never runs.
- **PII scrubbing**: personal data in user messages is masked before it reaches the model, and it
  is never written to logs or traces.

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
| `tests/test_routing.py`, `tests/test_context.py` | Model tiers and env overrides, planner escalation, fallback classification; sliding-window safety (never starts on an orphaned function response), compaction/cache toggles. |
| `tests/test_order_insights.py` | HITL ordering (needs an approved plan, records orders), the allergy-removal confirmation policy, nutrition report, constraint-respecting cheaper swaps. |
| `tests/test_pii.py` | Redaction of each PII type, no false positives on meal-planning text, request scrubbing without mutating session history, redacting span exporter. |
| `tests/test_agent_structure.py` | The App (compaction, caching), the agent graph (Sequential, Loop with `max_iterations=3`, Parallel), HITL tool wiring, model tiers and callbacks. Skipped if ADK isn't installed. |
| `tests/test_eval_scoring.py` | Golden scenario file validity and the eval scorer, offline. |
| `tests/eval/run_eval.py` | **Live** golden scenarios. Each one scores tool-trajectory recall, forbidden tools, required and forbidden text, and stored session state. Prints a table, writes `eval_report.json`, and exits non-zero below `--threshold` (default 0.8). |

In CI the live eval runs only on pushes to `main`, and only when the `GOOGLE_API_KEY` secret is
set. Without credentials, `run_eval` prints a skip message and exits 0.

## Deploy to Cloud Run

**Recommended: Terraform** (see [docs/deployment.md](docs/deployment.md) and
[deploy/terraform/README.md](deploy/terraform/README.md)):

```bash
cd deploy/terraform
terraform init
terraform apply -var-file=envs/dev.tfvars -var project_id=your-project
```

**Quick start: one script**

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
Workload Identity Federation (`GCP_WIF_PROVIDER`, `GCP_SA_EMAIL`, `GCP_PROJECT_ID` and
`TF_STATE_BUCKET` repository secrets; Terraform outputs the values), builds the image with Cloud
Build, runs `terraform apply` and smoke-tests `/healthz`.

To run the container locally:

```bash
make docker-build && make docker-run    # http://localhost:8080
```

## Project structure

```
pantry-to-plate/
├── pantry_to_plate/
│   ├── agent.py              # App + root_agent (concierge), pipeline, loop, parallel insights
│   ├── prompts.py            # agent instructions
│   ├── routing.py            # model tiers, dynamic escalation, retry + fallback
│   ├── context.py            # events compaction, sliding window, context caching
│   ├── callbacks.py          # guardrails + context hygiene + routing, composed with tracing
│   ├── observability.py      # JSON logging, metrics, OpenTelemetry setup
│   ├── pii.py                # PII redaction for logs, model input and spans
│   ├── tools/                # typed tools: profile, pantry, recipes, planning, grocery,
│   │                         #   insights, order (HITL)
│   └── data/                 # synthetic recipes.json, prices.json, default_pantry.json
├── tests/
│   ├── test_tools.py  test_planning.py  test_callbacks.py  test_pii.py
│   ├── test_routing.py  test_context.py  test_order_insights.py
│   ├── test_agent_structure.py  test_eval_scoring.py  test_eval_live.py
│   └── eval/                 # scenarios.json + run_eval.py (live)
├── scripts/                  # synthetic data generator, offline tool demo
├── docs/                     # architecture.md, deployment.md
├── deploy/
│   ├── terraform/            # IaC: Cloud Run, IAM, Artifact Registry, WIF (+ dev/prod tfvars)
│   └── deploy.sh             # quick-start alternative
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
