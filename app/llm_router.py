"""Customer-reply drafting with grounded deterministic and optional live modes."""

from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from app.config import settings
from app.mcp_catalog import CATALOG

SYSTEM_PROMPT = (
    "You are Ochré Store's customer support assistant. Write a short, calm, "
    "plain-language customer update using ONLY the verified catalog or order "
    "state supplied in the JSON context. Never invent, estimate, or alter "
    "prices, discounts, sizes, paper weights, stock status, dispatch status, "
    "tracking numbers, or delivery dates. If the customer asks for a discount "
    "or an unlisted size, politely say it is not available and quote only the "
    "verified catalog facts. Do not claim a replacement was dispatched unless "
    "action_taken is replacement_print_dispatched_via_supplier_api."
)


def _money(amount: int) -> str:
    return f"£{amount}"


def _catalog_product_reply(product: dict[str, Any]) -> str:
    title = product["title"]
    size = product["size"]
    price = _money(int(product["price_gbp"]))
    gsm = int(product["paper_gsm"])
    regions = ", ".join(product["shipping_regions"])

    if product["in_stock"]:
        return (
            f"The {title} ({size}) is {price}, printed on {gsm} GSM museum cotton "
            f"rag, and is in stock. It ships to: {regions}. We can only confirm "
            "the size, paper, and price shown in our verified catalog, and we do "
            "not have unlisted discounts or sizes available."
        )

    return (
        f"The {title} ({size}) is {price}, printed on {gsm} GSM museum cotton "
        f"rag. It is currently out of stock, so we cannot promise immediate "
        f"dispatch. It ships to: {regions}."
    )


def _deterministic_draft(context: dict[str, Any]) -> str:
    category = str(context.get("category") or "")
    catalog_payload = context.get("catalog_payload")

    if category == "catalog_discovery":
        if isinstance(catalog_payload, dict):
            if catalog_payload.get("error") == "sku_not_found":
                available = ", ".join(catalog_payload.get("available_skus", []))
                return (
                    "We could not find that exact product in our verified catalog, "
                    f"so we cannot quote a price or size for it. Available SKUs: {available}."
                )
            if "sku" in catalog_payload and "price_gbp" in catalog_payload:
                return _catalog_product_reply(catalog_payload)
            products = catalog_payload.get("products")
            if isinstance(products, list):
                summaries = []
                for item in products:
                    if not isinstance(item, dict):
                        continue
                    stock = "in stock" if item.get("in_stock") else "out of stock"
                    summaries.append(
                        f"{item.get('title')} ({item.get('size')}) at "
                        f"{_money(int(item.get('price_gbp', 0)))} — {stock}"
                    )
                if summaries:
                    return (
                        "Here are the verified products in our catalog: "
                        + "; ".join(summaries)
                        + "."
                    )

        summaries = [
            f"{item['title']} ({item['size']}) at {_money(int(item['price_gbp']))}"
            for item in CATALOG.values()
        ]
        return "Here are the verified products in our catalog: " + "; ".join(summaries) + "."

    order_id = context.get("order_id") or "that order"
    if category == "order_not_found":
        return (
            f"We could not find order {order_id} in our verified records. Please "
            "check the order reference and reply with the correct one so we can help."
        )

    if category == "payment_unsettled":
        return (
            f"Order {order_id} is not yet confirmed as settled in our payment "
            "records, so we have not sent a replacement to print. We are checking "
            "the payment reconciliation and will update you as soon as it is resolved."
        )

    if category == "order_in_transit":
        supplier = context.get("supplier_name") or "our print partner"
        return (
            f"Order {order_id} has been dispatched by {supplier} and is in transit. "
            "No replacement is needed right now. If it does not arrive as expected, "
            "reply to this message and we will help."
        )

    if category == "address_config_issue":
        supplier = context.get("supplier_name") or "our print partner"
        return (
            f"Order {order_id} could not be processed by {supplier} because the "
            "delivery postcode was not accepted. This is an address detail issue, "
            "not a print defect. Please reply with the corrected delivery postcode."
        )

    if category == "supplier_api_defect":
        supplier = context.get("supplier_name") or "our print partner"
        action_taken = str(context.get("action_taken") or "")
        amount = context.get("amount_gbp")
        if action_taken == "replacement_print_dispatched_via_supplier_api":
            price_text = f" ({_money(int(amount))})" if isinstance(amount, int) else ""
            return (
                f"We confirmed a print supplier fault on order {order_id}{price_text} "
                f"and have dispatched a replacement through {supplier}. No further "
                "action is needed from you."
            )
        if context.get("approved") is False:
            price_text = f" of {_money(int(amount))}" if isinstance(amount, int) else ""
            return (
                f"We confirmed a print supplier fault on order {order_id}. Because "
                f"the order value is{price_text}, it needs a short manual review by "
                "our team before we dispatch a replacement. We will update you once "
                "that review is complete."
            )
        return (
            f"We confirmed a print supplier fault on order {order_id} with {supplier}. "
            "This is under review and no replacement has been dispatched yet."
        )

    return (
        "Thank you for contacting Ochré Store. We have reviewed the verified "
        "catalog and order details supplied and will help with the next step."
    )


def _live_draft(context: dict[str, Any]) -> str:
    client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url)
    completion = client.chat.completions.create(
        model=settings.llm_model,
        temperature=0,
        max_tokens=350,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Draft the customer reply from this verified JSON context:\n"
                    + json.dumps(context, ensure_ascii=False, default=str)
                ),
            },
        ],
    )
    content = completion.choices[0].message.content
    return (content or "").strip()


def draft_customer_response(context: dict[str, Any]) -> str:
    """Draft a customer update that stays strictly within verified data."""

    if settings.llm_mode == "live" and settings.llm_api_key:
        try:
            reply = _live_draft(context)
            if reply:
                return reply
        except Exception:
            # A live provider outage must never block a grounded support reply.
            return _deterministic_draft(context)
    return _deterministic_draft(context)
