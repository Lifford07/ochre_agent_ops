"""Verified Ochré UCP product catalog exposed through a FastMCP server.

The same functions are importable as plain Python callables so LangGraph nodes
and tests can call them without starting an MCP transport.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from fastmcp import FastMCP

CATALOG: dict[str, dict[str, Any]] = {
    "terracotta_arch_a2": {
        "sku": "terracotta_arch_a2",
        "title": "Terracotta Arch Print A2",
        "size": "A2",
        "price_gbp": 48,
        "paper_gsm": 310,
        "in_stock": True,
        "shipping_regions": ["UK", "IE", "DE", "CA", "US"],
    },
    "ochre_form_a1": {
        "sku": "ochre_form_a1",
        "title": "Ochré Form Print A1",
        "size": "A1",
        "price_gbp": 75,
        "paper_gsm": 310,
        "in_stock": True,
        "shipping_regions": ["UK", "IE", "DE", "CA", "US"],
    },
    "brutalist_study_a3": {
        "sku": "brutalist_study_a3",
        "title": "Brutalist Study Print A3",
        "size": "A3",
        "price_gbp": 34,
        "paper_gsm": 310,
        "in_stock": True,
        "shipping_regions": ["UK", "IE", "DE", "CA", "US"],
    },
    "monolith_edition_a0": {
        "sku": "monolith_edition_a0",
        "title": "Monolith Collector Edition A0",
        "size": "A0",
        "price_gbp": 120,
        "paper_gsm": 310,
        "in_stock": False,
        "shipping_regions": ["UK", "IE", "DE"],
    },
}

mcp = FastMCP("ochre_ucp_catalog")


@mcp.tool()
def list_ucp_catalog() -> list[dict[str, Any]]:
    """Return every verified Ochré product so shopping agents can ground answers."""

    return [deepcopy(product) for product in CATALOG.values()]


@mcp.tool()
def get_ucp_product(sku: str) -> dict[str, Any]:
    """Return exact verified specs for one SKU, or a sku_not_found error."""

    normalized = (sku or "").strip().lower()
    product = CATALOG.get(normalized)
    if product is None:
        return {
            "error": "sku_not_found",
            "available_skus": list(CATALOG.keys()),
        }
    return deepcopy(product)


@mcp.tool()
def check_shipping_eligibility(sku: str, country_code: str) -> dict[str, Any]:
    """Check verified stock status and shipping eligibility for an ISO country code."""

    normalized_sku = (sku or "").strip().lower()
    normalized_country = (country_code or "").strip().upper()
    product = CATALOG.get(normalized_sku)
    if product is None:
        return {
            "error": "sku_not_found",
            "available_skus": list(CATALOG.keys()),
        }

    in_stock = bool(product["in_stock"])
    ships_to_country = normalized_country in product["shipping_regions"]
    eligible = in_stock and ships_to_country

    if eligible:
        reason = "eligible"
    elif not in_stock and not ships_to_country:
        reason = "out_of_stock_and_shipping_region_unsupported"
    elif not in_stock:
        reason = "out_of_stock"
    else:
        reason = "shipping_region_unsupported"

    return {
        "sku": normalized_sku,
        "country_code": normalized_country,
        "in_stock": in_stock,
        "ships_to_country": ships_to_country,
        "eligible": eligible,
        "shipping_eligible": eligible,
        "reason": reason,
    }


if __name__ == "__main__":
    mcp.run()
