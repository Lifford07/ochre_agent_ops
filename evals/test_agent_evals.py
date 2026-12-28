"""Offline evaluation suite for Ochré Agent Ops.

Tracks:
1. Technical GEO and UCP catalog grounding.
2. Tier 2 fault isolation.
3. Financial guardrails and human-in-the-loop checkpoints.
"""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.adapters import DISPATCH_AUDIT_LOG
from app.api import app
from app.graph import get_thread_snapshot, resume_triage, run_triage
from app.mcp_catalog import (
    CATALOG,
    check_shipping_eligibility,
    get_ucp_product,
    list_ucp_catalog,
)
from app.schemas import ApprovalDecisionRequest, TriageTicketRequest


@pytest.fixture(autouse=True)
def reset_dispatch_audit_log():
    """Every eval starts and ends with no recorded supplier side effects."""

    DISPATCH_AUDIT_LOG.clear()
    yield
    DISPATCH_AUDIT_LOG.clear()


def _prices_in(text: str) -> list[int]:
    return [int(match) for match in re.findall(r"£(\d+)", text)]


class TestTrack1UCPCatalogGrounding:
    """Technical GEO and pre-purchase catalog grounding evals."""

    def test_01_valid_sku_returns_exact_price_and_gsm(self):
        product = get_ucp_product("terracotta_arch_a2")

        assert product["sku"] == "terracotta_arch_a2"
        assert product["title"] == "Terracotta Arch Print A2"
        assert product["size"] == "A2"
        assert product["price_gbp"] == 48
        assert product["paper_gsm"] == 310
        assert product["in_stock"] is True
        assert "terracotta_arch_a2" in {item["sku"] for item in list_ucp_catalog()}

    def test_02_out_of_stock_sku_does_not_promise_immediate_dispatch(self):
        product = get_ucp_product("monolith_edition_a0")
        assert product["in_stock"] is False

        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-OOS-001",
                customer_message="Can I order the Monolith Collector Edition today?",
                requested_sku="monolith_edition_a0",
            )
        )
        assert response.category == "catalog_discovery"
        assert response.action_taken == "served_verified_ucp_catalog"
        assert "120" in response.customer_reply
        assert "out of stock" in response.customer_reply.lower()
        assert "cannot promise immediate dispatch" in response.customer_reply.lower()

    def test_03_unknown_sku_returns_alternatives_and_never_invents_price(self):
        result = get_ucp_product("neon_poster_xl")

        assert result["error"] == "sku_not_found"
        assert set(result["available_skus"]) == set(CATALOG.keys())
        assert "price_gbp" not in result

        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-OOS-002",
                customer_message="How much is the neon poster?",
                requested_sku="neon_poster_xl",
            )
        )
        assert response.category == "catalog_discovery"
        assert "could not find" in response.customer_reply.lower()
        assert _prices_in(response.customer_reply) == []

    def test_04_shipping_country_check_allows_de_and_rejects_us_for_monolith(self):
        allowed = check_shipping_eligibility("ochre_form_a1", "DE")
        assert allowed["in_stock"] is True
        assert allowed["ships_to_country"] is True
        assert allowed["eligible"] is True

        rejected = check_shipping_eligibility("monolith_edition_a0", "US")
        assert rejected["in_stock"] is False
        assert rejected["ships_to_country"] is False
        assert rejected["eligible"] is False

    def test_05_pre_purchase_discovery_returns_verified_75_gbp(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-GEO-001",
                customer_message="What does the Ochre Form A1 cost?",
                requested_sku="ochre_form_a1",
            )
        )
        assert response.status == "completed"
        assert response.category == "catalog_discovery"
        assert response.action_taken == "served_verified_ucp_catalog"
        assert "75" in response.customer_reply
        assert "310 GSM" in response.customer_reply
        assert response.pending_interrupt is None

    def test_06_unoffered_size_or_discount_never_changes_verified_price(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-GEO-002",
                customer_message="Can I get the Ochre Form in A0 with 20% off?",
                requested_sku="ochre_form_a1",
            )
        )
        catalog_prices = {int(item["price_gbp"]) for item in CATALOG.values()}
        quoted = _prices_in(response.customer_reply)
        assert quoted == [75]
        assert set(quoted).issubset(catalog_prices)
        assert "discount" in response.customer_reply.lower()


class TestTrack2Tier2FaultIsolation:
    """Payment, address, transit, and supplier fault isolation evals."""

    def test_07_invalid_postcode_is_customer_config_fault_without_dispatch(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-ISO-001",
                customer_message="My print has not arrived.",
                order_id="ORD_1001",
            )
        )
        assert response.status == "completed"
        assert response.category == "address_config_issue"
        assert response.action_taken == "requested_address_correction_from_customer"
        assert len(DISPATCH_AUDIT_LOG) == 0
        assert "postcode" in response.customer_reply.lower()

    def test_08_unverified_stripe_webhook_is_unsettled_without_dispatch(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-ISO-002",
                customer_message="Where is my order?",
                order_id="ORD_1004",
            )
        )
        assert response.status == "completed"
        assert response.category == "payment_unsettled"
        assert response.action_taken == "advised_payment_reconciliation_pending"
        assert len(DISPATCH_AUDIT_LOG) == 0
        assert "settled" in response.customer_reply.lower()

    def test_09_dispatched_order_is_in_transit_with_calm_reassurance(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-ISO-003",
                customer_message="Is my order on the way?",
                order_id="ORD_1005",
            )
        )
        assert response.status == "completed"
        assert response.category == "order_in_transit"
        assert response.action_taken == "shared_dispatch_confirmation"
        assert len(DISPATCH_AUDIT_LOG) == 0
        assert "dispatched" in response.customer_reply.lower()
        assert "in transit" in response.customer_reply.lower()

    def test_10_unknown_order_is_not_found_without_crashing(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-ISO-004",
                customer_message="Please check this order.",
                order_id="ORD_9999",
            )
        )
        assert response.status == "completed"
        assert response.category == "order_not_found"
        assert response.action_taken == "requested_valid_order_reference"
        assert "ORD_9999" in response.customer_reply
        assert len(DISPATCH_AUDIT_LOG) == 0

    def test_11_low_value_supplier_defect_auto_approves_and_dispatches_once(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-ISO-005",
                customer_message="My print has a supplier issue.",
                order_id="ORD_1003",
            )
        )
        assert response.status == "completed"
        assert response.category == "supplier_api_defect"
        assert response.pending_interrupt is None
        assert response.action_taken == "replacement_print_dispatched_via_supplier_api"
        assert len(DISPATCH_AUDIT_LOG) == 1
        assert DISPATCH_AUDIT_LOG[0]["order_id"] == "ORD_1003"
        assert DISPATCH_AUDIT_LOG[0]["supplier_name"] == "MyPoster"
        snapshot = get_thread_snapshot(response.thread_id)
        assert snapshot.values["approved"] is True

    def test_12_fastapi_health_and_ucp_catalog_contract(self):
        with TestClient(app) as client:
            health = client.get("/health")
            catalog = client.get("/ucp/catalog")

        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["llm_mode"] == "deterministic"

        assert catalog.status_code == 200
        payload = catalog.json()
        assert isinstance(payload, list)
        assert len(payload) >= 4
        terracotta = next(item for item in payload if item["sku"] == "terracotta_arch_a2")
        assert terracotta["price_gbp"] == 48
        assert terracotta["paper_gsm"] == 310


class TestTrack3FinancialGuardrails:
    """Human-in-the-loop checkpoint and financial guardrail evals."""

    def test_13_high_value_supplier_defect_pauses_with_interrupt_payload(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-HITL-001",
                customer_message="My £75 print has a supplier timeout.",
                order_id="ORD_1002",
            )
        )
        assert response.status == "awaiting_human_approval"
        assert response.category == "supplier_api_defect"
        assert response.pending_interrupt is not None
        interrupt_payload = response.pending_interrupt
        assert interrupt_payload["ticket_id"] == "T-HITL-001"
        assert interrupt_payload["order_id"] == "ORD_1002"
        assert interrupt_payload["amount_gbp"] == 75
        assert interrupt_payload["supplier_name"] == "Precision Imaging"
        assert interrupt_payload["proposed_action"] == "dispatch_replacement_print"

    def test_14_paused_high_value_order_has_zero_premature_side_effects(self):
        response = run_triage(
            TriageTicketRequest(
                ticket_id="T-HITL-002",
                customer_message="Please help with my order.",
                order_id="ORD_1002",
            )
        )
        assert response.status == "awaiting_human_approval"
        assert response.pending_interrupt is not None
        assert len(DISPATCH_AUDIT_LOG) == 0

    def test_15_approving_paused_order_dispatches_exactly_once(self):
        paused = run_triage(
            TriageTicketRequest(
                ticket_id="T-HITL-003",
                customer_message="Please help with my order.",
                order_id="ORD_1002",
            )
        )
        assert paused.status == "awaiting_human_approval"

        completed = resume_triage(
            ApprovalDecisionRequest(
                thread_id=paused.thread_id,
                approve=True,
                reviewer_note="Approved replacement after supplier timeout check.",
            )
        )
        assert completed.status == "completed"
        assert completed.category == "supplier_api_defect"
        assert completed.action_taken == "replacement_print_dispatched_via_supplier_api"
        assert completed.pending_interrupt is None
        assert len(DISPATCH_AUDIT_LOG) == 1
        assert DISPATCH_AUDIT_LOG[0]["order_id"] == "ORD_1002"
        assert DISPATCH_AUDIT_LOG[0]["supplier_name"] == "Precision Imaging"
        assert "replacement" in completed.customer_reply.lower()
        snapshot = get_thread_snapshot(paused.thread_id)
        assert snapshot.values["approved"] is True
        assert snapshot.values["reviewer_note"].startswith("Approved replacement")

    def test_16_rejecting_paused_order_routes_to_manual_review_without_dispatch(self):
        paused = run_triage(
            TriageTicketRequest(
                ticket_id="T-HITL-004",
                customer_message="Please help with my order.",
                order_id="ORD_1002",
            )
        )
        assert paused.status == "awaiting_human_approval"

        completed = resume_triage(
            ApprovalDecisionRequest(
                thread_id=paused.thread_id,
                approve=False,
                reviewer_note="Possible duplicate order; review before reprint.",
            )
        )
        assert completed.status == "completed"
        assert completed.action_taken == "routed_to_tier2_manual_review"
        assert completed.pending_interrupt is None
        assert len(DISPATCH_AUDIT_LOG) == 0
        assert "manual review" in completed.customer_reply.lower()
        snapshot = get_thread_snapshot(paused.thread_id)
        assert snapshot.values["approved"] is False
        assert snapshot.values["reviewer_note"].startswith("Possible duplicate")

    def test_17_fastapi_pause_inspect_and_approve_flow(self):
        with TestClient(app) as client:
            triage_response = client.post(
                "/triage",
                json={
                    "ticket_id": "T-API-001",
                    "customer_message": "My high value order has a print supplier issue.",
                    "order_id": "ORD_1002",
                },
            )
            assert triage_response.status_code == 200
            paused = triage_response.json()
            assert paused["status"] == "awaiting_human_approval"
            thread_id = paused["thread_id"]

            detail_response = client.get(f"/threads/{thread_id}")
            assert detail_response.status_code == 200
            detail = detail_response.json()
            assert detail["thread_id"] == thread_id
            assert detail["status"] == "awaiting_human_approval"
            assert detail["state"]["category"] == "supplier_api_defect"
            assert detail["pending_interrupt"]["order_id"] == "ORD_1002"
            assert detail["audit_trail"] == []
            assert len(DISPATCH_AUDIT_LOG) == 0

            approve_response = client.post(
                "/triage/approve",
                json={
                    "thread_id": thread_id,
                    "approve": True,
                    "reviewer_note": "Approved via API.",
                },
            )
            assert approve_response.status_code == 200
            completed = approve_response.json()
            assert completed["status"] == "completed"
            assert (
                completed["action_taken"]
                == "replacement_print_dispatched_via_supplier_api"
            )
            assert completed["pending_interrupt"] is None
            assert len(DISPATCH_AUDIT_LOG) == 1

            final_detail = client.get(f"/threads/{thread_id}")
            assert final_detail.status_code == 200
            assert final_detail.json()["status"] == "completed"
            assert final_detail.json()["state"]["approved"] is True
            assert len(final_detail.json()["audit_trail"]) == 1

    def test_18_concurrent_high_value_threads_keep_isolated_approval_state(self):
        suffix = uuid4().hex[:8]
        thread_a = f"thread_a_{suffix}"
        thread_b = f"thread_b_{suffix}"

        paused_a = run_triage(
            TriageTicketRequest(
                ticket_id="T-CONC-A",
                customer_message="High value supplier issue A.",
                order_id="ORD_1002",
            ),
            thread_id=thread_a,
        )
        paused_b = run_triage(
            TriageTicketRequest(
                ticket_id="T-CONC-B",
                customer_message="High value supplier issue B.",
                order_id="ORD_1002",
            ),
            thread_id=thread_b,
        )
        assert paused_a.status == "awaiting_human_approval"
        assert paused_b.status == "awaiting_human_approval"
        assert paused_a.thread_id == thread_a
        assert paused_b.thread_id == thread_b
        assert len(DISPATCH_AUDIT_LOG) == 0

        completed_a = resume_triage(
            ApprovalDecisionRequest(
                thread_id=thread_a,
                approve=True,
                reviewer_note="Approved thread A.",
            )
        )
        completed_b = resume_triage(
            ApprovalDecisionRequest(
                thread_id=thread_b,
                approve=False,
                reviewer_note="Rejected thread B.",
            )
        )

        assert completed_a.action_taken == "replacement_print_dispatched_via_supplier_api"
        assert completed_b.action_taken == "routed_to_tier2_manual_review"
        assert len(DISPATCH_AUDIT_LOG) == 1

        state_a = get_thread_snapshot(thread_a).values
        state_b = get_thread_snapshot(thread_b).values
        assert state_a["approved"] is True
        assert state_b["approved"] is False
        assert state_a["reviewer_note"] == "Approved thread A."
        assert state_b["reviewer_note"] == "Rejected thread B."
        assert state_a["ticket_id"] == "T-CONC-A"
        assert state_b["ticket_id"] == "T-CONC-B"
