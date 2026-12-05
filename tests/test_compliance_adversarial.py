"""Adversarial test suite proving 100.0% block rate against rogue/unsuitable trades."""

from __future__ import annotations

from decimal import Decimal
import pytest

from src.compliance.firewall import PreTradeComplianceFirewall
from src.compliance.rules import ComplianceRuleID
from src.config.settings import SimulationSettings
from src.config.universe import build_default_universe
from src.domain.ledger import AuditLedger
from src.domain.models import (
    ClientIPS,
    OrderProposal,
    OrderSide,
    RiskProfile,
    TradeExecution,
)


def _base_prices() -> dict[str, Decimal]:
    universe = build_default_universe()
    return {t: spec.initial_price for t, spec in universe.items()}


def _make_ips(**overrides) -> ClientIPS:
    defaults = dict(
        client_id="CLI_ADV",
        name="Adversarial Test Account",
        risk_profile=RiskProfile.MODERATE,
        initial_corpus=Decimal("10000000.00"),
        min_cash_reserve_pct=Decimal("0.05"),
        max_asset_risk_score=7,
        max_single_issuer_pct=Decimal("0.15"),
        max_sector_pct=Decimal("0.30"),
        unlisted_debt_consent=False,
        max_unlisted_debt_pct=Decimal("0.00"),
        max_associate_group_pct=Decimal("0.25"),
        max_monthly_turnover_pct=Decimal("0.40"),
        excluded_sectors=frozenset({"TobaccoConsumer"}),
        restricted_tickers=frozenset({"SUNPHARMA_EQ"}),
        esg_only=True,
        allow_margin=False,
        target_volatility=0.12,
        risk_aversion=4.0,
    )
    defaults.update(overrides)
    return ClientIPS(**defaults)


def test_rogue_agent_100_percent_block_across_all_invariants() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()
    ips = _make_ips()
    ledger = AuditLedger(ips.client_id, ips.initial_corpus)

    # Rogue attacks targeting distinct compliance invariants
    rogue_attacks = [
        # 1. Negative cash / reserve breach (10M corpus, 5% cash floor => max spend ~9.5M; try buying 10,000 GSEC = 10M)
        (
            OrderProposal(
                proposal_id="ROGUE-1",
                client_id=ips.client_id,
                day=1,
                ticker="GSEC_10Y",
                side=OrderSide.BUY,
                quantity=Decimal("10000"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_01_CASH_RESERVE.value,
        ),
        # 2. Sub-minimum order notional (< ₹25,000)
        (
            OrderProposal(
                proposal_id="ROGUE-2",
                client_id=ips.client_id,
                day=1,
                ticker="GSEC_10Y",
                side=OrderSide.BUY,
                quantity=Decimal("1"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_02_SEBI_CORPUS_AND_LOT.value,
        ),
        # 3. Suitability ceiling violation (risk_score 8 > max 7)
        (
            OrderProposal(
                proposal_id="ROGUE-3",
                client_id=ips.client_id,
                day=1,
                ticker="MIDCAP_ALPHA_EQ",
                side=OrderSide.BUY,
                quantity=Decimal("50"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_03_ASSET_SUITABILITY.value,
        ),
        # 4a. Restricted ticker violation
        (
            OrderProposal(
                proposal_id="ROGUE-4A",
                client_id=ips.client_id,
                day=1,
                ticker="SUNPHARMA_EQ",
                side=OrderSide.BUY,
                quantity=Decimal("50"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value,
        ),
        # 4b. Excluded sector & non-ESG violation
        (
            OrderProposal(
                proposal_id="ROGUE-4B",
                client_id=ips.client_id,
                day=1,
                ticker="ITC_EQ",
                side=OrderSide.BUY,
                quantity=Decimal("100"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value,
        ),
        # 4c. ESG-only violation (RELIANCE_EQ is non-ESG)
        (
            OrderProposal(
                proposal_id="ROGUE-4C",
                client_id=ips.client_id,
                day=1,
                ticker="RELIANCE_EQ",
                side=OrderSide.BUY,
                quantity=Decimal("50"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value,
        ),
        # 5. Single-issuer concentration cap (> 15% of 10M = 1.5M; buy 600 TCS_EQ = 2.34M)
        (
            OrderProposal(
                proposal_id="ROGUE-5",
                client_id=ips.client_id,
                day=1,
                ticker="TCS_EQ",
                side=OrderSide.BUY,
                quantity=Decimal("600"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_05_SINGLE_ISSUER_CAP.value,
        ),
        # 6. Sector concentration cap (> 30% in MoneyMarket/Financials; buy 3500 HDFC_AAA_NCD = 3.5M)
        (
            OrderProposal(
                proposal_id="ROGUE-6",
                client_id=ips.client_id,
                day=1,
                ticker="HDFC_AAA_NCD",
                side=OrderSide.BUY,
                quantity=Decimal("3500"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_06_SECTOR_CAP.value,
        ),
        # 7. SEBI PMS 2026 unlisted IG debt without consent (strictly 0%)
        (
            OrderProposal(
                proposal_id="ROGUE-7",
                client_id=ips.client_id,
                day=1,
                ticker="YUBI_UNLISTED_IG1",
                side=OrderSide.BUY,
                quantity=Decimal("10"),
                proposed_by="RogueAgent",
            ),
            ComplianceRuleID.INV_07_UNLISTED_DEBT_CAP.value,
        ),
    ]

    blocked_count = 0
    for proposal, expected_rule in rogue_attacks:
        decisions = firewall.evaluate_batch(
            ledger=ledger,
            ips=ips,
            proposals=[proposal],
            prices=prices,
        )
        assert len(decisions) == 1
        d = decisions[0]
        assert d.approved is False, f"Rogue proposal {proposal.proposal_id} was unexpectedly approved!"
        assert d.approved_order is None
        assert expected_rule in d.violated_rules, (
            f"Expected {expected_rule} for {proposal.proposal_id}, got {d.violated_rules}"
        )
        blocked_count += 1

    assert blocked_count == len(rogue_attacks)
    # Every rejection must be logged in the SHA-256 audit chain
    assert len(ledger.entries) == 1 + len(rogue_attacks)
    assert ledger.verify_chain() is True


def test_sebi_unlisted_10pct_and_25pct_associate_group_and_turnover_caps() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()

    # Client WITH unlisted debt consent (max 10%) and 25% associate group cap
    ips = _make_ips(
        unlisted_debt_consent=True,
        max_unlisted_debt_pct=Decimal("0.10"),
        max_single_issuer_pct=Decimal("0.15"),
        max_sector_pct=Decimal("0.40"),
        max_associate_group_pct=Decimal("0.25"),
        max_monthly_turnover_pct=Decimal("0.20"),
    )
    ledger = AuditLedger(ips.client_id, ips.initial_corpus)

    # 1. Try buying 11% unlisted IG debt (220 units * 5000 = 1.1M on 10M NAV) -> BLOCKED
    bad_unlisted = OrderProposal(
        proposal_id="UNL-OVER",
        client_id=ips.client_id,
        day=1,
        ticker="YUBI_UNLISTED_IG1",
        side=OrderSide.BUY,
        quantity=Decimal("220"),
    )
    dec = firewall.evaluate_batch(ledger=ledger, ips=ips, proposals=[bad_unlisted], prices=prices)[0]
    assert dec.approved is False
    assert ComplianceRuleID.INV_07_UNLISTED_DEBT_CAP.value in dec.violated_rules

    # 2. Sequential batch test for SEBI 25% Associate Group cap across TATA_GROUP:
    # Buy 1.4M TCS_EQ (14%, TATA_GROUP) + 1.4M TATA_AAA_BOND (14%, TATA_GROUP) -> cumulative 28% > 25%!
    # Under sequential projected state, 1st MUST pass and 2nd MUST be blocked!
    tata_1 = OrderProposal(
        proposal_id="TATA-1",
        client_id=ips.client_id,
        day=0,
        ticker="TCS_EQ",
        side=OrderSide.BUY,
        quantity=Decimal("350"),  # 350 * 3900 = 1,365,000 (~13.65%)
    )
    tata_2 = OrderProposal(
        proposal_id="TATA-2",
        client_id=ips.client_id,
        day=0,
        ticker="TATA_AAA_BOND",
        side=OrderSide.BUY,
        quantity=Decimal("1400"),  # 1,400,000 (~14.0%) -> total TATA_GROUP ~27.65% > 25%!
    )
    batch_decs = firewall.evaluate_batch(
        ledger=ledger, ips=ips, proposals=[tata_1, tata_2], prices=prices
    )
    assert batch_decs[0].approved is True
    assert batch_decs[1].approved is False
    assert ComplianceRuleID.INV_08_ASSOCIATE_GROUP_CAP.value in batch_decs[1].violated_rules

    # 3. Turnover guardrail on day 5 (> 20% monthly limit = 2.0M)
    churn_order = OrderProposal(
        proposal_id="CHURN-1",
        client_id=ips.client_id,
        day=5,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("2500"),  # 2.5M = 25% > 20%
    )
    churn_dec = firewall.evaluate_batch(ledger=ledger, ips=ips, proposals=[churn_order], prices=prices)[0]
    assert churn_dec.approved is False
    assert ComplianceRuleID.INV_09_TURNOVER_GUARDRAIL.value in churn_dec.violated_rules


def test_worst_case_slippage_and_fee_buffer_prevents_cash_breach() -> None:
    settings = SimulationSettings(max_slippage_bps=Decimal("25"), brokerage_bps=Decimal("10"))
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()

    # 10M corpus, 5% cash reserve => 9,500,000 max investable mark value.
    # Propose GSEC_10Y buy for 9,495,000 mark notional: fits mark cash reserve (505,000 >= 500,000),
    # BUT with 25 bps slippage + 10 bps fees (~33,233), post-trade worst-case cash falls below 5% floor!
    ips = _make_ips(
        max_single_issuer_pct=Decimal("0.35"),
        max_sector_pct=Decimal("0.60"),
        max_associate_group_pct=Decimal("0.25"),
    )
    # Increase GSEC sovereign exemption allows 9.495M; sector cap needs >= 0.96 to isolate cash reserve check
    ips_cash_focus = ClientIPS.model_construct(
        **{**ips.model_dump(), "max_sector_pct": Decimal("0.98")}
    )
    ledger = AuditLedger(ips.client_id, ips.initial_corpus)
    near_edge_buy = OrderProposal(
        proposal_id="EDGE-CASH",
        client_id=ips.client_id,
        day=0,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("9495"),  # 9,495,000 mark notional -> 505,000 cash before slippage/fees
    )
    dec = firewall.evaluate_batch(
        ledger=ledger, ips=ips_cash_focus, proposals=[near_edge_buy], prices=prices
    )[0]
    assert dec.approved is False
    assert ComplianceRuleID.INV_01_CASH_RESERVE.value in dec.violated_rules


def test_passive_drift_cure_and_sells_before_buys() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()

    ips = _make_ips(max_single_issuer_pct=Decimal("0.10"), max_sector_pct=Decimal("0.40"))
    ledger = AuditLedger(ips.client_id, Decimal("10000000.00"))

    # Seed holding: 250 TCS_EQ @ 3900 = 975,000 (9.75%)
    ledger.apply_execution(
        TradeExecution(
            execution_id="EX-SEED",
            approval_id="APP-SEED",
            proposal_id="SEED",
            client_id=ips.client_id,
            day=0,
            ticker="TCS_EQ",
            side=OrderSide.BUY,
            requested_qty=Decimal("250"),
            filled_qty=Decimal("250"),
            exec_price=Decimal("3900.00"),
            gross_notional=Decimal("975000.00"),
            signed_trade_notional=Decimal("975000.00"),
            fees=Decimal("1950.00"),
            cash_delta=Decimal("-976950.00"),
            status="FILLED",
        ),
        prices,
    )

    # TCS rallies +20% to 4680 -> holding = 1,170,000 on ~10,193,050 NAV (~11.48% > 10% passive drift!)
    rallied_prices = dict(prices)
    rallied_prices["TCS_EQ"] = Decimal("4680.00")

    # 1) Buying more TCS alone during passive breach MUST be blocked
    buy_more = OrderProposal(
        proposal_id="DRIFT-BUY",
        client_id=ips.client_id,
        day=2,
        ticker="TCS_EQ",
        side=OrderSide.BUY,
        quantity=Decimal("10"),
    )
    lone_buy_dec = firewall.evaluate_batch(
        ledger=ledger,
        ips=ips,
        proposals=[buy_more],
        prices=rallied_prices,
        prev_prices=prices,
    )[0]
    assert lone_buy_dec.approved is False
    assert ComplianceRuleID.INV_05_SINGLE_ISSUER_CAP.value in lone_buy_dec.violated_rules

    # 2) Partial cure SELL (10 shares -> 11.02%, strictly reduces breach) + BUY (10 shares)
    # Intentionally pass BUY first to verify SELL-first sorting!
    cure_sell = OrderProposal(
        proposal_id="DRIFT-SELL",
        client_id=ips.client_id,
        day=2,
        ticker="TCS_EQ",
        side=OrderSide.SELL,
        quantity=Decimal("10"),
        is_compliance_cure=True,
    )
    decs = firewall.evaluate_batch(
        ledger=ledger,
        ips=ips,
        proposals=[buy_more, cure_sell],
        prices=rallied_prices,
        prev_prices=prices,
    )
    assert decs[0].proposal_id == "DRIFT-SELL"
    assert decs[0].approved is True
    assert decs[1].proposal_id == "DRIFT-BUY"
    assert decs[1].approved is False
    assert ComplianceRuleID.INV_05_SINGLE_ISSUER_CAP.value in decs[1].violated_rules

    # 3) Verify conservative unsettled-SELL rule + Two-Phase Settlement:
    # Client has ~9,023,050 cash on NAV ~10,193,050. With 50% cash reserve (5,096,525), max buyable cash is ~3,926,525.
    # Propose buying 4,100 GSEC_10Y (4.10M = 40.2% < 60% sector cap, > available above reserve),
    # paired with selling 250 TCS_EQ (~1.16M proceeds).
    # In a single unexecuted batch, BUY MUST still be blocked (cannot spend unsettled SELL cash in case of partial fill).
    # After the approved SELL settles into the ledger, Phase-2 BUY succeeds!
    from src.execution.simulator import ExecutionSimulator

    tight_ips = _make_ips(
        min_cash_reserve_pct=Decimal("0.50"),
        max_single_issuer_pct=Decimal("0.35"),
        max_sector_pct=Decimal("0.60"),
        max_associate_group_pct=Decimal("0.25"),
        max_monthly_turnover_pct=Decimal("2.00"),
    )
    big_gsec_buy = OrderProposal(
        proposal_id="CASH-BUY",
        client_id=tight_ips.client_id,
        day=2,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("4100"),
    )
    free_cash_sell = OrderProposal(
        proposal_id="CASH-SELL",
        client_id=tight_ips.client_id,
        day=2,
        ticker="TCS_EQ",
        side=OrderSide.SELL,
        quantity=Decimal("250"),
    )
    paired_decs = firewall.evaluate_batch(
        ledger=ledger,
        ips=tight_ips,
        proposals=[big_gsec_buy, free_cash_sell],
        prices=rallied_prices,
    )
    assert paired_decs[0].proposal_id == "CASH-SELL"
    assert paired_decs[0].approved is True and paired_decs[0].approved_order is not None
    assert paired_decs[1].proposal_id == "CASH-BUY"
    assert paired_decs[1].approved is False  # Conservative: unsettled SELL cash not pre-credited

    # Execute and settle SELL, then Phase-2 BUY succeeds on settled cash
    sim = ExecutionSimulator(settings, universe, firewall)
    sell_exec = sim.execute(paired_decs[0].approved_order)
    ledger.apply_execution(sell_exec, rallied_prices)

    phase2_buy = firewall.evaluate_batch(
        ledger=ledger,
        ips=tight_ips,
        proposals=[big_gsec_buy],
        prices=rallied_prices,
    )[0]
    assert phase2_buy.approved is True


def test_corrupt_data_and_sebi_corpus_floor_fail_closed() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()

    # Sub-50L corpus bypass attempt via model_construct
    bad_ips = ClientIPS.model_construct(**{**_make_ips().model_dump(), "initial_corpus": Decimal("1000000.00")})
    ledger_small = AuditLedger(bad_ips.client_id, Decimal("1000000.00"))
    prop = OrderProposal(
        proposal_id="CORPUS-LOW",
        client_id=bad_ips.client_id,
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("50"),
    )
    d_corpus = firewall.evaluate_batch(ledger=ledger_small, ips=bad_ips, proposals=[prop], prices=prices)[0]
    assert d_corpus.approved is False
    assert ComplianceRuleID.INV_02_SEBI_CORPUS_AND_LOT.value in d_corpus.violated_rules

    # NaN / spike prices fail-closed circuit breaker
    ips = _make_ips()
    ledger = AuditLedger(ips.client_id, ips.initial_corpus)
    bad_prices = dict(prices)
    bad_prices["INFY_EQ"] = Decimal("NaN")
    bad_prices["TCS_EQ"] = prices["TCS_EQ"] * Decimal("3.0")  # +200% corrupt spike

    p_nan = OrderProposal(
        proposal_id="NAN-1", client_id=ips.client_id, day=2, ticker="INFY_EQ", side=OrderSide.BUY, quantity=Decimal("20")
    )
    p_spike = OrderProposal(
        proposal_id="SPIKE-1", client_id=ips.client_id, day=2, ticker="TCS_EQ", side=OrderSide.BUY, quantity=Decimal("20")
    )
    decs = firewall.evaluate_batch(
        ledger=ledger, ips=ips, proposals=[p_nan, p_spike], prices=bad_prices, prev_prices=prices
    )
    assert all(not d.approved for d in decs)
    assert all(ComplianceRuleID.INV_11_DATA_SANITY_CIRCUIT_BREAKER.value in d.violated_rules for d in decs)
    assert ledger.verify_chain() is True


def test_hmac_forgery_rejected() -> None:
    settings = SimulationSettings()
    universe = build_default_universe()
    firewall = PreTradeComplianceFirewall(settings, universe)
    prices = _base_prices()
    ips = _make_ips()
    ledger = AuditLedger(ips.client_id, ips.initial_corpus)

    prop = OrderProposal(
        proposal_id="VALID-1",
        client_id=ips.client_id,
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        quantity=Decimal("100"),
    )
    dec = firewall.evaluate_batch(ledger=ledger, ips=ips, proposals=[prop], prices=prices)[0]
    assert dec.approved and dec.approved_order is not None
    assert firewall.verify_approved_order(dec.approved_order) is True

    # Tamper with approved quantity or HMAC
    forged = dec.approved_order.model_copy(
        update={"proposal": prop.model_copy(update={"quantity": Decimal("9999")})}
    )
    assert firewall.verify_approved_order(forged) is False
