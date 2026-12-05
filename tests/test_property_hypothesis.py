"""Hypothesis property-based fuzzing across randomized IPS constraints, prices, and orders."""

from __future__ import annotations

from decimal import Decimal
from hypothesis import given, settings as hyp_settings, strategies as st

from src.compliance.firewall import PreTradeComplianceFirewall
from src.compliance.rules import compute_exposures
from src.config.settings import SimulationSettings
from src.config.universe import build_default_universe
from src.domain.ledger import AuditLedger
from src.domain.models import ClientIPS, OrderProposal, OrderSide, RiskProfile, q_money

UNIVERSE = build_default_universe()
TICKERS = sorted(UNIVERSE.keys())


@hyp_settings(max_examples=80, deadline=None)
@given(
    corpus_lakhs=st.integers(min_value=50, max_value=500),
    min_cash_bps=st.integers(min_value=200, max_value=1500),
    max_risk=st.integers(min_value=2, max_value=10),
    max_issuer_bps=st.integers(min_value=800, max_value=2000),
    max_sector_bps=st.integers(min_value=2000, max_value=4000),
    unlisted_consent=st.booleans(),
    esg_only=st.booleans(),
    price_mult=st.floats(min_value=0.6, max_value=1.4, allow_nan=False, allow_infinity=False),
    ticker_idx=st.integers(min_value=0, max_value=len(TICKERS) - 1),
    qty=st.integers(min_value=1, max_value=2500),
    side=st.sampled_from([OrderSide.BUY, OrderSide.SELL]),
)
def test_firewall_invariants_hold_under_randomized_fuzzing(
    corpus_lakhs: int,
    min_cash_bps: int,
    max_risk: int,
    max_issuer_bps: int,
    max_sector_bps: int,
    unlisted_consent: bool,
    esg_only: bool,
    price_mult: float,
    ticker_idx: int,
    qty: int,
    side: OrderSide,
) -> None:
    sim_settings = SimulationSettings()
    firewall = PreTradeComplianceFirewall(sim_settings, UNIVERSE)

    corpus = q_money(Decimal(corpus_lakhs) * Decimal("100000"))
    ips = ClientIPS(
        client_id="CLI_FUZZ",
        name="Fuzz Account",
        risk_profile=RiskProfile.MODERATE,
        initial_corpus=corpus,
        min_cash_reserve_pct=Decimal(min_cash_bps) / Decimal("10000"),
        max_asset_risk_score=max_risk,
        max_single_issuer_pct=Decimal(max_issuer_bps) / Decimal("10000"),
        max_sector_pct=Decimal(max_sector_bps) / Decimal("10000"),
        unlisted_debt_consent=unlisted_consent,
        max_unlisted_debt_pct=Decimal("0.10") if unlisted_consent else Decimal("0.00"),
        max_associate_group_pct=Decimal("0.25"),
        max_monthly_turnover_pct=Decimal("0.50"),
        esg_only=esg_only,
        target_volatility=0.12,
        risk_aversion=4.0,
    )

    prices = {
        t: q_money(spec.initial_price * Decimal(str(round(price_mult, 4))))
        for t, spec in UNIVERSE.items()
    }
    ledger = AuditLedger(ips.client_id, corpus)

    ticker = TICKERS[ticker_idx]
    proposal = OrderProposal(
        proposal_id="FUZZ-1",
        client_id=ips.client_id,
        day=1,
        ticker=ticker,
        side=side,
        quantity=Decimal(qty),
    )

    decision = firewall.evaluate_batch(
        ledger=ledger, ips=ips, proposals=[proposal], prices=prices
    )[0]

    # Hash chain must remain valid regardless of approval or rejection
    assert ledger.verify_chain() is True

    if decision.approved:
        assert decision.approved_order is not None
        assert firewall.verify_approved_order(decision.approved_order) is True
        # Since starting from 100% cash, any approved order must be a BUY satisfying ALL caps
        assert side == OrderSide.BUY
        spec = UNIVERSE[ticker]
        assert spec.risk_score <= ips.max_asset_risk_score
        if ips.esg_only:
            assert spec.is_esg_compliant
        if spec.is_unlisted:
            assert ips.unlisted_debt_consent is True

        # Check projected post-trade cash & caps
        post_cash = Decimal(decision.projected_metrics["post_cash"])
        min_req = Decimal(decision.projected_metrics["min_required_cash"])
        assert post_cash >= Decimal("0.00")
        assert post_cash >= min_req

        # Verify exposures via independent computation
        state_after = ledger.state.clone()
        state_after.cash = post_cash
        state_after.positions[ticker] = Decimal(qty)
        post_nav = state_after.nav(prices)
        exps = compute_exposures(state_after, prices, UNIVERSE)

        if not spec.is_sovereign:
            assert exps["issuer"][spec.issuer] / post_nav <= ips.max_single_issuer_pct
            assert exps["group"][spec.associate_group] / post_nav <= ips.max_associate_group_pct
        assert exps["sector"][spec.sector] / post_nav <= ips.max_sector_pct
        if spec.is_unlisted:
            assert exps["unlisted"]["UNLISTED_IG_DEBT"] / post_nav <= Decimal("0.10")
    else:
        assert decision.approved_order is None
        assert len(decision.violated_rules) >= 1


@hyp_settings(max_examples=60, deadline=None)
@given(
    price_mult=st.floats(min_value=0.75, max_value=1.35, allow_nan=False, allow_infinity=False),
    orders=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=len(TICKERS) - 1),
            st.sampled_from([OrderSide.BUY, OrderSide.SELL]),
            st.integers(min_value=1, max_value=400),
        ),
        min_size=2,
        max_size=6,
    ),
)
def test_firewall_multi_order_batch_with_existing_holdings(
    price_mult: float,
    orders: list[tuple[int, OrderSide, int]],
) -> None:
    """Fuzz mixed multi-order BUY/SELL batches against an already-invested portfolio."""
    from src.domain.models import TradeExecution

    sim_settings = SimulationSettings()
    firewall = PreTradeComplianceFirewall(sim_settings, UNIVERSE)
    corpus = Decimal("10000000.00")
    ips = ClientIPS(
        client_id="CLI_BATCH_FUZZ",
        name="Batch Fuzz Account",
        risk_profile=RiskProfile.MODERATE,
        initial_corpus=corpus,
        min_cash_reserve_pct=Decimal("0.05"),
        max_asset_risk_score=7,
        max_single_issuer_pct=Decimal("0.15"),
        max_sector_pct=Decimal("0.30"),
        unlisted_debt_consent=True,
        max_unlisted_debt_pct=Decimal("0.10"),
        max_associate_group_pct=Decimal("0.25"),
        max_monthly_turnover_pct=Decimal("0.60"),
        esg_only=False,
        target_volatility=0.12,
        risk_aversion=4.0,
    )
    init_prices = {t: spec.initial_price for t, spec in UNIVERSE.items()}
    ledger = AuditLedger(ips.client_id, corpus)

    # Seed two initial positions on day 0
    for idx, (tk, qty) in enumerate([("TCS_EQ", Decimal("250")), ("GSEC_10Y", Decimal("1000"))]):
        px = init_prices[tk]
        gross = q_money(qty * px)
        fee = q_money(gross * Decimal("0.001"))
        ledger.apply_execution(
            TradeExecution(
                execution_id=f"SEED-{idx}",
                approval_id=f"APP-SEED-{idx}",
                proposal_id=f"P-SEED-{idx}",
                client_id=ips.client_id,
                day=0,
                ticker=tk,
                side=OrderSide.BUY,
                requested_qty=qty,
                filled_qty=qty,
                exec_price=px,
                gross_notional=gross,
                signed_trade_notional=gross,
                fees=fee,
                cash_delta=-(gross + fee),
                status="FILLED",
            ),
            init_prices,
        )

    shocked_prices = {
        t: q_money(spec.initial_price * Decimal(str(round(price_mult, 4))))
        for t, spec in UNIVERSE.items()
    }
    proposals = [
        OrderProposal(
            proposal_id=f"BF-{i}",
            client_id=ips.client_id,
            day=5,
            ticker=TICKERS[t_idx],
            side=side,
            quantity=Decimal(q),
        )
        for i, (t_idx, side, q) in enumerate(orders)
    ]

    decisions = firewall.evaluate_batch(
        ledger=ledger,
        ips=ips,
        proposals=proposals,
        prices=shocked_prices,
        prev_prices=init_prices,
    )
    assert len(decisions) == len(proposals)
    assert ledger.verify_chain() is True

    # Verify SELLs were evaluated before BUYs and every approved BUY satisfied cash reserve
    seen_buy = False
    for d in decisions:
        if d.side == OrderSide.BUY:
            seen_buy = True
        else:
            assert not seen_buy, "SELL appeared after BUY in batch evaluation!"
        if d.approved and d.side == OrderSide.BUY:
            assert Decimal(d.projected_metrics["post_cash"]) >= Decimal(
                d.projected_metrics["min_required_cash"]
            )

