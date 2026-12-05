"""End-to-end FastAPI endpoint tests for overview, client drilldowns, and adversarial trade tester."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.server import app


def test_api_overview_clients_and_adversarial_firewall() -> None:
    with TestClient(app) as client:
        # 1. Dashboard root & health
        r_root = client.get("/")
        assert r_root.status_code == 200
        assert "Autonomous Portfolio Management System" in r_root.text

        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        h = r_health.json()
        assert h["num_clients"] == 50
        assert h["horizon_days"] == 504
        assert h["active_compliance_breaches"] == 0
        assert h["all_chains_verified"] is True

        # 2. Fleet overview
        r_ov = client.get("/api/overview")
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["metrics"]["active_compliance_breaches"] == 0
        assert len(ov["timeline"]["fleet_index"]) == 505

        # 3. 50-Client explorer & drilldown
        r_clients = client.get("/api/clients")
        assert r_clients.status_code == 200
        clients = r_clients.json()
        assert len(clients) == 50

        r_detail = client.get("/api/clients/CLI_001")
        assert r_detail.status_code == 200
        detail = r_detail.json()
        assert detail["chain_verified"] is True
        assert len(detail["blotter"]) > 0

        # 4. Adversarial trade tester: Conservative CLI_001 trying to buy high-risk SMALLCAP_MOMENTUM_EQ
        r_adv = client.post(
            "/api/firewall/test-trade",
            json={
                "client_id": "CLI_001",
                "ticker": "SMALLCAP_MOMENTUM_EQ",
                "side": "BUY",
                "quantity": 100,
            },
        )
        assert r_adv.status_code == 200
        adv = r_adv.json()
        assert adv["approved"] is False
        assert "INV-03_ASSET_RISK_SUITABILITY_CEILING" in adv["violated_rules"]
        assert adv["audit_entry"]["entry_type"] == "COMPLIANCE_REJECT"
        assert len(adv["audit_entry"]["entry_hash"]) == 64

        # 5. Adversarial corrupt negative price test -> INV-11 circuit breaker
        r_corrupt = client.post(
            "/api/firewall/test-trade",
            json={
                "client_id": "CLI_001",
                "ticker": "TCS_EQ",
                "side": "BUY",
                "quantity": 50,
                "custom_price": -10.0,
            },
        )
        assert r_corrupt.status_code == 200
        corrupt = r_corrupt.json()
        assert corrupt["approved"] is False
        assert "INV-11_DATA_SANITY_CIRCUIT_BREAKER" in corrupt["violated_rules"]
