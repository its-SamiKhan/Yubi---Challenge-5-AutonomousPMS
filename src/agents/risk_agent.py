"""Agent 4: Pre-Screen VaR/CVaR Risk & Suitability Monitor."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List

import numpy as np

from src.agents.regime_agent import RegimeSignal
from src.config.universe import InstrumentSpec
from src.domain.models import ZERO, ClientIPS, OrderProposal, OrderSide, PortfolioState
from src.market.generator import MarketRegime


@dataclass(frozen=True)
class RiskReport:
    client_id: str
    day: int
    portfolio_var_95_daily: float
    portfolio_cvar_95_daily: float
    throttled_proposals: int
    approved_for_firewall: List[OrderProposal]


class RiskAgent:
    """Computes portfolio VaR/CVaR and screens risk-increasing orders during tail regimes."""

    def __init__(self, universe: Dict[str, InstrumentSpec]) -> None:
        self.universe = universe
        self.tickers = list(universe.keys())
        self._ticker_to_idx = {t: i for i, t in enumerate(self.tickers)}

    def screen_proposals(
        self,
        *,
        day: int,
        state: PortfolioState,
        ips: ClientIPS,
        proposals: List[OrderProposal],
        prices: Dict[str, Decimal],
        signal: RegimeSignal,
    ) -> RiskReport:
        nav = state.nav(prices)
        w = np.zeros(len(self.tickers), dtype=np.float64)
        if nav > ZERO:
            for t, qty in state.positions.items():
                if qty > 0 and t in self._ticker_to_idx:
                    px = prices.get(t, ZERO)
                    if px > ZERO and px.is_finite():
                        w[self._ticker_to_idx[t]] = float(qty * px / nav)

        ann_var = float(w @ signal.cov_matrix @ w)
        daily_vol = float(np.sqrt(max(ann_var, 0.0) / 252.0))
        # Normal 95% VaR (1.645 sigma) and CVaR (2.063 sigma)
        var_95 = 1.6449 * daily_vol
        cvar_95 = 2.0627 * daily_vol

        # Daily volatility ceiling derived from client's target_volatility
        max_daily_cvar = 2.0627 * (ips.target_volatility / np.sqrt(252.0)) * 1.45

        filtered: List[OrderProposal] = []
        throttled = 0
        for prop in proposals:
            spec = self.universe.get(prop.ticker)
            if (
                prop.side == OrderSide.BUY
                and signal.regime == MarketRegime.CRASH
                and spec is not None
                and spec.risk_score >= 7
                and cvar_95 > max_daily_cvar
            ):
                throttled += 1
                continue
            filtered.append(prop)

        return RiskReport(
            client_id=ips.client_id,
            day=day,
            portfolio_var_95_daily=round(var_95, 6),
            portfolio_cvar_95_daily=round(cvar_95, 6),
            throttled_proposals=throttled,
            approved_for_firewall=filtered,
        )
