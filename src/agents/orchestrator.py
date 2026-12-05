"""Deterministic multi-agent orchestrator executing across 50 accounts x 504 trading days."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import time
from typing import Dict, List, Optional, Tuple

from src.agents.base import AgentMessage, MessageBus
from src.agents.rebalance_agent import RebalanceAgent
from src.agents.regime_agent import RegimeAgent
from src.agents.risk_agent import RiskAgent
from src.agents.strategist_agent import StrategistAgent
from src.compliance.firewall import PreTradeComplianceFirewall
from src.compliance.rules import compute_exposures
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec, build_default_universe
from src.domain.client_factory import generate_client_profiles
from src.domain.ledger import AuditLedger
from src.domain.models import ZERO, ClientIPS, ComplianceDecision, OrderSide, TradeExecution
from src.execution.simulator import ExecutionSimulator
from src.market.generator import MarketRegime, MarketSeries, generate_synthetic_market


@dataclass
class ClientRunSummary:
    client_id: str
    ips: ClientIPS
    nav_series: List[float]
    final_nav: Decimal
    final_cash: Decimal
    total_trades: int
    blocked_proposals: int
    active_breaches: int
    passive_drift_events: int
    total_turnover_notional: Decimal
    total_fees: Decimal
    final_positions: Dict[str, Decimal]
    target_weights: Dict[str, float]


@dataclass
class FleetSimulationResult:
    settings: SimulationSettings
    market: MarketSeries
    detected_regimes: List[MarketRegime]
    ledgers: Dict[str, AuditLedger]
    client_summaries: Dict[str, ClientRunSummary]
    fleet_nav_series: List[float]
    tick_latencies_ms: List[float]
    total_proposals: int
    total_approved: int
    total_blocked: int
    total_executed: int
    total_partial_fills: int
    total_venue_rejects: int
    active_compliance_breaches: int
    passive_drift_events: int
    all_chains_verified: bool
    optimization_calls: int
    cache_hits: int
    bus_messages_published: int
    wall_time_seconds: float
    recent_decisions: List[ComplianceDecision] = field(default_factory=list)
    recent_executions: List[TradeExecution] = field(default_factory=list)


class PortfolioOrchestrator:
    """Coordinates Regime -> Strategist -> Rebalance -> Risk -> Firewall -> Execution."""

    def __init__(
        self,
        settings: Optional[SimulationSettings] = None,
        universe: Optional[Dict[str, InstrumentSpec]] = None,
        clients: Optional[List[ClientIPS]] = None,
    ) -> None:
        self.settings = settings or SimulationSettings()
        self.universe = universe or build_default_universe()
        self.clients = clients or generate_client_profiles(
            num_clients=self.settings.num_clients, seed=self.settings.seed
        )
        self.firewall = PreTradeComplianceFirewall(self.settings, self.universe)
        self.simulator = ExecutionSimulator(
            self.settings, self.universe, self.firewall, seed=self.settings.seed
        )
        self.bus = MessageBus()
        self.regime_agent = RegimeAgent(self.universe)
        self.strategist_agent = StrategistAgent(self.settings, self.universe)
        self.rebalance_agent = RebalanceAgent(self.settings, self.universe)
        self.risk_agent = RiskAgent(self.universe)

    def _audit_active_breaches(
        self,
        *,
        ledger: AuditLedger,
        ips: ClientIPS,
        prices: Dict[str, Decimal],
        executed_buys_today: List[str],
    ) -> Tuple[int, int]:
        """Count active breaches (must be 0!) vs passive market drift events."""
        active = 0
        passive = 0
        state = ledger.state

        if state.cash < ZERO:
            active += 1
        nav = state.nav(prices)
        if nav <= ZERO:
            return active + 1, passive

        # If a BUY executed today and post-trade cash fell below reserve floor -> active breach
        if executed_buys_today and state.cash < ips.min_cash_reserve_pct * nav:
            active += 1

        exposures = compute_exposures(state, prices, self.universe)
        for ticker, qty in state.positions.items():
            if qty <= 0:
                continue
            spec = self.universe[ticker]
            bought_today = ticker in executed_buys_today
            if bought_today:
                if spec.risk_score > ips.max_asset_risk_score:
                    active += 1
                if spec.sector in ips.excluded_sectors or ticker in ips.restricted_tickers:
                    active += 1
                if ips.esg_only and not spec.is_esg_compliant:
                    active += 1

        # Concentration checks: if an asset in the breached bucket was bought today -> active breach; else passive drift
        for issuer, val in exposures["issuer"].items():
            if val / nav > ips.max_single_issuer_pct:
                if any(self.universe[t].issuer == issuer for t in executed_buys_today):
                    active += 1
                else:
                    passive += 1
        for sector, val in exposures["sector"].items():
            if val / nav > ips.max_sector_pct:
                if any(self.universe[t].sector == sector for t in executed_buys_today):
                    active += 1
                else:
                    passive += 1
        for grp, val in exposures["group"].items():
            if val / nav > min(ips.max_associate_group_pct, Decimal("0.25")):
                if any(self.universe[t].associate_group == grp for t in executed_buys_today):
                    active += 1
                else:
                    passive += 1
        unlisted_cap = min(ips.max_unlisted_debt_pct, Decimal("0.10")) if ips.unlisted_debt_consent else ZERO
        if exposures["unlisted"]["UNLISTED_IG_DEBT"] / nav > unlisted_cap:
            if any(self.universe[t].is_unlisted for t in executed_buys_today):
                active += 1
            else:
                passive += 1

        return active, passive

    def run(
        self,
        *,
        market: Optional[MarketSeries] = None,
        ips_overrides: Optional[Dict[Tuple[int, str], ClientIPS]] = None,
    ) -> FleetSimulationResult:
        """Execute the full simulation across all clients and trading days."""
        t_start = time.perf_counter()
        if market is None:
            market = generate_synthetic_market(
                self.universe,
                horizon_days=self.settings.horizon_days,
                seed=self.settings.seed,
            )

        ledgers: Dict[str, AuditLedger] = {
            c.client_id: AuditLedger(c.client_id, c.initial_corpus) for c in self.clients
        }
        ips_map: Dict[str, ClientIPS] = {c.client_id: c for c in self.clients}
        nav_series: Dict[str, List[float]] = {c.client_id: [] for c in self.clients}
        client_stats: Dict[str, dict] = {
            c.client_id: {
                "trades": 0,
                "blocked": 0,
                "active_breaches": 0,
                "passive_drift": 0,
                "turnover": ZERO,
                "fees": ZERO,
            }
            for c in self.clients
        }
        latest_targets: Dict[str, Dict[str, float]] = {c.client_id: {} for c in self.clients}

        detected_regimes: List[MarketRegime] = []
        fleet_nav_series: List[float] = []
        tick_latencies_ms: List[float] = []
        recent_decisions: List[ComplianceDecision] = []
        recent_executions: List[TradeExecution] = []

        total_proposals = 0
        total_approved = 0
        total_blocked = 0
        total_executed = 0
        total_partial_fills = 0
        total_venue_rejects = 0
        active_breaches_total = 0
        passive_drift_total = 0

        for day in range(market.horizon_days + 1):
            tick_t0 = time.perf_counter_ns()
            prices = market.prices_by_day[day]
            prev_prices = market.prices_by_day[day - 1] if day > 0 else None

            signal = self.regime_agent.step(day, prices)
            detected_regimes.append(signal.regime)

            if signal.regime_changed or day == 0:
                self.bus.publish(
                    AgentMessage(
                        day=day,
                        sender="RegimeAgent",
                        recipient="StrategistAgent",
                        topic="REGIME_SIGNAL",
                        payload={"regime": signal.regime.value, "eq_vol": round(signal.equity_vol_20d, 4)},
                    )
                )

            fleet_nav_day = ZERO

            for client_id, ledger in ledgers.items():
                force_reopt = False
                if ips_overrides and (day, client_id) in ips_overrides:
                    ips_map[client_id] = ips_overrides[(day, client_id)]
                    ledger.record_ips_update(day, prices, "Mid-horizon IPS constraint update")
                    force_reopt = True

                ips = ips_map[client_id]
                targets = self.strategist_agent.get_target_weights(
                    ips=ips, signal=signal, force_recompute=force_reopt
                )
                latest_targets[client_id] = targets

                proposals = self.rebalance_agent.generate_proposals(
                    day=day,
                    state=ledger.state,
                    ips=ips,
                    target_weights=targets,
                    prices=prices,
                    regime=signal.regime,
                    regime_changed=signal.regime_changed or force_reopt,
                )

                executed_buys_today: List[str] = []
                if proposals:
                    risk_report = self.risk_agent.screen_proposals(
                        day=day,
                        state=ledger.state,
                        ips=ips,
                        proposals=proposals,
                        prices=prices,
                        signal=signal,
                    )
                    screened = risk_report.approved_for_firewall
                    total_proposals += len(screened)

                    if screened:
                        # Two-phase tick settlement: execute & settle SELLs before validating BUYs
                        # so partial fills or venue rejects can never over-commit cash reserves.
                        sell_props = [p for p in screened if p.side == OrderSide.SELL]
                        buy_props = [p for p in screened if p.side == OrderSide.BUY]

                        for phase_props in (sell_props, buy_props):
                            if not phase_props:
                                continue
                            decisions = self.firewall.evaluate_batch(
                                ledger=ledger,
                                ips=ips,
                                proposals=phase_props,
                                prices=prices,
                                prev_prices=prev_prices,
                            )
                            for dec in decisions:
                                if len(recent_decisions) >= 500:
                                    recent_decisions.pop(0)
                                recent_decisions.append(dec)

                                if dec.approved and dec.approved_order is not None:
                                    total_approved += 1
                                    execution = self.simulator.execute(dec.approved_order, regime=signal.regime)
                                    ledger.apply_execution(execution, prices)
                                    if len(recent_executions) >= 500:
                                        recent_executions.pop(0)
                                    recent_executions.append(execution)

                                    if execution.status == "REJECTED_BY_VENUE":
                                        total_venue_rejects += 1
                                    else:
                                        total_executed += 1
                                        client_stats[client_id]["trades"] += 1
                                        client_stats[client_id]["turnover"] += execution.gross_notional
                                        client_stats[client_id]["fees"] += execution.fees
                                        if execution.status == "PARTIAL_FILL":
                                            total_partial_fills += 1
                                        if execution.side == OrderSide.BUY and execution.filled_qty > 0:
                                            executed_buys_today.append(execution.ticker)
                                else:
                                    total_blocked += 1
                                    client_stats[client_id]["blocked"] += 1

                act_b, pas_b = self._audit_active_breaches(
                    ledger=ledger,
                    ips=ips,
                    prices=prices,
                    executed_buys_today=executed_buys_today,
                )
                active_breaches_total += act_b
                passive_drift_total += pas_b
                client_stats[client_id]["active_breaches"] += act_b
                client_stats[client_id]["passive_drift"] += pas_b

                cur_nav = ledger.state.nav(prices)
                nav_series[client_id].append(float(cur_nav))
                fleet_nav_day += cur_nav

            fleet_nav_series.append(float(fleet_nav_day))
            tick_ms = (time.perf_counter_ns() - tick_t0) / 1_000_000.0
            tick_latencies_ms.append(tick_ms)

        all_chains_verified = all(ledger.verify_chain() for ledger in ledgers.values())
        final_prices = market.prices_by_day[-1]

        client_summaries: Dict[str, ClientRunSummary] = {}
        for cid, ledger in ledgers.items():
            st = client_stats[cid]
            client_summaries[cid] = ClientRunSummary(
                client_id=cid,
                ips=ips_map[cid],
                nav_series=nav_series[cid],
                final_nav=ledger.state.nav(final_prices),
                final_cash=ledger.state.cash,
                total_trades=st["trades"],
                blocked_proposals=st["blocked"],
                active_breaches=st["active_breaches"],
                passive_drift_events=st["passive_drift"],
                total_turnover_notional=st["turnover"],
                total_fees=st["fees"],
                final_positions=dict(ledger.state.positions),
                target_weights=latest_targets[cid],
            )

        wall_seconds = time.perf_counter() - t_start

        return FleetSimulationResult(
            settings=self.settings,
            market=market,
            detected_regimes=detected_regimes,
            ledgers=ledgers,
            client_summaries=client_summaries,
            fleet_nav_series=fleet_nav_series,
            tick_latencies_ms=tick_latencies_ms,
            total_proposals=total_proposals,
            total_approved=total_approved,
            total_blocked=total_blocked,
            total_executed=total_executed,
            total_partial_fills=total_partial_fills,
            total_venue_rejects=total_venue_rejects,
            active_compliance_breaches=active_breaches_total,
            passive_drift_events=passive_drift_total,
            all_chains_verified=all_chains_verified,
            optimization_calls=self.strategist_agent.optimization_calls,
            cache_hits=self.strategist_agent.cache_hits,
            bus_messages_published=self.bus.total_published,
            wall_time_seconds=wall_seconds,
            recent_decisions=recent_decisions,
            recent_executions=recent_executions,
        )
