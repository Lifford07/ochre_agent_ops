"""Deterministic mock payment and print-fulfillment adapters.

These adapters stand in for Upstash Redis / Stripe state and the MyPoster and
Precision Imaging supplier APIs. They run fully offline and keep an in-memory
dispatch audit log so tests can prove no premature side effects occurred.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.schemas import OrderRecord

MOCK_ORDERS: dict[str, OrderRecord] = {
    "ORD_1001": OrderRecord(
        order_id="ORD_1001",
        sku="brutalist_study_a3",
        customer_email="customer1001@example.com",
        amount_gbp=34,
        stripe_webhook_verified=True,
        shipping_postcode="SW1A 1AA",
        supplier_name="MyPoster",
        supplier_status="invalid_postcode",
    ),
    "ORD_1002": OrderRecord(
        order_id="ORD_1002",
        sku="ochre_form_a1",
        customer_email="customer1002@example.com",
        amount_gbp=75,
        stripe_webhook_verified=True,
        shipping_postcode="M1 1AE",
        supplier_name="Precision Imaging",
        supplier_status="supplier_timeout",
    ),
    "ORD_1003": OrderRecord(
        order_id="ORD_1003",
        sku="brutalist_study_a3",
        customer_email="customer1003@example.com",
        amount_gbp=34,
        stripe_webhook_verified=True,
        shipping_postcode="B1 1BB",
        supplier_name="MyPoster",
        supplier_status="print_queue_error",
    ),
    "ORD_1004": OrderRecord(
        order_id="ORD_1004",
        sku="terracotta_arch_a2",
        customer_email="customer1004@example.com",
        amount_gbp=48,
        stripe_webhook_verified=False,
        shipping_postcode="EH1 1YZ",
        supplier_name="MyPoster",
        supplier_status="pending_payment",
    ),
    "ORD_1005": OrderRecord(
        order_id="ORD_1005",
        sku="terracotta_arch_a2",
        customer_email="customer1005@example.com",
        amount_gbp=48,
        stripe_webhook_verified=True,
        shipping_postcode="BT1 1AA",
        supplier_name="Precision Imaging",
        supplier_status="dispatched",
    ),
}

DISPATCH_AUDIT_LOG: list[dict[str, Any]] = []


def fetch_order_state(order_id: str) -> OrderRecord | None:
    """Return the persisted order snapshot, or None when the order is unknown."""

    order = MOCK_ORDERS.get((order_id or "").strip())
    return order.model_copy(deep=True) if order is not None else None


def dispatch_replacement_print(order_id: str, supplier_name: str) -> dict[str, Any]:
    """Record and confirm a replacement print dispatch against a supplier API."""

    dispatch_id = f"DSP-{uuid4().hex[:10].upper()}"
    audit_entry = {
        "dispatch_id": dispatch_id,
        "order_id": order_id,
        "supplier_name": supplier_name,
        "status": "dispatched",
        "replacement": True,
    }
    DISPATCH_AUDIT_LOG.append(audit_entry)
    return {
        **audit_entry,
        "confirmation": (
            f"Replacement print for {order_id} dispatched to {supplier_name}."
        ),
    }
