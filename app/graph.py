"""LangGraph Tier 2 order-triage state machine with human approval checkpoints."""

from __future__ import annotations

import unicodedata
from typing import Any, Literal, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.adapters import dispatch_replacement_print, fetch_order_state
from app.config import settings
from app.llm_router import draft_customer_response
from app.mcp_catalog import (
    CATALOG,
    get_ucp_product,
    list_ucp_catalog,
)
from app.schemas import ApprovalDecisionRequest, TriageResponse, TriageTicketRequest


class TriageState(TypedDict, total=False):
    """Persisted state for a single support ticket thread."""

    ticket_id: str
    customer_message: str
    order_id: str | None
    requested_sku: str | None
    amount_gbp: int
    stripe_settled: bool
    supplier_name: str
    supplier_status: str
    catalog_payload: dict[str, Any] | None
    category: Literal[
        "catalog_discovery",
        "order_not_found",
        "payment_unsettled",
        "order_in_transit",
        "address_config_issue",
        "supplier_api_defect",
    ]
    approved: bool | None
    reviewer_note: str
    action_taken: str
    customer_reply: str


def _normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _match_catalog_sku(message: str) -> str | None:
    """Find a verified SKU from an explicit SKU or a distinctive product phrase."""

    normalized = _normalize_text(message)
    for sku in CATALOG:
        if sku in normalized:
            return sku

    for sku, product in CATALOG.items():
        title = _normalize_text(str(product["title"]))
        size = _normalize_text(str(product["size"]))
        title_without_size = title.replace(f" {size}", "").strip()
        if title in normalized or title_without_size in normalized:
            return sku

    keyword_map: tuple[tuple[tuple[str, ...], str], ...] = (
        (("terracotta",), "terracotta_arch_a2"),
        (("terracotta", "arch"), "terracotta_arch_a2"),
        (("ochre", "form"), "ochre_form_a1"),
        (("ochre form",), "ochre_form_a1"),
        (("brutalist",), "brutalist_study_a3"),
        (("monolith",), "monolith_edition_a0"),
        (("collector",), "monolith_edition_a0"),
    )
    for words, sku in keyword_map:
        if all(word in normalized for word in words):
            return sku
    return None


def _empty_operational_fields() -> dict[str, Any]:
    return {
        "amount_gbp": 0,
        "stripe_settled": False,
        "supplier_name": "",
        "supplier_status": "",
        "catalog_payload": None,
        "approved": None,
        "reviewer_note": "",
        "action_taken": "",
        "customer_reply": "",
    }


def ingest_and_diagnose_node(state: TriageState) -> dict[str, Any]:
    """Route the ticket to catalog discovery or isolate the order fault."""

    order_id = (state.get("order_id") or "").strip()

    if not order_id:
        requested_sku = (state.get("requested_sku") or "").strip()
        if requested_sku:
            catalog_payload = get_ucp_product(requested_sku)
        else:
            matched_sku = _match_catalog_sku(state.get("customer_message", ""))
            if matched_sku:
                catalog_payload = get_ucp_product(matched_sku)
            else:
                catalog_payload = {"products": list_ucp_catalog()}

        return {
            **_empty_operational_fields(),
            "catalog_payload": catalog_payload,
            "category": "catalog_discovery",
            "action_taken": "served_verified_ucp_catalog",
        }

    order = fetch_order_state(order_id)
    if order is None:
        return {
            **_empty_operational_fields(),
            "order_id": order_id,
            "category": "order_not_found",
            "action_taken": "requested_valid_order_reference",
        }

    operational = {
        "amount_gbp": order.amount_gbp,
        "stripe_settled": order.stripe_webhook_verified,
        "supplier_name": order.supplier_name,
        "supplier_status": order.supplier_status,
        "catalog_payload": None,
        "approved": None,
        "reviewer_note": "",
        "customer_reply": "",
    }

    if not order.stripe_webhook_verified:
        return {
            **operational,
            "category": "payment_unsettled",
            "action_taken": "advised_payment_reconciliation_pending",
        }

    if order.supplier_status == "dispatched":
        return {
            **operational,
            "category": "order_in_transit",
            "action_taken": "shared_dispatch_confirmation",
        }

    if order.supplier_status == "invalid_postcode":
        return {
            **operational,
            "category": "address_config_issue",
            "action_taken": "requested_address_correction_from_customer",
        }

    if order.supplier_status in ("supplier_timeout", "print_queue_error"):
        return {
            **operational,
            "category": "supplier_api_defect",
            "action_taken": "diagnosed_supplier_api_defect",
        }

    # An unrecognised supplier state is treated as a defect and still passes
    # through the financial guardrail rather than silently dispatching.
    return {
        **operational,
        "category": "supplier_api_defect",
        "action_taken": "diagnosed_supplier_api_defect",
    }


def financial_guardrail_node(state: TriageState) -> dict[str, Any]:
    """Pause above-threshold replacements for explicit human approval."""

    amount_gbp = int(state.get("amount_gbp", 0))
    if amount_gbp > settings.approval_threshold_gbp:
        review = interrupt(
            {
                "ticket_id": state.get("ticket_id", ""),
                "order_id": state.get("order_id"),
                "amount_gbp": amount_gbp,
                "supplier_name": state.get("supplier_name", ""),
                "proposed_action": "dispatch_replacement_print",
            }
        )
        if isinstance(review, dict):
            approve = review.get("approve") is True
            reviewer_note = str(review.get("reviewer_note", "") or "")
        else:
            approve = False
            reviewer_note = ""

        if approve:
            return {
                "approved": True,
                "reviewer_note": reviewer_note,
            }
        return {
            "approved": False,
            "reviewer_note": reviewer_note,
            "action_taken": "routed_to_tier2_manual_review",
        }

    return {"approved": True}


def execute_fulfillment_node(state: TriageState) -> dict[str, Any]:
    """Dispatch a replacement only after the guardrail has approved it."""

    if state.get("approved") is not True:
        return {}

    order_id = state.get("order_id")
    if order_id:
        dispatch_replacement_print(order_id, state.get("supplier_name", ""))
    return {"action_taken": "replacement_print_dispatched_via_supplier_api"}


def compose_reply_node(state: TriageState) -> dict[str, Any]:
    """Draft the customer-facing update from verified state only."""

    return {"customer_reply": draft_customer_response(dict(state))}


def _route_after_diagnose(state: TriageState) -> str:
    if state.get("category") == "supplier_api_defect":
        return "financial_guardrail"
    return "compose_reply"


def _route_after_guardrail(state: TriageState) -> str:
    if state.get("approved") is True:
        return "execute_fulfillment"
    return "compose_reply"


def _build_graph() -> StateGraph:
    builder = StateGraph(TriageState)
    builder.add_node("ingest_and_diagnose", ingest_and_diagnose_node)
    builder.add_node("financial_guardrail", financial_guardrail_node)
    builder.add_node("execute_fulfillment", execute_fulfillment_node)
    builder.add_node("compose_reply", compose_reply_node)

    builder.add_edge(START, "ingest_and_diagnose")
    builder.add_conditional_edges(
        "ingest_and_diagnose",
        _route_after_diagnose,
        {
            "financial_guardrail": "financial_guardrail",
            "compose_reply": "compose_reply",
        },
    )
    builder.add_conditional_edges(
        "financial_guardrail",
        _route_after_guardrail,
        {
            "execute_fulfillment": "execute_fulfillment",
            "compose_reply": "compose_reply",
        },
    )
    builder.add_edge("execute_fulfillment", "compose_reply")
    builder.add_edge("compose_reply", END)
    return builder


checkpointer = InMemorySaver()
ochre_ops_graph = _build_graph().compile(checkpointer=checkpointer)
graph = ochre_ops_graph


def _thread_config(thread_id: str) -> dict[str, dict[str, str]]:
    return {"configurable": {"thread_id": thread_id}}


def _extract_pending_interrupt(snapshot: Any) -> dict[str, Any] | None:
    interrupts = list(getattr(snapshot, "interrupts", ()) or ())
    if not interrupts:
        for task in getattr(snapshot, "tasks", ()) or ():
            interrupts.extend(list(getattr(task, "interrupts", ()) or ()))
    if not interrupts:
        return None

    value = getattr(interrupts[0], "value", interrupts[0])
    if isinstance(value, dict):
        return value
    return {"value": value}


def _response_from_snapshot(
    thread_id: str,
    snapshot: Any,
    fallback_ticket_id: str = "",
) -> TriageResponse:
    values = dict(getattr(snapshot, "values", {}) or {})
    pending = _extract_pending_interrupt(snapshot)
    status: Literal["completed", "awaiting_human_approval"] = (
        "awaiting_human_approval" if pending is not None else "completed"
    )
    action_taken = str(values.get("action_taken") or "")
    if pending is not None and not action_taken:
        action_taken = "awaiting_human_approval"

    return TriageResponse(
        thread_id=thread_id,
        ticket_id=str(values.get("ticket_id") or fallback_ticket_id),
        status=status,
        category=str(values.get("category") or ""),
        action_taken=action_taken,
        customer_reply=str(values.get("customer_reply") or ""),
        pending_interrupt=pending,
    )


def run_triage(
    req: TriageTicketRequest,
    thread_id: str | None = None,
) -> TriageResponse:
    """Run a new ticket until completion or an approval checkpoint."""

    active_thread_id = thread_id or f"thread_{uuid4().hex}"
    config = _thread_config(active_thread_id)
    initial_state: TriageState = {
        "ticket_id": req.ticket_id,
        "customer_message": req.customer_message,
        "order_id": req.order_id,
        "requested_sku": req.requested_sku,
        "amount_gbp": 0,
        "stripe_settled": False,
        "supplier_name": "",
        "supplier_status": "",
        "catalog_payload": None,
        "approved": None,
        "reviewer_note": "",
        "action_taken": "",
        "customer_reply": "",
    }
    ochre_ops_graph.invoke(initial_state, config=config)
    snapshot = ochre_ops_graph.get_state(config)
    return _response_from_snapshot(active_thread_id, snapshot, req.ticket_id)


def resume_triage(req: ApprovalDecisionRequest) -> TriageResponse:
    """Resume a paused thread with a human approval or rejection decision."""

    config = _thread_config(req.thread_id)
    snapshot = ochre_ops_graph.get_state(config)
    if not getattr(snapshot, "values", None):
        raise ValueError(f"Unknown thread_id: {req.thread_id}")
    if _extract_pending_interrupt(snapshot) is None:
        raise ValueError(f"Thread {req.thread_id} is not awaiting human approval")

    ochre_ops_graph.invoke(
        Command(
            resume={
                "approve": req.approve,
                "reviewer_note": req.reviewer_note,
            }
        ),
        config=config,
    )
    final_snapshot = ochre_ops_graph.get_state(config)
    return _response_from_snapshot(
        req.thread_id,
        final_snapshot,
        str((getattr(snapshot, "values", {}) or {}).get("ticket_id", "")),
    )


def get_thread_snapshot(thread_id: str) -> Any:
    """Return the persisted LangGraph snapshot for observability endpoints."""

    return ochre_ops_graph.get_state(_thread_config(thread_id))
