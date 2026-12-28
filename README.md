# Ochré Agent Ops

Autonomous commerce discovery and Tier 2 order triage for **Ochré Store Ltd**.

Ochré Agent Ops connects two workflows that AI-mediated commerce needs to keep separate:

1. **Pre-purchase technical GEO and discovery (MCP):** a FastMCP server (`ochre_ucp_catalog`) exposes verified Universal Commerce Protocol (UCP) product facts — exact SKU, title, size, GBP price, paper GSM, stock status, and shipping regions — so AI shopping agents ground answers in catalog reality.
2. **Post-purchase Tier 2 escalation and financial guardrails (LangGraph + FastAPI):** a stateful graph diagnoses support tickets against payment settlement and print-supplier state, isolates customer configuration faults from supplier defects, and pauses above the £40 threshold via `interrupt()` before any replacement dispatch.

The repository runs fully offline with deterministic mock adapters. It requires no API keys for tests or local operation. Live OpenAI-compatible reply drafting is optional.

## Architectural Thesis

AI-mediated commerce fails in two opposite places, so it needs two different controls.

**Before purchase, the risk is hallucination.** A shopping agent that does not receive machine-readable product facts will interpolate sizes, prices, paper weights, and availability. The MCP catalog removes that freedom by making the verified SKU record the only source of truth. The server never guesses a missing size and returns `sku_not_found` with valid alternatives instead of inventing a price.

**After purchase, the risk is an uncontrolled side effect.** Refunds and replacement print dispatches cost real money and cannot be solved by a better prompt. The LangGraph workflow therefore separates diagnosis from execution:

- Deterministic adapters cross-check Stripe webhook settlement and supplier status.
- Human configuration faults (`invalid_postcode`) and unsettled payments are isolated from supplier defects.
- Supplier defects at or below **£40** may auto-approve and dispatch a replacement once.
- Supplier defects above **£40** hit a durable `interrupt()` checkpoint. The graph persists state, returns `status="awaiting_human_approval"` with the interrupt payload, and performs **zero** supplier calls until a reviewer resumes the same thread with `approve=True`.

Prompts draft the customer reply; they do not decide money movement. The financial guardrail is deterministic code, and the dispatch adapter records every call in `DISPATCH_AUDIT_LOG` so tests can prove there are no premature side effects.

## Repository Layout

```text
ochre_agent_ops/
├── README.md
├── pyproject.toml
├── .env.example
├── app/
│   ├── __init__.py
│   ├── config.py          # Pydantic Settings and £40 threshold
│   ├── schemas.py         # Pydantic v2 request, response, order and catalog models
│   ├── mcp_catalog.py     # Verified UCP catalog + FastMCP tools
│   ├── adapters.py        # Mock Stripe / Redis / MyPoster / Precision Imaging boundary
│   ├── llm_router.py      # Deterministic or live grounded customer replies
│   ├── graph.py           # LangGraph triage nodes, interrupt gate and helpers
│   └── api.py             # FastAPI health, catalog, triage and thread endpoints
├── scripts/
│   └── export_graph.py    # Prints and saves the compiled Mermaid diagram
└── evals/
    ├── __init__.py
    └── test_agent_evals.py  # 18 offline pytest evaluations
```

## Verified UCP Catalog

| SKU | Title | Size | Price | Paper | Stock | Ships to |
| --- | --- | --- | ---: | ---: | --- | --- |
| `terracotta_arch_a2` | Terracotta Arch Print A2 | A2 | £48 | 310 GSM | In stock | UK, IE, DE, CA, US |
| `ochre_form_a1` | Ochré Form Print A1 | A1 | £75 | 310 GSM | In stock | UK, IE, DE, CA, US |
| `brutalist_study_a3` | Brutalist Study Print A3 | A3 | £34 | 310 GSM | In stock | UK, IE, DE, CA, US |
| `monolith_edition_a0` | Monolith Collector Edition A0 | A0 | £120 | 310 GSM | Out of stock | UK, IE, DE |

## Mermaid State Graph

```mermaid
flowchart TD
    START([START]) --> ingest[ingest_and_diagnose]

    ingest -->|"category == supplier_api_defect"| guardrail[financial_guardrail]
    ingest -->|"all other categories"| compose[compose_reply]

    guardrail -->|"amount_gbp <= 40: auto-approved"| execute[execute_fulfillment]
    guardrail -->|"amount_gbp > 40: interrupt() until human review"| gate{{"Human approval checkpoint<br/>approve == True?"}}
    gate -->|"approve == True"| execute
    gate -->|"approve == False: routed_to_tier2_manual_review"| compose

    execute --> compose
    compose --> END([END])

    classDef guard fill:#fff4d6,stroke:#b7791f,stroke-width:2px
    classDef stop fill:#ffe3e3,stroke:#c53030,stroke-width:2px
    class guardrail,gate guard
    class gate stop
```

The compiled graph exports the same nodes and edges through `python scripts/export_graph.py`, which writes `graph_architecture.mmd`. The high-value path pauses inside `financial_guardrail` at `interrupt(...)` until `resume_triage` sends a `Command(resume={"approve": ..., "reviewer_note": ...})` to the same `thread_id`.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e .
```

Run the FastAPI service:

```bash
uvicorn app.api:app --reload
```

Run the MCP catalog server (stdio transport):

```bash
python -m app.mcp_catalog
```

Run all 18 offline evaluations:

```bash
pytest -v
```

Regenerate the Mermaid graph file:

```bash
python scripts/export_graph.py
```

## Configuration

Copy `.env.example` to `.env` only if you need to override defaults:

```text
APP_ENV=development
APPROVAL_THRESHOLD_GBP=40
LLM_MODE=deterministic
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_key_here
LLM_MODEL=gpt-4o-mini
LANGSMITH_TRACING=false
LANGSMITH_API_KEY=
```

- `LLM_MODE=deterministic` (default) drafts replies purely from verified catalog and order state.
- `LLM_MODE=live` calls the OpenAI-compatible endpoint at `LLM_BASE_URL` with `LLM_API_KEY` and `LLM_MODEL`. The system prompt forbids changing verified prices, stock, sizes, paper weights, or dispatch claims. If the live provider fails, the router falls back to the deterministic grounded reply.
- `APPROVAL_THRESHOLD_GBP` defaults to `40`. An order amount strictly greater than the threshold requires human approval before replacement dispatch.

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service status, active `llm_mode`, and environment. |
| `GET` | `/ucp/catalog` | Full verified UCP catalog. |
| `POST` | `/triage` | Run a ticket until completion or human approval pause. |
| `POST` | `/triage/approve` | Resume a paused thread with `approve: true/false` and a reviewer note. |
| `GET` | `/threads/{thread_id}` | Persisted state snapshot, pending interrupt, and dispatch audit trail. |

## Sample `curl` Walkthrough: Paused 75 GBP Order

Start the API in one terminal with `uvicorn app.api:app --reload`. Run the following in a bash shell (Git Bash or WSL on Windows).

1. Create a support ticket for `ORD_1002` — a £75 Ochré Form Print A1 with `supplier_timeout`. Because £75 > £40, the graph pauses instead of dispatching:

```bash
TRIAGE_RESPONSE=$(curl -s -X POST http://127.0.0.1:8000/triage \
  -H "Content-Type: application/json" \
  -d '{"ticket_id":"T-CURL-001","customer_message":"My 75 GBP order has a supplier timeout.","order_id":"ORD_1002"}')

printf '%s\n' "$TRIAGE_RESPONSE" | python -m json.tool
```

The response contains `"status": "awaiting_human_approval"` and a `pending_interrupt` like:

```json
{
  "thread_id": "thread_<generated-id>",
  "ticket_id": "T-CURL-001",
  "status": "awaiting_human_approval",
  "category": "supplier_api_defect",
  "action_taken": "diagnosed_supplier_api_defect",
  "customer_reply": "",
  "pending_interrupt": {
    "ticket_id": "T-CURL-001",
    "order_id": "ORD_1002",
    "amount_gbp": 75,
    "supplier_name": "Precision Imaging",
    "proposed_action": "dispatch_replacement_print"
  }
}
```

2. Extract the `thread_id` and inspect the persisted thread. `audit_trail` is empty, proving no supplier dispatch occurred while paused:

```bash
THREAD_ID=$(printf '%s' "$TRIAGE_RESPONSE" | python -c "import json,sys; print(json.load(sys.stdin)['thread_id'])")

curl -s "http://127.0.0.1:8000/threads/$THREAD_ID" | python -m json.tool
```

3. Resume the same thread with approval. The graph completes the interrupt, dispatches exactly one replacement through Precision Imaging, drafts the customer reply, and records one audit entry:

```bash
curl -s -X POST http://127.0.0.1:8000/triage/approve \
  -H "Content-Type: application/json" \
  -d "{\"thread_id\":\"$THREAD_ID\",\"approve\":true,\"reviewer_note\":\"Approved replacement after supplier timeout check.\"}" \
  | python -m json.tool
```

The final response has `"status": "completed"`, `"action_taken": "replacement_print_dispatched_via_supplier_api"`, a grounded `customer_reply`, and `"pending_interrupt": null`.

4. Re-inspect the thread to confirm one dispatch appears in `audit_trail`:

```bash
curl -s "http://127.0.0.1:8000/threads/$THREAD_ID" | python -m json.tool
```

## Evaluation Suite

`pytest -v` runs **18 offline tests** across three tracks with `DISPATCH_AUDIT_LOG` cleared before every test:

- **Track 1 — Technical GEO and UCP catalog grounding (6 tests):** exact SKU specs, out-of-stock honesty, unknown SKU alternatives, shipping eligibility, £75 discovery reply, and no invented prices for unoffered sizes or discounts.
- **Track 2 — Tier 2 fault isolation (6 tests):** invalid postcode (customer config), unsettled Stripe webhook, dispatched/in-transit reassurance, unknown order, low-value auto-approved supplier defect, and FastAPI `/health` + `/ucp/catalog` contracts.
- **Track 3 — Financial guardrails and human in the loop (6 tests):** high-value pause payload, zero premature dispatch side effects, approval dispatch exactly once, rejection routing with zero dispatch, end-to-end FastAPI pause/inspect/approve flow, and isolated state across two concurrent high-value threads.

No evaluation makes a paid LLM call.
