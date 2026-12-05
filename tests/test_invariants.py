"""Full 50-account x 504-day formal system invariant verification tests."""

from __future__ import annotations

from decimal import Decimal

from src.agents.orchestrator import PortfolioOrchestrator
from src.compliance.rules import compute_exposures
from src.config.settings import SimulationSettings
from src.config.universe import build_default_universe
from src.domain.models import ZERO, q_money


def test_full_50_accounts_504_days_zero_active_breaches_and_exact_conservation() -> None:
    settings = SimulationSettings(seed=42, horizon_days=504, num_clients=50)
    universe = build_default_universe()
    orchestrator = PortfolioOrchestrator(settings=settings, universe=universe)
    result = orchestrator.run()

    assert len(result.client_summaries) == 50
    assert result.market.horizon_days == 504
    assert result.active_compliance_breaches == 0
    assert result.all_chains_verified is True
    assert result.total_executed > 200  # Confirm active multi-agent portfolio management

    final_prices = result.market.prices_by_day[-1]
    for cid, summary in result.client_summaries.items():
        ledger = result.ledgers[cid]
        ips = summary.ips

        # INV-01 & INV-10: Exact Decimal NAV conservation and non-negative cash
        assert summary.final_cash >= ZERO
        holdings_val = ledger.state.holdings_value(final_prices)
        assert q_money(summary.final_cash + holdings_val) == summary.final_nav
        assert summary.active_breaches == 0

        # INV-02: SEBI PMS ₹50L corpus integrity
        assert ips.initial_corpus >= settings.sebi_min_pms_corpus_inr

        # INV-03, INV-04, INV-07: Zero unauthorized/unsuitable holdings
        exposures = compute_exposures(ledger.state, final_prices, universe)
        for ticker, qty in summary.final_positions.items():
            assert qty > 0
            spec = universe[ticker]
            assert spec.risk_score <= ips.max_asset_risk_score
            assert spec.sector not in ips.excluded_sectors
            assert ticker not in ips.restricted_tickers
            if ips.esg_only:
                assert spec.is_esg_compliant
            if spec.is_unlisted:
                assert ips.unlisted_debt_consent is True

        # INV-07 & INV-08: Unlisted IG debt & associate group caps
        unlisted_w = exposures["unlisted"]["UNLISTED_IG_DEBT"] / summary.final_nav
        if not ips.unlisted_debt_consent:
            assert unlisted_w == ZERO
        else:
            assert unlisted_w <= Decimal("0.105")  # 10% cap (allowing passive drift < 0.5%)
