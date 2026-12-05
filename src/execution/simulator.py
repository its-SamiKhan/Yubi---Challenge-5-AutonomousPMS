"""Realistic execution simulator strictly gated by firewall-minted ApprovedOrder tokens."""

from __future__ import annotations

from decimal import Decimal
import random
from typing import Dict

from src.compliance.firewall import PreTradeComplianceFirewall, UnapprovedOrderError
from src.compliance.rules import compute_actual_fees
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec
from src.domain.models import ZERO, ApprovedOrder, OrderSide, TradeExecution, q_money
from src.market.generator import MarketRegime


class ExecutionSimulator:
    """Simulates venue fills, slippage, fees, and atomic settlement.

    Structurally refuses ANY order lacking a cryptographically verified `ApprovedOrder`
    minted by `PreTradeComplianceFirewall`, and strictly enforces `max_total_cost`.
    """

    def __init__(
        self,
        settings: SimulationSettings,
        universe: Dict[str, InstrumentSpec],
        firewall: PreTradeComplianceFirewall,
        seed: int = 42,
    ) -> None:
        self.settings = settings
        self.universe = universe
        self.firewall = firewall
        self._rng = random.Random(seed + 777)
        self._exec_counter = 0

    def execute(
        self,
        approved_order: ApprovedOrder,
        regime: MarketRegime = MarketRegime.BULL,
    ) -> TradeExecution:
        """Execute a firewall-approved order with realistic slippage and partial-fill dynamics."""
        if not isinstance(approved_order, ApprovedOrder) or not self.firewall.verify_approved_order(
            approved_order
        ):
            raise UnapprovedOrderError(
                "Execution blocked: missing or invalid PreTradeComplianceFirewall HMAC signature"
            )

        prop = approved_order.proposal
        spec = self.universe[prop.ticker]
        self._exec_counter += 1
        exec_id = f"EXE-{prop.client_id}-D{prop.day}-{self._exec_counter}"

        # Partial fill simulation for illiquid assets under stress
        filled_qty = prop.quantity
        status = "FILLED"
        reason = "Full venue fill"

        if spec.liquidity_score < 0.75 and regime in (MarketRegime.CRASH, MarketRegime.CREDIT_STRESS):
            fill_ratio = self._rng.uniform(0.65, 1.0)
            lot = Decimal(spec.lot_size)
            lots = int((prop.quantity * Decimal(str(fill_ratio))) // lot)
            if lots <= 0:
                return TradeExecution(
                    execution_id=exec_id,
                    approval_id=approved_order.approval_id,
                    proposal_id=prop.proposal_id,
                    client_id=prop.client_id,
                    day=prop.day,
                    ticker=prop.ticker,
                    side=prop.side,
                    requested_qty=prop.quantity,
                    filled_qty=ZERO,
                    exec_price=approved_order.mark_price,
                    gross_notional=ZERO,
                    signed_trade_notional=ZERO,
                    fees=ZERO,
                    cash_delta=ZERO,
                    status="REJECTED_BY_VENUE",
                    reason="Illiquid venue depth exhausted under stress",
                )
            candidate_qty = Decimal(lots) * lot
            if candidate_qty < prop.quantity:
                filled_qty = candidate_qty
                status = "PARTIAL_FILL"
                reason = f"Partial fill under {regime.value} liquidity conditions"

        # Regime-adjusted slippage strictly clamped <= approved_order.max_slippage_bps
        regime_mult = {
            MarketRegime.BULL: 1.0,
            MarketRegime.HIGH_VOL: 1.4,
            MarketRegime.CREDIT_STRESS: 1.6,
            MarketRegime.CRASH: 2.0,
        }[regime]
        raw_bps = float(spec.base_slippage_bps) * regime_mult * self._rng.uniform(0.5, 1.1)
        clamped_bps = Decimal(str(round(min(raw_bps, float(approved_order.max_slippage_bps)), 4)))
        slip_frac = clamped_bps / Decimal("10000")

        mark = approved_order.mark_price
        if prop.side == OrderSide.BUY:
            exec_price = q_money(mark * (Decimal("1") + slip_frac))
            gross = q_money(filled_qty * exec_price)
            fees = compute_actual_fees(gross, spec, self.settings)
            total_cost = q_money(gross + fees)

            # Hard Guardrail 3 enforcement: never exceed firewall's max_total_cost cap
            if total_cost > approved_order.max_total_cost:
                exec_price = mark
                gross = q_money(filled_qty * exec_price)
                fees = compute_actual_fees(gross, spec, self.settings)
                total_cost = q_money(gross + fees)
                if total_cost > approved_order.max_total_cost:
                    raise UnapprovedOrderError(
                        f"Execution cost {total_cost} exceeds firewall cap {approved_order.max_total_cost}"
                    )

            return TradeExecution(
                execution_id=exec_id,
                approval_id=approved_order.approval_id,
                proposal_id=prop.proposal_id,
                client_id=prop.client_id,
                day=prop.day,
                ticker=prop.ticker,
                side=prop.side,
                requested_qty=prop.quantity,
                filled_qty=filled_qty,
                exec_price=exec_price,
                gross_notional=gross,
                signed_trade_notional=gross,
                fees=fees,
                cash_delta=-total_cost,
                status=status,  # type: ignore[arg-type]
                reason=reason,
            )

        # SELL side
        exec_price = q_money(mark * (Decimal("1") - slip_frac))
        gross = q_money(filled_qty * exec_price)
        fees = compute_actual_fees(gross, spec, self.settings)
        net_proceeds = max(ZERO, q_money(gross - fees))
        # Ensure cash_delta + (-gross) + fees == 0
        if net_proceeds == ZERO and gross < fees:
            fees = gross
            net_proceeds = ZERO

        return TradeExecution(
            execution_id=exec_id,
            approval_id=approved_order.approval_id,
            proposal_id=prop.proposal_id,
            client_id=prop.client_id,
            day=prop.day,
            ticker=prop.ticker,
            side=prop.side,
            requested_qty=prop.quantity,
            filled_qty=filled_qty,
            exec_price=exec_price,
            gross_notional=gross,
            signed_trade_notional=-gross,
            fees=fees,
            cash_delta=net_proceeds,
            status=status,  # type: ignore[arg-type]
            reason=reason,
        )
