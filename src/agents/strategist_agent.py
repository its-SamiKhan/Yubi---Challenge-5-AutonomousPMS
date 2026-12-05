"""Agent 2: Event-Driven Constrained Portfolio Strategist (SLSQP + Risk-Parity fallback)."""

from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
from scipy.optimize import minimize

from src.agents.regime_agent import RegimeSignal
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec
from src.domain.models import ClientIPS
from src.market.generator import MarketRegime


class StrategistAgent:
    """Computes IPS- and regime-tailored target weights using event-driven optimization."""

    def __init__(self, settings: SimulationSettings, universe: Dict[str, InstrumentSpec]) -> None:
        self.settings = settings
        self.universe = universe
        self.tickers = list(universe.keys())
        self.specs = [universe[t] for t in self.tickers]
        self.n_assets = len(self.tickers)
        self._cached_targets: Dict[str, Dict[str, float]] = {}
        self.optimization_calls: int = 0
        self.cache_hits: int = 0

    def _eligible_mask(self, ips: ClientIPS) -> List[int]:
        eligible: List[int] = []
        for idx, spec in enumerate(self.specs):
            if spec.risk_score > ips.max_asset_risk_score:
                continue
            if spec.ticker in ips.restricted_tickers:
                continue
            if spec.sector in ips.excluded_sectors:
                continue
            if ips.esg_only and not spec.is_esg_compliant:
                continue
            if spec.is_unlisted and (not ips.unlisted_debt_consent or ips.max_unlisted_debt_pct <= 0):
                continue
            eligible.append(idx)
        return eligible

    def get_target_weights(
        self,
        *,
        ips: ClientIPS,
        signal: RegimeSignal,
        force_recompute: bool = False,
    ) -> Dict[str, float]:
        """Return target portfolio weights (sum <= 1 - min_cash_reserve_pct).

        Event-driven cadence: solves SLSQP only on day 0, regime change, periodic
        rebalance interval, or explicit `force_recompute` (IPS downgrade / breach cure).
        """
        is_periodic = signal.day % self.settings.rebalance_interval_days == 0
        is_stress_shift = signal.regime_changed and signal.regime in (
            MarketRegime.CRASH,
            MarketRegime.CREDIT_STRESS,
        )
        if (
            not force_recompute
            and ips.client_id in self._cached_targets
            and not is_stress_shift
            and not is_periodic
            and signal.day > 0
        ):
            self.cache_hits += 1
            return self._cached_targets[ips.client_id]

        self.optimization_calls += 1
        eligible_idx = self._eligible_mask(ips)
        if not eligible_idx:
            targets = {t: 0.0 for t in self.tickers}
            self._cached_targets[ips.client_id] = targets
            return targets

        # Keep a 0.2% safety buffer above min_cash_reserve_pct for slippage/drift
        cash_floor = min(0.60, float(ips.min_cash_reserve_pct) + 0.002)
        investable_budget = max(0.0, 1.0 - cash_floor)

        k = len(eligible_idx)
        sub_specs = [self.specs[i] for i in eligible_idx]
        sub_mu = signal.expected_returns[eligible_idx]
        sub_cov = signal.cov_matrix[np.ix_(eligible_idx, eligible_idx)]

        # Apply 4% conservative cap buffer so discrete lot rounding stays strictly inside caps
        cap_buffer = 0.96
        issuer_cap = float(ips.max_single_issuer_pct) * cap_buffer
        sector_cap = float(ips.max_sector_pct) * cap_buffer
        group_cap = min(float(ips.max_associate_group_pct), 0.25) * cap_buffer
        unlisted_cap = (
            min(float(ips.max_unlisted_debt_pct), 0.10) * cap_buffer
            if ips.unlisted_debt_consent
            else 0.0
        )

        # Build upper bounds per eligible asset
        bounds: List[Tuple[float, float]] = []
        for s in sub_specs:
            ub = sector_cap
            if not s.is_sovereign:
                ub = min(ub, issuer_cap, group_cap)
            if s.is_unlisted:
                ub = min(ub, unlisted_cap)
            bounds.append((0.0, max(0.0, ub)))

        # Group constraints for sector, issuer, associate group, and unlisted debt
        constraints: List[dict] = []

        # Budget equality/inequality: target sum <= investable_budget (or sum of bounds if smaller)
        max_possible_sum = sum(ub for _, ub in bounds)
        target_sum = min(investable_budget, max_possible_sum * 0.98)
        constraints.append({"type": "ineq", "fun": lambda w, ts=target_sum: ts - float(np.sum(w))})
        constraints.append({"type": "ineq", "fun": lambda w, ts=target_sum: float(np.sum(w)) - ts * 0.95})

        # Sector caps
        sector_groups: Dict[str, List[int]] = {}
        issuer_groups: Dict[str, List[int]] = {}
        assoc_groups: Dict[str, List[int]] = {}
        unlisted_idx: List[int] = []

        for local_i, s in enumerate(sub_specs):
            sector_groups.setdefault(s.sector, []).append(local_i)
            if not s.is_sovereign:
                issuer_groups.setdefault(s.issuer, []).append(local_i)
                assoc_groups.setdefault(s.associate_group, []).append(local_i)
            if s.is_unlisted:
                unlisted_idx.append(local_i)

        for idxs in sector_groups.values():
            if len(idxs) > 1:
                constraints.append(
                    {"type": "ineq", "fun": lambda w, ix=idxs, c=sector_cap: c - float(np.sum(w[ix]))}
                )
        for idxs in issuer_groups.values():
            if len(idxs) > 1:
                constraints.append(
                    {"type": "ineq", "fun": lambda w, ix=idxs, c=issuer_cap: c - float(np.sum(w[ix]))}
                )
        for idxs in assoc_groups.values():
            if len(idxs) > 1:
                constraints.append(
                    {"type": "ineq", "fun": lambda w, ix=idxs, c=group_cap: c - float(np.sum(w[ix]))}
                )
        if unlisted_idx:
            constraints.append(
                {
                    "type": "ineq",
                    "fun": lambda w, ix=unlisted_idx, c=unlisted_cap: c - float(np.sum(w[ix])),
                }
            )

        # Warm-start from previous weights if available
        prev_full = self._cached_targets.get(ips.client_id)
        if prev_full is not None:
            w_prev = np.array([prev_full[self.tickers[i]] for i in eligible_idx], dtype=np.float64)
            s_prev = float(np.sum(w_prev))
            w0 = (w_prev / s_prev * target_sum) if s_prev > 1e-8 else np.full(k, target_sum / k)
        else:
            w_prev = np.full(k, target_sum / k)
            w0 = w_prev.copy()

        # Clip w0 inside bounds
        w0 = np.clip(w0, 0.0, np.array([ub for _, ub in bounds]))
        lam = ips.risk_aversion
        turnover_pen = 0.60 if signal.day > 0 else 0.0
        div_reg = 0.04  # Mild L2 weight-concentration regularization for diversified risk parity

        def obj(w: np.ndarray) -> float:
            ret = float(np.dot(w, sub_mu))
            var = float(w @ sub_cov @ w)
            turn = float(np.sum((w - w_prev) ** 2))
            conc = float(np.sum(w ** 2))
            return -ret + 0.5 * lam * var + turnover_pen * turn + div_reg * conc

        def grad(w: np.ndarray) -> np.ndarray:
            return -sub_mu + lam * (sub_cov @ w) + 2.0 * turnover_pen * (w - w_prev) + 2.0 * div_reg * w

        res = minimize(
            obj,
            w0,
            jac=grad,
            method="SLSQP",
            bounds=bounds,
            constraints=constraints,
            options={"maxiter": 60, "ftol": 1e-6},
        )

        w_opt = res.x if res.success and np.all(np.isfinite(res.x)) else w0

        # Post-solve safety projection: strictly guarantee every bucket <= cap
        w_opt = np.clip(w_opt, 0.0, np.array([ub for _, ub in bounds]))
        for idxs in issuer_groups.values():
            s_val = float(np.sum(w_opt[idxs]))
            if s_val > issuer_cap > 0:
                w_opt[idxs] *= issuer_cap / s_val
        for idxs in sector_groups.values():
            s_val = float(np.sum(w_opt[idxs]))
            if s_val > sector_cap > 0:
                w_opt[idxs] *= sector_cap / s_val
        for idxs in assoc_groups.values():
            s_val = float(np.sum(w_opt[idxs]))
            if s_val > group_cap > 0:
                w_opt[idxs] *= group_cap / s_val
        if unlisted_idx:
            s_val = float(np.sum(w_opt[unlisted_idx]))
            if s_val > unlisted_cap >= 0:
                w_opt[unlisted_idx] *= (unlisted_cap / s_val) if s_val > 0 else 0.0

        total_w = float(np.sum(w_opt))
        if total_w > investable_budget > 0:
            w_opt *= investable_budget / total_w

        targets = {t: 0.0 for t in self.tickers}
        for local_i, global_i in enumerate(eligible_idx):
            val = float(w_opt[local_i])
            targets[self.tickers[global_i]] = val if val >= 0.005 else 0.0

        self._cached_targets[ips.client_id] = targets
        return targets
