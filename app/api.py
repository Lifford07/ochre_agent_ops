"""FastAPI service for UCP catalog access and Tier 2 order triage."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException

from app.adapters import DISPATCH_AUDIT_LOG
from app.config import settings
from app.graph import (
    _extract_pending_interrupt,
    get_thread_snapshot,
    resume_triage,
    run_triage,
)
from app.mcp_catalog import list_ucp_catalog
from app.schemas import (
    ApprovalDecisionRequest,
    ProductSpec,
    TriageResponse,
    TriageTicketRequest,
)

app = FastAPI(
    title="Ochré Agent Ops",
    version="0.1.0",
    description="Verified UCP catalog grounding and Tier 2 order-triage guardrails.",
)


@app.get("/health")
def health() -> dict[str, str]:
    """Report service health and the active reply drafting mode."""

    return {
        "status": "ok",
        "llm_mode": settings.llm_mode,
        "app_env": settings.app_env,
    }


@app.get("/ucp/catalog", response_model=list[ProductSpec])
def ucp_catalog() -> list[dict[str, Any]]:
    """Return the verified Ochré UCP catalog."""

    return list_ucp_catalog()


@app.post("/triage", response_model=TriageResponse)
def triage(req: TriageTicketRequest) -> TriageResponse:
    """Run a support ticket until completion or a human approval checkpoint."""

    return run_triage(req)


@app.post("/triage/approve", response_model=TriageResponse)
def approve_triage(req: ApprovalDecisionRequest) -> TriageResponse:
    """Resume a paused thread with a human approval decision."""

    try:
        return resume_triage(req)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/threads/{thread_id}")
def thread_detail(thread_id: str) -> dict[str, Any]:
    """Return the persisted thread state and dispatch audit trail."""

    snapshot = get_thread_snapshot(thread_id)
    values = dict(getattr(snapshot, "values", {}) or {})
    if not values:
        raise HTTPException(status_code=404, detail="Thread not found")

    pending = _extract_pending_interrupt(snapshot)
    order_id = values.get("order_id")
    audit_trail = [
        dict(entry)
        for entry in DISPATCH_AUDIT_LOG
        if entry.get("order_id") == order_id
    ]

    return {
        "thread_id": thread_id,
        "ticket_id": values.get("ticket_id"),
        "status": "awaiting_human_approval" if pending else "completed",
        "state": values,
        "next": list(getattr(snapshot, "next", ()) or ()),
        "pending_interrupt": pending,
        "audit_trail": audit_trail,
    }
