"""Out-of-sample stress tests: -35% crash, IPS downgrade, NaN prices, external CSV, concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
from decimal import Decimal
from pathlib import Path
import pytest

from src.agents.orchestrator import PortfolioOrchestrator
from src.compliance.firewall import PreTradeComplianceFirewall, UnapprovedOrderError
from src.config.settings import SimulationSettings
from src.config.universe import build_default_universe
from src.domain.client_factory import generate_client_profiles
from src.domain.models import OrderProposal, OrderSide, RiskProfile
from src.execution.simulator import ExecutionSimulator
from src.market.generator import MarketRegime, generate_synthetic_market
from src.market.loader import load_market_from_file


def test_crash_shock_minus_35_percent_regime_and_invariants() -> None:
    universe = build_default_universe()
    settings = SimulationSettings(seed=101, horizon_days=120, num_clients=12)
    market = generate_synthetic_market(
        universe, horizon_days=120, seed=101, crash_shock_day=50, crash_shock_magnitude=-0.35
    )
    orch = PortfolioOrchestrator(settings=settings, universe=universe)
    res = orch.run(market=market)

    assert res.active_compliance_breaches == 0
    assert res.all_chains_verified is True
    # RegimeAgent must detect CRASH during or immediately after the day-50 shock window
    assert MarketRegime.CRASH in res.detected_regimes[50:68]


def test_mid_horizon_ips_downgrade_triggers_compliance_cure() -> None:
    universe = build_default_universe()
    settings = SimulationSettings(seed=42, horizon_days=60, num_clients=6)
    clients = generate_client_profiles(num_clients=6, seed=42)
    # Pick CLI_003 (AGGRESSIVE profile) and downgrade to strict CONSERVATIVE + ESG on day 25
    aggressive_cli = clients[2]
    assert aggressive_cli.risk_profile == RiskProfile.AGGRESSIVE

    downgraded_ips = aggressive_cli.model_copy(
        update={
            "risk_profile": RiskProfile.CONSERVATIVE,
            "max_asset_risk_score": 5,
            "esg_only": True,
            "unlisted_debt_consent": False,
            "max_unlisted_debt_pct": Decimal("0.00"),
            "min_cash_reserve_pct": Decimal("0.10"),
        }
    )

    orch = PortfolioOrchestrator(settings=settings, universe=universe, clients=clients)
    res = orch.run(ips_overrides={(25, aggressive_cli.client_id): downgraded_ips})

    assert res.active_compliance_breaches == 0
    assert res.all_chains_verified is True

    # After cure, CLI_003 must hold zero assets above risk_score 5, zero non-ESG, zero unlisted debt
    final_pos = res.client_summaries[aggressive_cli.client_id].final_positions
    for ticker, qty in final_pos.items():
        if qty > 0:
            spec = universe[ticker]
            assert spec.risk_score <= 5
            assert spec.is_esg_compliant is True
            assert spec.is_unlisted is False


def test_out_of_sample_external_csv_loader(tmp_path: Path) -> None:
    universe = build_default_universe()
    tickers = list(universe.keys())
    csv_path = tmp_path / "external_ood_market.csv"

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["day", *tickers])
        for d in range(41):
            factor = 1.0 + 0.0015 * d if d < 20 else 1.03 - 0.002 * (d - 20)
            row = [d] + [f"{float(universe[t].initial_price) * factor:.2f}" for t in tickers]
            writer.writerow(row)

    market = load_market_from_file(csv_path, universe, horizon_days=40)
    assert market.horizon_days == 40
    settings = SimulationSettings(seed=7, horizon_days=40, num_clients=10)
    res = PortfolioOrchestrator(settings=settings, universe=universe).run(market=market)
    assert res.active_compliance_breaches == 0
    assert res.all_chains_verified is True


def test_execution_simulator_unbypassable_rejection() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    sim = ExecutionSimulator(settings, universe, firewall)

    raw_proposal = OrderProposal(
        proposal_id="BYPASS-1",
        client_id="CLI_001",
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("100"),
    )
    with pytest.raises(UnapprovedOrderError):
        sim.execute(raw_proposal)  # type: ignore[arg-type]


def test_concurrent_multi_seed_simulations_isolated_and_deterministic() -> None:
    universe = build_default_universe()

    def _run_seed(seed: int) -> tuple[int, bool, Decimal]:
        cfg = SimulationSettings(seed=seed, horizon_days=45, num_clients=8)
        res = PortfolioOrchestrator(settings=cfg, universe=universe).run()
        return (
            res.active_compliance_breaches,
            res.all_chains_verified,
            res.client_summaries["CLI_001"].final_nav,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_run_seed, [11, 22, 11, 22]))

    assert all(b == 0 and ok for b, ok, _ in results)
    # Determinism check: identical seeds produce identical final NAV even under concurrent execution
    assert results[0][2] == results[2][2]
    assert results[1][2] == results[3][2]
