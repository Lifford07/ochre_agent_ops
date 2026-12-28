"""Pydantic v2 request, response, catalog, and persistence schemas."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ProductSpec(BaseModel):
    """Verified product reality exposed to AI shopping agents."""

    sku: str
    title: str
    size: str
    price_gbp: int = Field(ge=0)
    paper_gsm: int = Field(gt=0)
    in_stock: bool
    shipping_regions: list[str]


class OrderRecord(BaseModel):
    """Order and fulfillment snapshot used during Tier 2 diagnosis."""

    order_id: str
    sku: str
    customer_email: str
    amount_gbp: int = Field(ge=0)
    stripe_webhook_verified: bool
    shipping_postcode: str
    supplier_name: str
    supplier_status: str


class TriageTicketRequest(BaseModel):
    """Inbound customer support ticket for triage."""

    ticket_id: str
    customer_message: str
    order_id: str | None = None
    requested_sku: str | None = None


class ApprovalDecisionRequest(BaseModel):
    """Human reviewer decision for a paused thread."""

    thread_id: str
    approve: bool
    reviewer_note: str = ""


class TriageResponse(BaseModel):
    """Stable API response returned by triage and approval endpoints."""

    thread_id: str
    ticket_id: str
    status: Literal["completed", "awaiting_human_approval"]
    category: str
    action_taken: str
    customer_reply: str
    pending_interrupt: dict[str, Any] | None = None
