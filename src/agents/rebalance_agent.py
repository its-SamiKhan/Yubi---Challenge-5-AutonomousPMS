"""Agent 3: Drift-Band, Compliance-Cure, and FIFO Tax-Aware Rebalance Agent."""

from __future__ import annotations

from decimal import Decimal
from typing import Dict, List

from src.compliance.rules import compute_exposures, compute_worst_case_fees
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec
from src.domain.models import ZERO, ClientIPS, OrderProposal, OrderSide, PortfolioState, q_money
from src.market.generator import MarketRegime


class RebalanceAgent:
    """Generates lot-sized, tax-aware rebalance and compliance-cure order proposals."""

    def __init__(self, settings: SimulationSettings, universe: Dict[str, InstrumentSpec]) -> None:
        self.settings = settings
        self.universe = universe
        self._prop_counter = 0

    def _next_prop_id(self, client_id: str, day: int) -> str:
        self._prop_counter += 1
        return f"PROP-{client_id}-D{day}-{self._prop_counter}"

    def _has_corrupt_held_price(self, state: PortfolioState, prices: Dict[str, Decimal]) -> bool:
        for ticker, qty in state.positions.items():
            if qty > 0:
                px = prices.get(ticker)
                if px is None or not isinstance(px, Decimal) or not px.is_finite() or px <= ZERO:
                    return True
        return False

    def _is_stcg_heavy(self, state: PortfolioState, ticker: str, day: int) -> bool:
        """Return True if FIFO lots to be sold are predominantly short-term (<252 days)."""
        lots = state.tax_lots.get(ticker, [])
        if not lots:
            return False
        oldest = lots[0]
        return (day - oldest.acquired_day) < 252

    def generate_proposals(
        self,
        *,
        day: int,
        state: PortfolioState,
        ips: ClientIPS,
        target_weights: Dict[str, float],
        prices: Dict[str, Decimal],
        regime: MarketRegime,
        regime_changed: bool,
    ) -> List[OrderProposal]:
        """Produce cure sells first, then drift-band/tax-aware rebalance proposals."""
        if self._has_corrupt_held_price(state, prices):
            return []

        nav = state.nav(prices)
        if nav <= ZERO:
            return []

        proposals: List[OrderProposal] = []
        planned_sells: Dict[str, Decimal] = {}

        # 1. Immediate Compliance Cure Sells (ineligible holdings after IPS downgrade or passive cap drift)
        for ticker, qty in list(state.positions.items()):
            if qty <= 0:
                continue
            spec = self.universe[ticker]
            px = prices.get(ticker, ZERO)
            if px <= ZERO or not px.is_finite():
                continue

            ineligible = (
                spec.risk_score > ips.max_asset_risk_score
                or spec.sector in ips.excluded_sectors
                or ticker in ips.restricted_tickers
                or (ips.esg_only and not spec.is_esg_compliant)
                or (spec.is_unlisted and not ips.unlisted_debt_consent)
            )
            if ineligible:
                planned_sells[ticker] = qty
                proposals.append(
                    OrderProposal(
                        proposal_id=self._next_prop_id(ips.client_id, day),
                        client_id=ips.client_id,
                        day=day,
                        ticker=ticker,
                        side=OrderSide.SELL,
                        quantity=qty,
                        proposed_by="RebalanceAgent",
                        is_compliance_cure=True,
                        reason=f"Compliance cure exit for ineligible holding {ticker}",
                    )
                )

        # Check concentration breaches on remaining positions
        exposures = compute_exposures(state, prices, self.universe)
        for ticker, qty in list(state.positions.items()):
            if qty <= 0 or ticker in planned_sells:
                continue
            spec = self.universe[ticker]
            px = prices.get(ticker, ZERO)
            if px <= ZERO or not px.is_finite():
                continue

            excess_ratios: List[float] = []
            if not spec.is_sovereign:
                iw = float(exposures["issuer"].get(spec.issuer, ZERO) / nav)
                if iw > float(ips.max_single_issuer_pct):
                    excess_ratios.append((iw - float(ips.max_single_issuer_pct) * 0.95) / iw)
                gw = float(exposures["group"].get(spec.associate_group, ZERO) / nav)
                gcap = min(float(ips.max_associate_group_pct), 0.25)
                if gw > gcap:
                    excess_ratios.append((gw - gcap * 0.95) / gw)
            sw = float(exposures["sector"].get(spec.sector, ZERO) / nav)
            if sw > float(ips.max_sector_pct):
                excess_ratios.append((sw - float(ips.max_sector_pct) * 0.95) / sw)
            if spec.is_unlisted:
                uw = float(exposures["unlisted"]["UNLISTED_IG_DEBT"] / nav)
                ucap = min(float(ips.max_unlisted_debt_pct), 0.10) if ips.unlisted_debt_consent else 0.0
                if uw > ucap and uw > 0:
                    excess_ratios.append((uw - ucap * 0.95) / uw)

            if excess_ratios:
                trim_frac = min(1.0, max(excess_ratios))
                lot = Decimal(spec.lot_size)
                sell_qty = Decimal(int((qty * Decimal(str(trim_frac))) // lot)) * lot
                if sell_qty == 0 and qty >= lot:
                    sell_qty = lot
                if sell_qty > 0:
                    planned_sells[ticker] = sell_qty
                    proposals.append(
                        OrderProposal(
                            proposal_id=self._next_prop_id(ips.client_id, day),
                            client_id=ips.client_id,
                            day=day,
                            ticker=ticker,
                            side=OrderSide.SELL,
                            quantity=sell_qty,
                            proposed_by="RebalanceAgent",
                            is_compliance_cure=True,
                            reason=f"Passive drift concentration cure trim on {ticker}",
                        )
                    )

        # Only run full target-weight rebalance on day 0, periodic interval, or stress regime shifts
        is_stress_shift = regime_changed and regime in (MarketRegime.CRASH, MarketRegime.CREDIT_STRESS)
        is_rebalance_day = (
            day == 0 or is_stress_shift or (day % self.settings.rebalance_interval_days == 0)
        )
        if not is_rebalance_day:
            return proposals

        # Respect remaining monthly turnover budget for discretionary trades
        used_turnover = state.rolling_30d_turnover_notional(day)
        max_turnover = q_money(ips.max_monthly_turnover_pct * nav)
        turnover_budget = max(ZERO, max_turnover - used_turnover) if day > 0 else nav
        projected_cash = state.cash

        drift_tol = float(self.settings.drift_tolerance_pct) if day > 0 else 0.005

        # 2. Target overweight SELLs first (frees cash for BUYs)
        buy_candidates: List[tuple[float, str, Decimal]] = []

        for ticker, tgt_w in target_weights.items():
            px = prices.get(ticker, ZERO)
            if px <= ZERO or not px.is_finite():
                continue
            spec = self.universe[ticker]
            held_qty = state.positions.get(ticker, Decimal("0")) - planned_sells.get(ticker, Decimal("0"))
            cur_val = q_money(held_qty * px)
            cur_w = float(cur_val / nav)
            diff_w = tgt_w - cur_w

            if diff_w < -drift_tol and held_qty > 0:
                is_deesc = regime in (MarketRegime.CRASH, MarketRegime.CREDIT_STRESS) and regime_changed
                # Tax-aware anti-churn: skip mild STCG trims for tax-sensitive clients
                if (
                    not is_deesc
                    and ips.tax_sensitivity >= 0.70
                    and abs(diff_w) < 1.5 * drift_tol
                    and self._is_stcg_heavy(state, ticker, day)
                ):
                    continue

                sell_val = q_money(Decimal(str(abs(diff_w))) * nav)
                if not is_deesc and sell_val > turnover_budget:
                    sell_val = turnover_budget
                lot = Decimal(spec.lot_size)
                qty = Decimal(int((sell_val / px) // lot)) * lot
                qty = min(qty, held_qty)
                if qty > 0 and q_money(qty * px) >= self.settings.min_order_notional_inr:
                    proposals.append(
                        OrderProposal(
                            proposal_id=self._next_prop_id(ips.client_id, day),
                            client_id=ips.client_id,
                            day=day,
                            ticker=ticker,
                            side=OrderSide.SELL,
                            quantity=qty,
                            proposed_by="RebalanceAgent",
                            is_risk_deescalation=is_deesc,
                            reason=f"Rebalance overweight ({cur_w:.1%} -> {tgt_w:.1%})",
                        )
                    )
                    est_proceeds = q_money(qty * px * Decimal("0.995"))
                    projected_cash += est_proceeds
                    turnover_budget = max(ZERO, turnover_budget - q_money(qty * px))
            elif diff_w > drift_tol:
                buy_candidates.append((diff_w, ticker, px))

        # 3. Target underweight BUYs sorted largest underweight first
        buy_candidates.sort(key=lambda x: x[0], reverse=True)
        min_cash_floor = q_money(ips.min_cash_reserve_pct * nav)
        available_cash = max(ZERO, projected_cash - min_cash_floor)
        slip_mult = Decimal("1") + self.settings.max_slippage_bps / Decimal("10000")

        # Track remaining exposure headroom across issuer, sector, associate group, and unlisted debt
        proj_issuer = dict(exposures["issuer"])
        proj_sector = dict(exposures["sector"])
        proj_group = dict(exposures["group"])
        proj_unlisted = exposures["unlisted"]["UNLISTED_IG_DEBT"]

        for diff_w, ticker, px in buy_candidates:
            if available_cash < self.settings.min_order_notional_inr or turnover_budget < self.settings.min_order_notional_inr:
                break
            spec = self.universe[ticker]
            desired_val = q_money(Decimal(str(diff_w)) * nav)

            # Respect issuer/sector/group/unlisted caps when sizing BUY proposals
            cap_headroom = available_cash
            sector_room = q_money(ips.max_sector_pct * Decimal("0.98") * nav) - proj_sector.get(spec.sector, ZERO)
            cap_headroom = min(cap_headroom, max(ZERO, sector_room))
            if not spec.is_sovereign:
                issuer_room = q_money(ips.max_single_issuer_pct * Decimal("0.98") * nav) - proj_issuer.get(spec.issuer, ZERO)
                gcap = min(ips.max_associate_group_pct, Decimal("0.25"))
                group_room = q_money(gcap * Decimal("0.98") * nav) - proj_group.get(spec.associate_group, ZERO)
                cap_headroom = min(cap_headroom, max(ZERO, issuer_room), max(ZERO, group_room))
            if spec.is_unlisted:
                ucap = min(ips.max_unlisted_debt_pct, Decimal("0.10")) if ips.unlisted_debt_consent else ZERO
                unlisted_room = q_money(ucap * Decimal("0.98") * nav) - proj_unlisted
                cap_headroom = min(cap_headroom, max(ZERO, unlisted_room))

            budget = min(desired_val, available_cash, turnover_budget, cap_headroom)
            worst_px = q_money(px * slip_mult)
            lot = Decimal(spec.lot_size)
            # Reserve 0.5% fee margin when sizing quantity
            qty = Decimal(int((budget * Decimal("0.995") / worst_px) // lot)) * lot
            if qty <= 0:
                continue
            mark_notional = q_money(qty * px)
            if mark_notional < self.settings.min_order_notional_inr:
                continue
            worst_notional = q_money(qty * worst_px)
            worst_fee = compute_worst_case_fees(worst_notional, spec, self.settings)
            total_cost = worst_notional + worst_fee
            if total_cost > available_cash:
                continue

            proposals.append(
                OrderProposal(
                    proposal_id=self._next_prop_id(ips.client_id, day),
                    client_id=ips.client_id,
                    day=day,
                    ticker=ticker,
                    side=OrderSide.BUY,
                    quantity=qty,
                    proposed_by="RebalanceAgent",
                    reason=f"Rebalance underweight -> {target_weights[ticker]:.1%}",
                )
            )
            available_cash -= total_cost
            turnover_budget = max(ZERO, turnover_budget - worst_notional)
            proj_sector[spec.sector] = proj_sector.get(spec.sector, ZERO) + worst_notional
            if not spec.is_sovereign:
                proj_issuer[spec.issuer] = proj_issuer.get(spec.issuer, ZERO) + worst_notional
                proj_group[spec.associate_group] = proj_group.get(spec.associate_group, ZERO) + worst_notional
            if spec.is_unlisted:
                proj_unlisted += worst_notional

        # 4. Idle Cash Sweep: route excess cash above min_cash_reserve_pct + 1% buffer into LIQUID_ETF / GSEC_10Y
        sweep_buffer = q_money(Decimal("0.01") * nav)
        sweepable_cash = max(ZERO, available_cash - sweep_buffer)
        if sweepable_cash >= self.settings.min_order_notional_inr and turnover_budget >= self.settings.min_order_notional_inr:
            for sweep_ticker in ("LIQUID_ETF", "GSEC_10Y"):
                if sweepable_cash < self.settings.min_order_notional_inr or turnover_budget < self.settings.min_order_notional_inr:
                    break
                if sweep_ticker not in self.universe or sweep_ticker in ips.restricted_tickers:
                    continue
                if any(p.ticker == sweep_ticker for p in proposals):
                    continue
                spec = self.universe[sweep_ticker]
                if spec.sector in ips.excluded_sectors or spec.risk_score > ips.max_asset_risk_score:
                    continue
                px = prices.get(sweep_ticker, ZERO)
                if px <= ZERO or not px.is_finite():
                    continue

                cap_room = q_money(ips.max_sector_pct * Decimal("0.98") * nav) - proj_sector.get(spec.sector, ZERO)
                if not spec.is_sovereign:
                    issuer_room = q_money(ips.max_single_issuer_pct * Decimal("0.98") * nav) - proj_issuer.get(spec.issuer, ZERO)
                    gcap = min(ips.max_associate_group_pct, Decimal("0.25"))
                    group_room = q_money(gcap * Decimal("0.98") * nav) - proj_group.get(spec.associate_group, ZERO)
                    cap_room = min(cap_room, issuer_room, group_room)
                budget = min(sweepable_cash, turnover_budget, max(ZERO, cap_room))
                if budget < self.settings.min_order_notional_inr:
                    continue

                worst_px = q_money(px * slip_mult)
                lot = Decimal(spec.lot_size)
                qty = Decimal(int((budget * Decimal("0.995") / worst_px) // lot)) * lot
                if qty <= 0 or q_money(qty * px) < self.settings.min_order_notional_inr:
                    continue
                worst_notional = q_money(qty * worst_px)
                worst_fee = compute_worst_case_fees(worst_notional, spec, self.settings)
                total_cost = worst_notional + worst_fee
                if total_cost > sweepable_cash:
                    continue

                proposals.append(
                    OrderProposal(
                        proposal_id=self._next_prop_id(ips.client_id, day),
                        client_id=ips.client_id,
                        day=day,
                        ticker=sweep_ticker,
                        side=OrderSide.BUY,
                        quantity=qty,
                        proposed_by="RebalanceAgent",
                        reason=f"Idle cash sweep into {sweep_ticker}",
                    )
                )
                sweepable_cash -= total_cost
                turnover_budget = max(ZERO, turnover_budget - worst_notional)
                proj_sector[spec.sector] = proj_sector.get(spec.sector, ZERO) + worst_notional
                if not spec.is_sovereign:
                    proj_issuer[spec.issuer] = proj_issuer.get(spec.issuer, ZERO) + worst_notional
                    proj_group[spec.associate_group] = proj_group.get(spec.associate_group, ZERO) + worst_notional

        return proposals
