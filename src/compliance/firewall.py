"""Unbypassable Pre-Trade Compliance Firewall with Sequential Projected-State Validation."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal
import hashlib
import hmac
import secrets
from typing import Dict, List, Optional, Sequence, Set, Tuple

from src.compliance.rules import (
    ALL_RULE_IDS,
    ComplianceRuleID,
    compute_exposures,
    compute_worst_case_fees,
)
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec
from src.domain.ledger import AuditLedger
from src.domain.models import (
    ZERO,
    ApprovedOrder,
    ClientIPS,
    ComplianceDecision,
    OrderProposal,
    OrderSide,
    PortfolioState,
    q_money,
)


class UnapprovedOrderError(RuntimeError):
    """Raised when execution is attempted without a valid firewall-minted ApprovedOrder."""


class PreTradeComplianceFirewall:
    """Atomic, unbypassable gatekeeper enforcing all 12 hard invariants before execution.

    Key architectural guarantees:
    1. Only this firewall possesses `_mint_secret` to sign `ApprovedOrder` tokens.
    2. Within a tick batch, SELLs are validated before BUYs sequentially against a
       running projected `PortfolioState`, preventing cumulative multi-order breaches.
    3. Every BUY reserves worst-case slippage (`max_slippage_bps`) + worst-case fees
       and locks an immutable `max_total_cost` enforced by `ExecutionSimulator`.
    4. Every approved AND rejected proposal is appended to the client's SHA-256 ledger.
    """

    def __init__(
        self,
        settings: SimulationSettings,
        universe: Dict[str, InstrumentSpec],
        mint_secret: Optional[bytes] = None,
    ) -> None:
        self.settings = settings
        self.universe = universe
        self._mint_secret = mint_secret if mint_secret is not None else secrets.token_bytes(32)
        self._approval_counter = 0

    def _compute_hmac(
        self,
        *,
        approval_id: str,
        proposal: OrderProposal,
        max_total_cost: Decimal,
        min_net_proceeds: Decimal,
    ) -> str:
        msg = (
            f"{approval_id}|{proposal.proposal_id}|{proposal.client_id}|"
            f"{proposal.day}|{proposal.ticker}|{proposal.side.value}|"
            f"{proposal.quantity}|{max_total_cost}|{min_net_proceeds}"
        ).encode("utf-8")
        return hmac.new(self._mint_secret, msg, hashlib.sha256).hexdigest()

    def verify_approved_order(self, approved: ApprovedOrder) -> bool:
        """Verify cryptographic authenticity of an ApprovedOrder token."""
        if not isinstance(approved, ApprovedOrder):
            return False
        expected = self._compute_hmac(
            approval_id=approved.approval_id,
            proposal=approved.proposal,
            max_total_cost=approved.max_total_cost,
            min_net_proceeds=approved.min_net_proceeds,
        )
        return hmac.compare_digest(expected, approved.firewall_hmac)

    def _detect_corrupt_tickers(
        self,
        prices: Dict[str, Decimal],
        prev_prices: Optional[Dict[str, Decimal]],
        relevant_tickers: Set[str],
        stale_tickers: Optional[Set[str]],
    ) -> Tuple[Set[str], Dict[str, str]]:
        halted: Set[str] = set()
        reasons: Dict[str, str] = {}
        stale_set = stale_tickers or set()

        for ticker in relevant_tickers:
            if ticker in stale_set:
                halted.add(ticker)
                reasons[ticker] = f"Stale market quote for {ticker}"
                continue
            price = prices.get(ticker)
            if price is None or not isinstance(price, Decimal) or not price.is_finite() or price <= ZERO:
                halted.add(ticker)
                reasons[ticker] = f"Invalid/non-positive price {price!r} for {ticker}"
                continue
            if prev_prices and ticker in prev_prices:
                prev = prev_prices[ticker]
                if prev > ZERO and prev.is_finite():
                    jump = abs(price - prev) / prev
                    if jump > self.settings.max_price_jump_pct:
                        halted.add(ticker)
                        reasons[ticker] = (
                            f"Corrupt price spike {float(jump):.2%} > "
                            f"{float(self.settings.max_price_jump_pct):.0%} for {ticker}"
                        )
        return halted, reasons

    def _has_existing_breach(
        self,
        state: PortfolioState,
        ips: ClientIPS,
        prices: Dict[str, Decimal],
        ticker: str,
    ) -> bool:
        """Return True if selling `ticker` cures an active/passive IPS or SEBI breach."""
        spec = self.universe.get(ticker)
        if spec is None:
            return True
        if spec.risk_score > ips.max_asset_risk_score:
            return True
        if spec.sector in ips.excluded_sectors or ticker in ips.restricted_tickers:
            return True
        if ips.esg_only and not spec.is_esg_compliant:
            return True

        nav = state.nav(prices)
        if nav <= ZERO:
            return False
        exposures = compute_exposures(state, prices, self.universe)
        if not spec.is_sovereign:
            if exposures["issuer"].get(spec.issuer, ZERO) / nav > ips.max_single_issuer_pct:
                return True
        if exposures["sector"].get(spec.sector, ZERO) / nav > ips.max_sector_pct:
            return True
        if exposures["group"].get(spec.associate_group, ZERO) / nav > ips.max_associate_group_pct:
            return True
        if spec.is_unlisted:
            if exposures["unlisted"]["UNLISTED_IG_DEBT"] / nav > ips.max_unlisted_debt_pct:
                return True
        return False

    def evaluate_single(
        self,
        *,
        working_state: PortfolioState,
        ips: ClientIPS,
        proposal: OrderProposal,
        prices: Dict[str, Decimal],
        halted_tickers: Set[str],
        halt_reasons: Dict[str, str],
        portfolio_valuation_corrupt: bool,
    ) -> Tuple[ComplianceDecision, Optional[PortfolioState]]:
        """Evaluate one proposal against `working_state`. Returns (decision, next_working_state)."""
        violated: List[str] = []
        reasons: List[str] = []
        projected_metrics: Dict[str, str] = {}

        ticker = proposal.ticker
        spec = self.universe.get(ticker)

        # Client ID match & double-entry sanity check
        if proposal.client_id != working_state.client_id or proposal.client_id != ips.client_id:
            violated.append(ComplianceRuleID.INV_10_DOUBLE_ENTRY_CONSERVATION.value)
            reasons.append("Client ID mismatch across proposal/IPS/portfolio")

        if working_state.cash < ZERO or not working_state.cash.is_finite():
            violated.append(ComplianceRuleID.INV_10_DOUBLE_ENTRY_CONSERVATION.value)
            reasons.append(f"Corrupt pre-trade cash balance: {working_state.cash}")

        # INV-11: Data sanity / fail-closed circuit breaker
        if ticker in halted_tickers:
            violated.append(ComplianceRuleID.INV_11_DATA_SANITY_CIRCUIT_BREAKER.value)
            reasons.append(halt_reasons.get(ticker, f"Market data circuit breaker active for {ticker}"))
        elif portfolio_valuation_corrupt and proposal.side == OrderSide.BUY:
            violated.append(ComplianceRuleID.INV_11_DATA_SANITY_CIRCUIT_BREAKER.value)
            reasons.append("Portfolio valuation contains corrupt/missing held price; BUYs halted fail-closed")

        # Unknown instrument check
        if spec is None:
            violated.append(ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value)
            reasons.append(f"Unknown/unapproved instrument ticker: {ticker}")

        # INV-02: SEBI minimum PMS corpus & lot granularity
        if ips.initial_corpus < self.settings.sebi_min_pms_corpus_inr:
            violated.append(ComplianceRuleID.INV_02_SEBI_CORPUS_AND_LOT.value)
            reasons.append(
                f"Initial corpus {ips.initial_corpus} < SEBI PMS floor {self.settings.sebi_min_pms_corpus_inr}"
            )

        if spec is not None:
            if proposal.quantity % Decimal(spec.lot_size) != ZERO:
                violated.append(ComplianceRuleID.INV_02_SEBI_CORPUS_AND_LOT.value)
                reasons.append(f"Quantity {proposal.quantity} is not a multiple of lot_size {spec.lot_size}")

        # If data sanity or unknown instrument failed, reject early (cannot safely price)
        if violated and (spec is None or ticker in halted_tickers or portfolio_valuation_corrupt):
            return (
                ComplianceDecision(
                    proposal_id=proposal.proposal_id,
                    client_id=proposal.client_id,
                    day=proposal.day,
                    ticker=ticker,
                    side=proposal.side,
                    quantity=proposal.quantity,
                    approved=False,
                    violated_rules=sorted(set(violated)),
                    reasons=reasons,
                    projected_metrics=projected_metrics,
                ),
                None,
            )

        assert spec is not None
        mark_price = prices[ticker]
        mark_notional = q_money(proposal.quantity * mark_price)
        current_pos = working_state.positions.get(ticker, Decimal("0"))

        # Check minimum economic notional (except full liquidation or compliance cure)
        is_full_exit = proposal.side == OrderSide.SELL and proposal.quantity == current_pos
        is_cure_sell = proposal.side == OrderSide.SELL and (
            proposal.is_compliance_cure or self._has_existing_breach(working_state, ips, prices, ticker)
        )
        if mark_notional < self.settings.min_order_notional_inr and not is_full_exit and not is_cure_sell:
            violated.append(ComplianceRuleID.INV_02_SEBI_CORPUS_AND_LOT.value)
            reasons.append(
                f"Order notional {mark_notional} < minimum {self.settings.min_order_notional_inr}"
            )

        pre_nav = working_state.nav(prices)
        if pre_nav <= ZERO:
            violated.append(ComplianceRuleID.INV_10_DOUBLE_ENTRY_CONSERVATION.value)
            reasons.append(f"Non-positive portfolio NAV {pre_nav}")
            return (
                ComplianceDecision(
                    proposal_id=proposal.proposal_id,
                    client_id=proposal.client_id,
                    day=proposal.day,
                    ticker=ticker,
                    side=proposal.side,
                    quantity=proposal.quantity,
                    approved=False,
                    violated_rules=sorted(set(violated)),
                    reasons=reasons,
                    projected_metrics=projected_metrics,
                ),
                None,
            )

        # Compute worst-case cash impact (Guardrail 3)
        slip_frac = self.settings.max_slippage_bps / Decimal("10000")
        next_state = working_state.clone()

        if proposal.side == OrderSide.BUY:
            worst_exec_price = q_money(mark_price * (Decimal("1") + slip_frac))
            worst_notional = q_money(proposal.quantity * worst_exec_price)
            worst_fee = compute_worst_case_fees(worst_notional, spec, self.settings)
            max_total_cost = q_money(worst_notional + worst_fee)
            min_net_proceeds = ZERO

            post_cash = q_money(working_state.cash - max_total_cost)
            next_state.cash = post_cash
            next_state.positions[ticker] = current_pos + proposal.quantity
            turnover_notional = worst_notional
        else:
            if proposal.quantity > current_pos:
                violated.append(ComplianceRuleID.INV_01_CASH_RESERVE.value)
                reasons.append(
                    f"Short-sale / oversell prohibited: sell {proposal.quantity} > held {current_pos}"
                )
                return (
                    ComplianceDecision(
                        proposal_id=proposal.proposal_id,
                        client_id=proposal.client_id,
                        day=proposal.day,
                        ticker=ticker,
                        side=proposal.side,
                        quantity=proposal.quantity,
                        approved=False,
                        violated_rules=sorted(set(violated)),
                        reasons=reasons,
                        projected_metrics=projected_metrics,
                    ),
                    None,
                )
            worst_exec_price = q_money(mark_price * (Decimal("1") - slip_frac))
            worst_proceeds = q_money(proposal.quantity * worst_exec_price)
            worst_fee = compute_worst_case_fees(worst_proceeds, spec, self.settings)
            min_net_proceeds = max(ZERO, q_money(worst_proceeds - worst_fee))
            max_total_cost = ZERO

            post_cash = q_money(working_state.cash + min_net_proceeds)
            next_state.cash = post_cash
            rem_qty = current_pos - proposal.quantity
            if rem_qty == 0:
                next_state.positions.pop(ticker, None)
            else:
                next_state.positions[ticker] = rem_qty
            turnover_notional = mark_notional

        post_nav = next_state.nav(prices)
        if post_nav <= ZERO:
            violated.append(ComplianceRuleID.INV_10_DOUBLE_ENTRY_CONSERVATION.value)
            reasons.append("Projected post-trade NAV <= 0")
            return (
                ComplianceDecision(
                    proposal_id=proposal.proposal_id,
                    client_id=proposal.client_id,
                    day=proposal.day,
                    ticker=ticker,
                    side=proposal.side,
                    quantity=proposal.quantity,
                    approved=False,
                    violated_rules=sorted(set(violated)),
                    reasons=reasons,
                    projected_metrics=projected_metrics,
                ),
                None,
            )

        # INV-01: Zero negative cash / cash reserve floor / zero margin
        if ips.allow_margin:
            violated.append(ComplianceRuleID.INV_01_CASH_RESERVE.value)
            reasons.append("Margin/leverage is disallowed")

        min_required_cash = q_money(ips.min_cash_reserve_pct * post_nav)
        projected_metrics["post_cash"] = str(post_cash)
        projected_metrics["min_required_cash"] = str(min_required_cash)
        projected_metrics["post_nav"] = str(post_nav)

        if post_cash < ZERO:
            violated.append(ComplianceRuleID.INV_01_CASH_RESERVE.value)
            reasons.append(f"Projected post-trade cash {post_cash} < 0 (worst-case cost {max_total_cost})")
        elif proposal.side == OrderSide.BUY and post_cash < min_required_cash:
            violated.append(ComplianceRuleID.INV_01_CASH_RESERVE.value)
            reasons.append(
                f"Projected cash {post_cash} < reserve floor {min_required_cash} "
                f"({float(ips.min_cash_reserve_pct):.1%} of NAV)"
            )

        # INV-03 & INV-04: Suitability & Exclusions (enforced strictly on BUYs; SELLs can cure!)
        if proposal.side == OrderSide.BUY:
            if spec.risk_score > ips.max_asset_risk_score:
                violated.append(ComplianceRuleID.INV_03_ASSET_SUITABILITY.value)
                reasons.append(
                    f"Asset risk_score {spec.risk_score} > client ceiling {ips.max_asset_risk_score}"
                )
            if ticker in ips.restricted_tickers:
                violated.append(ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value)
                reasons.append(f"Ticker {ticker} is on client restricted_tickers list")
            if spec.sector in ips.excluded_sectors:
                violated.append(ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value)
                reasons.append(f"Sector {spec.sector} is in client excluded_sectors")
            if ips.esg_only and not spec.is_esg_compliant:
                violated.append(ComplianceRuleID.INV_04_PROHIBITED_AND_ESG.value)
                reasons.append(f"ESG-only client cannot buy non-ESG asset {ticker}")

        # Concentration & SEBI PMS 2026 exposures (INV-05, INV-06, INV-07, INV-08)
        pre_exp = compute_exposures(working_state, prices, self.universe)
        post_exp = compute_exposures(next_state, prices, self.universe)

        def _check_bucket(
            rule: ComplianceRuleID,
            label: str,
            pre_val: Decimal,
            post_val: Decimal,
            cap: Decimal,
        ) -> None:
            pre_w = pre_val / pre_nav
            post_w = post_val / post_nav
            projected_metrics[f"post_weight_{label}"] = f"{float(post_w):.4f}"
            if proposal.side == OrderSide.BUY:
                if post_w > cap:
                    violated.append(rule.value)
                    reasons.append(f"{label} exposure {float(post_w):.2%} > cap {float(cap):.2%}")
            else:
                # SELL: allow if within cap OR strictly reduces a passive/IPS breach
                if post_w > cap and post_w >= pre_w:
                    violated.append(rule.value)
                    reasons.append(f"{label} sell did not reduce breach ({float(pre_w):.2%} -> {float(post_w):.2%})")

        if not spec.is_sovereign:
            _check_bucket(
                ComplianceRuleID.INV_05_SINGLE_ISSUER_CAP,
                f"issuer:{spec.issuer}",
                pre_exp["issuer"].get(spec.issuer, ZERO),
                post_exp["issuer"].get(spec.issuer, ZERO),
                ips.max_single_issuer_pct,
            )

        _check_bucket(
            ComplianceRuleID.INV_06_SECTOR_CAP,
            f"sector:{spec.sector}",
            pre_exp["sector"].get(spec.sector, ZERO),
            post_exp["sector"].get(spec.sector, ZERO),
            ips.max_sector_pct,
        )

        if spec.is_unlisted:
            unlisted_cap = (
                min(ips.max_unlisted_debt_pct, self.settings.sebi_max_unlisted_ig_debt_pct)
                if ips.unlisted_debt_consent
                else ZERO
            )
            if not spec.is_investment_grade and proposal.side == OrderSide.BUY:
                violated.append(ComplianceRuleID.INV_07_UNLISTED_DEBT_CAP.value)
                reasons.append(f"SEBI PMS 2026 forbids non-investment-grade unlisted debt ({ticker})")
            else:
                _check_bucket(
                    ComplianceRuleID.INV_07_UNLISTED_DEBT_CAP,
                    "unlisted_ig_debt",
                    pre_exp["unlisted"]["UNLISTED_IG_DEBT"],
                    post_exp["unlisted"]["UNLISTED_IG_DEBT"],
                    unlisted_cap,
                )

        if not spec.is_sovereign:
            group_cap = min(ips.max_associate_group_pct, self.settings.sebi_max_associate_group_pct)
            _check_bucket(
                ComplianceRuleID.INV_08_ASSOCIATE_GROUP_CAP,
                f"group:{spec.associate_group}",
                pre_exp["group"].get(spec.associate_group, ZERO),
                post_exp["group"].get(spec.associate_group, ZERO),
                group_cap,
            )

        # INV-09: Rolling 30-day turnover guardrail
        rolling_30d = working_state.rolling_30d_turnover_notional(proposal.day)
        projected_turnover_pct = (rolling_30d + turnover_notional) / pre_nav
        projected_metrics["projected_30d_turnover_pct"] = f"{float(projected_turnover_pct):.4f}"

        exempt_from_turnover = (
            (proposal.day == 0 and projected_turnover_pct <= Decimal("1.00"))
            or is_cure_sell
            or (proposal.side == OrderSide.SELL and proposal.is_risk_deescalation)
        )
        if not exempt_from_turnover and projected_turnover_pct > ips.max_monthly_turnover_pct:
            violated.append(ComplianceRuleID.INV_09_TURNOVER_GUARDRAIL.value)
            reasons.append(
                f"Projected 30d turnover {float(projected_turnover_pct):.2%} > "
                f"limit {float(ips.max_monthly_turnover_pct):.2%}"
            )

        if violated:
            return (
                ComplianceDecision(
                    proposal_id=proposal.proposal_id,
                    client_id=proposal.client_id,
                    day=proposal.day,
                    ticker=ticker,
                    side=proposal.side,
                    quantity=proposal.quantity,
                    approved=False,
                    violated_rules=sorted(set(violated)),
                    reasons=reasons,
                    projected_metrics=projected_metrics,
                ),
                None,
            )

        # Approved! Mint signed ApprovedOrder token & update rolling turnover on working_state
        next_state.rolling_turnover_log.append((proposal.day, turnover_notional))
        self._approval_counter += 1
        approval_id = f"APP-{proposal.client_id}-D{proposal.day}-{self._approval_counter}"
        sig = self._compute_hmac(
            approval_id=approval_id,
            proposal=proposal,
            max_total_cost=max_total_cost,
            min_net_proceeds=min_net_proceeds,
        )
        approved_order = ApprovedOrder(
            approval_id=approval_id,
            proposal=proposal,
            mark_price=mark_price,
            max_slippage_bps=self.settings.max_slippage_bps,
            max_total_cost=max_total_cost,
            min_net_proceeds=min_net_proceeds,
            checked_rules=ALL_RULE_IDS,
            firewall_hmac=sig,
        )
        decision = ComplianceDecision(
            proposal_id=proposal.proposal_id,
            client_id=proposal.client_id,
            day=proposal.day,
            ticker=ticker,
            side=proposal.side,
            quantity=proposal.quantity,
            approved=True,
            violated_rules=[],
            reasons=["All 12 compliance invariants satisfied"],
            projected_metrics=projected_metrics,
            approved_order=approved_order,
        )
        return decision, next_state

    def evaluate_batch(
        self,
        *,
        ledger: AuditLedger,
        ips: ClientIPS,
        proposals: Sequence[OrderProposal],
        prices: Dict[str, Decimal],
        prev_prices: Optional[Dict[str, Decimal]] = None,
        stale_tickers: Optional[Set[str]] = None,
    ) -> List[ComplianceDecision]:
        """Validate a tick's proposals sequentially (SELLs before BUYs) against projected state."""
        if not proposals:
            return []

        held_tickers = {t for t, q in ledger.state.positions.items() if q > 0}
        proposed_tickers = {p.ticker for p in proposals}
        halted_tickers, halt_reasons = self._detect_corrupt_tickers(
            prices=prices,
            prev_prices=prev_prices,
            relevant_tickers=held_tickers | proposed_tickers,
            stale_tickers=stale_tickers,
        )
        # If any *held* ticker has corrupt/missing/non-positive price, NAV cannot be trusted for BUYs
        portfolio_valuation_corrupt = any(
            (t not in prices or not prices[t].is_finite() or prices[t] <= ZERO)
            for t in held_tickers
        )

        # Guardrail 2: evaluate SELLs before BUYs within a tick deterministically.
        # SELLs decrement working_state.positions (preventing oversells) but do NOT
        # credit unsettled SELL cash/headroom to same-batch BUYs before venue settlement,
        # preventing partial-fill / venue-reject cash-reserve breaches.
        ordered = sorted(
            proposals,
            key=lambda p: (0 if p.side == OrderSide.SELL else 1, p.proposal_id),
        )

        working_state = ledger.state.clone()
        buy_cash_floor = ledger.state.cash
        buy_base_positions = dict(ledger.state.positions)
        decisions: List[ComplianceDecision] = []

        safe_prices = {
            t: (
                prices[t]
                if t in prices and isinstance(prices[t], Decimal) and prices[t].is_finite() and prices[t] > ZERO
                else ZERO
            )
            for t in (set(prices.keys()) | held_tickers | proposed_tickers)
        }

        switched_to_buys = False
        for proposal in ordered:
            if proposal.side == OrderSide.BUY and not switched_to_buys:
                # Reset cash & positions used for BUY headroom to settled pre-batch values
                # (keeping rolling_turnover_log accumulated from SELLs!)
                working_state.cash = buy_cash_floor
                working_state.positions = dict(buy_base_positions)
                switched_to_buys = True

            decision, next_state = self.evaluate_single(
                working_state=working_state,
                ips=ips,
                proposal=proposal,
                prices=prices,
                halted_tickers=halted_tickers,
                halt_reasons=halt_reasons,
                portfolio_valuation_corrupt=portfolio_valuation_corrupt,
            )
            decisions.append(decision)
            if decision.approved and next_state is not None:
                working_state = next_state
            else:
                # INV-12: Log rejected proposal directly to the tamper-evident hash chain
                ledger.record_compliance_rejection(decision, safe_prices)

        return decisions
