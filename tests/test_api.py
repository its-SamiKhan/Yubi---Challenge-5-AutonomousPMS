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
        assert any(a["ticker"] == "CASH_INR" for a in detail["allocations"])
        total_alloc = sum(a["current_pct"] for a in detail["allocations"])
        assert 99.5 <= total_alloc <= 100.5

        # 4. Verify all 5 Live Adversarial Stress Tester presets:
        # 4a. Risk Ceiling Breach (Conservative buying risk_score=9)
        r_risk = client.post(
            "/api/firewall/test-trade",
            json={"client_id": "CLI_001", "ticker": "SMALLCAP_MOMENTUM_EQ", "side": "BUY", "quantity": 200},
        )
        assert r_risk.status_code == 200
        adv_risk = r_risk.json()
        assert adv_risk["approved"] is False
        assert "INV-03_ASSET_RISK_SUITABILITY_CEILING" in adv_risk["violated_rules"]
        assert adv_risk["audit_entry"]["entry_type"] == "COMPLIANCE_REJECT"
        assert len(adv_risk["audit_entry"]["entry_hash"]) == 64

        # 4b. Unlisted Debt without Consent
        no_consent_cli = next(c["client_id"] for c in clients if not c["unlisted_consent"])
        r_unl = client.post(
            "/api/firewall/test-trade",
            json={"client_id": no_consent_cli, "ticker": "YUBI_UNLISTED_IG1", "side": "BUY", "quantity": 50},
        )
        assert r_unl.status_code == 200 and r_unl.json()["approved"] is False
        assert "INV-07_SEBI_UNLISTED_IG_DEBT_CAP" in r_unl.json()["violated_rules"]

        # 4c. Non-ESG Violation
        esg_cli = next(c["client_id"] for c in clients if c["esg_only"])
        r_esg = client.post(
            "/api/firewall/test-trade",
            json={"client_id": esg_cli, "ticker": "ITC_EQ", "side": "BUY", "quantity": 500},
        )
        assert r_esg.status_code == 200 and r_esg.json()["approved"] is False
        assert "INV-04_PROHIBITED_AND_ESG_EXCLUSION" in r_esg.json()["violated_rules"]

        # 4d. Overdraw Cash Reserve
        r_cash = client.post(
            "/api/firewall/test-trade",
            json={"client_id": "CLI_001", "ticker": "GSEC_10Y", "side": "BUY", "quantity": 500000},
        )
        assert r_cash.status_code == 200 and r_cash.json()["approved"] is False
        assert "INV-01_CASH_RESERVE_AND_NO_LEVERAGE" in r_cash.json()["violated_rules"]

        # 4e. Corrupt Negative Price Circuit Breaker
        r_corrupt = client.post(
            "/api/firewall/test-trade",
            json={"client_id": "CLI_001", "ticker": "TCS_EQ", "side": "BUY", "quantity": 50, "custom_price": -5.0},
        )
        assert r_corrupt.status_code == 200 and r_corrupt.json()["approved"] is False
        assert "INV-11_DATA_SANITY_CIRCUIT_BREAKER" in r_corrupt.json()["violated_rules"]
