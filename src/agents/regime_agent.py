"""Agent 1: Causal Market Regime Detector & EWMA Covariance Estimator."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List

import numpy as np

from src.config.universe import AssetClass, InstrumentSpec
from src.market.generator import MarketRegime


@dataclass(frozen=True)
class RegimeSignal:
    day: int
    regime: MarketRegime
    prev_regime: MarketRegime
    regime_changed: bool
    equity_vol_20d: float
    equity_drawdown_60d: float
    credit_spread_15d: float
    expected_returns: np.ndarray  # annualized mu vector aligned with tickers
    cov_matrix: np.ndarray        # annualized positive-definite covariance matrix


class RegimeAgent:
    """Detects BULL / HIGH_VOL / CRASH / CREDIT_STRESS causally without lookahead."""

    def __init__(self, universe: Dict[str, InstrumentSpec], ewma_decay: float = 0.94) -> None:
        self.universe = universe
        self.tickers = list(universe.keys())
        self.specs = [universe[t] for t in self.tickers]
        self.n_assets = len(self.tickers)
        self.ewma_decay = ewma_decay

        self._eq_indices = [i for i, s in enumerate(self.specs) if s.asset_class == AssetClass.EQUITY]
        self._credit_indices = [
            i
            for i, s in enumerate(self.specs)
            if s.asset_class in (AssetClass.CORP_BOND_AA, AssetClass.UNLISTED_IG_DEBT)
        ]
        self._gsec_idx = next(
            (i for i, s in enumerate(self.specs) if s.asset_class == AssetClass.SOVEREIGN_BOND), 0
        )

        self._base_mu = np.array([s.expected_annual_return for s in self.specs], dtype=np.float64)
        base_sigma = np.array([s.annual_volatility for s in self.specs], dtype=np.float64)
        self._base_cov = np.diag(base_sigma ** 2)
        self._ewma_cov = self._base_cov.copy()
        self._price_history: List[np.ndarray] = []
        self._return_history: List[np.ndarray] = []
        self._current_regime = MarketRegime.BULL
        self._pending_regime: MarketRegime | None = None
        self._pending_streak: int = 0

    def step(self, day: int, prices: Dict[str, Decimal]) -> RegimeSignal:
        """Observe day's prices (ignoring corrupt/non-positive entries) and emit RegimeSignal."""
        if not self._price_history:
            vec = np.array([float(prices.get(t, self.specs[i].initial_price)) for i, t in enumerate(self.tickers)])
            vec = np.maximum(vec, 1.0)
            self._price_history.append(vec)
            return RegimeSignal(
                day=day,
                regime=MarketRegime.BULL,
                prev_regime=MarketRegime.BULL,
                regime_changed=False,
                equity_vol_20d=0.14,
                equity_drawdown_60d=0.0,
                credit_spread_15d=0.0,
                expected_returns=self._base_mu.copy(),
                cov_matrix=self._ewma_cov.copy(),
            )

        prev_vec = self._price_history[-1]
        cur_vec = prev_vec.copy()
        for i, t in enumerate(self.tickers):
            px = prices.get(t)
            if px is not None and isinstance(px, Decimal) and px.is_finite() and px > Decimal("0"):
                val = float(px)
                # Ignore extreme corrupt spikes (>45% single-day jump) in EWMA covariance
                if abs(val - prev_vec[i]) / prev_vec[i] <= 0.45:
                    cur_vec[i] = val

        ret_vec = np.log(np.maximum(cur_vec, 1e-6) / np.maximum(prev_vec, 1e-6))
        self._price_history.append(cur_vec)
        self._return_history.append(ret_vec)
        if len(self._price_history) > 90:
            self._price_history = self._price_history[-90:]
        if len(self._return_history) > 90:
            self._return_history = self._return_history[-90:]

        # Update EWMA annualized covariance
        ann_outer = np.outer(ret_vec, ret_vec) * 252.0
        self._ewma_cov = self.ewma_decay * self._ewma_cov + (1.0 - self.ewma_decay) * ann_outer
        # Shrink 25% toward diagonal prior for numerical stability
        cov_stable = 0.75 * self._ewma_cov + 0.25 * self._base_cov

        # Realized equity vol (20d), drawdown (60d), and 15d credit spread proxy
        rets_arr = np.array(self._return_history[-20:])
        eq_rets = rets_arr[:, self._eq_indices].mean(axis=1) if self._eq_indices else rets_arr.mean(axis=1)
        eq_vol_20d = float(np.std(eq_rets, ddof=1) * np.sqrt(252.0)) if len(eq_rets) >= 3 else 0.14

        px_arr = np.array(self._price_history[-60:])
        eq_index = px_arr[:, self._eq_indices].mean(axis=1) if self._eq_indices else px_arr.mean(axis=1)
        peak = np.maximum.accumulate(eq_index)
        eq_dd_60d = float(eq_index[-1] / peak[-1] - 1.0)
        eq_ret_5d = float(eq_index[-1] / eq_index[max(0, len(eq_index) - 6)] - 1.0)
        eq_ret_10d = float(eq_index[-1] / eq_index[max(0, len(eq_index) - 11)] - 1.0)
        eq_ret_15d = float(eq_index[-1] / eq_index[max(0, len(eq_index) - 16)] - 1.0)

        credit_spread_15d = 0.0
        if self._credit_indices and len(self._return_history) >= 5:
            win = np.array(self._return_history[-15:])
            cred_cum = float(win[:, self._credit_indices].mean(axis=1).sum())
            gsec_cum = float(win[:, self._gsec_idx].sum())
            credit_spread_15d = cred_cum - gsec_cum

        prev_regime = self._current_regime
        # Candidate regime detection with hysteresis confirmation window to prevent whipsaw
        if eq_ret_5d <= -0.065 or eq_ret_15d <= -0.10 or (eq_dd_60d <= -0.14 and eq_ret_10d < -0.01):
            candidate = MarketRegime.CRASH
        elif credit_spread_15d <= -0.012 or (prev_regime == MarketRegime.CREDIT_STRESS and credit_spread_15d <= -0.007):
            candidate = MarketRegime.CREDIT_STRESS
        elif eq_vol_20d >= 0.220 or (prev_regime == MarketRegime.HIGH_VOL and eq_vol_20d >= 0.195):
            candidate = MarketRegime.HIGH_VOL
        else:
            candidate = MarketRegime.BULL

        if candidate == prev_regime:
            self._pending_regime = None
            self._pending_streak = 0
            new_regime = prev_regime
        else:
            # Enter CRASH immediately on acute shock; require 3 consecutive days for all other transitions
            required_days = 1 if candidate == MarketRegime.CRASH else 3
            if self._pending_regime == candidate:
                self._pending_streak += 1
            else:
                self._pending_regime = candidate
                self._pending_streak = 1

            if self._pending_streak >= required_days:
                new_regime = candidate
                self._pending_regime = None
                self._pending_streak = 0
            else:
                new_regime = prev_regime

        self._current_regime = new_regime

        # Institutional tactical tilts: moderate risk smoothly in stress without liquidating 100% of equities at the trough
        mu_adj = self._base_mu.copy()
        for i, s in enumerate(self.specs):
            if new_regime == MarketRegime.CRASH:
                if s.asset_class == AssetClass.EQUITY:
                    mu_adj[i] *= 0.78
                elif s.asset_class in (AssetClass.SOVEREIGN_BOND, AssetClass.GOLD, AssetClass.LIQUID_CASH_FUND):
                    mu_adj[i] += 0.015
            elif new_regime == MarketRegime.CREDIT_STRESS:
                if s.asset_class in (AssetClass.UNLISTED_IG_DEBT, AssetClass.CORP_BOND_AA):
                    mu_adj[i] *= 0.72
                elif s.asset_class in (AssetClass.SOVEREIGN_BOND, AssetClass.LIQUID_CASH_FUND):
                    mu_adj[i] += 0.010
            elif new_regime == MarketRegime.HIGH_VOL:
                if s.asset_class == AssetClass.EQUITY:
                    mu_adj[i] *= 0.92

        return RegimeSignal(
            day=day,
            regime=new_regime,
            prev_regime=prev_regime,
            regime_changed=(new_regime != prev_regime),
            equity_vol_20d=eq_vol_20d,
            equity_drawdown_60d=eq_dd_60d,
            credit_spread_15d=credit_spread_15d,
            expected_returns=mu_adj,
            cov_matrix=cov_stable,
        )
