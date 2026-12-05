"""Out-of-sample multi-regime stochastic market generator (regime-switching correlated GBM)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Optional

import numpy as np

from src.config.universe import AssetClass, InstrumentSpec
from src.domain.models import q_money


class MarketRegime(str, Enum):
    BULL = "BULL"
    HIGH_VOL = "HIGH_VOL"
    CRASH = "CRASH"
    CREDIT_STRESS = "CREDIT_STRESS"


@dataclass(frozen=True)
class MarketSeries:
    """Complete daily price paths and realized regimes for simulation and evaluation."""

    horizon_days: int
    tickers: List[str]
    prices_by_day: List[Dict[str, Decimal]]  # length = horizon_days + 1 (day 0 .. horizon_days)
    true_regimes: List[MarketRegime]
    benchmark_index: List[float]  # 100.0 base equal-weighted liquid benchmark


# Markov transition matrix across [BULL, HIGH_VOL, CRASH, CREDIT_STRESS]
_REGIME_ORDER = [
    MarketRegime.BULL,
    MarketRegime.HIGH_VOL,
    MarketRegime.CRASH,
    MarketRegime.CREDIT_STRESS,
]
_TRANSITION_MATRIX = np.array(
    [
        [0.972, 0.020, 0.003, 0.005],  # BULL
        [0.060, 0.900, 0.025, 0.015],  # HIGH_VOL
        [0.040, 0.140, 0.790, 0.030],  # CRASH
        [0.050, 0.080, 0.020, 0.850],  # CREDIT_STRESS
    ],
    dtype=np.float64,
)


def _build_correlation_matrix(specs: List[InstrumentSpec]) -> np.ndarray:
    n = len(specs)
    corr = np.eye(n, dtype=np.float64)
    for i in range(n):
        for j in range(i + 1, n):
            ai, aj = specs[i].asset_class, specs[j].asset_class
            if ai == AssetClass.EQUITY and aj == AssetClass.EQUITY:
                c = 0.65 if specs[i].sector == specs[j].sector else 0.48
            elif ai in (AssetClass.SOVEREIGN_BOND, AssetClass.CORP_BOND_AAA, AssetClass.CORP_BOND_AA, AssetClass.UNLISTED_IG_DEBT) and aj in (
                AssetClass.SOVEREIGN_BOND,
                AssetClass.CORP_BOND_AAA,
                AssetClass.CORP_BOND_AA,
                AssetClass.UNLISTED_IG_DEBT,
            ):
                c = 0.55
            elif (ai == AssetClass.GOLD and aj == AssetClass.EQUITY) or (aj == AssetClass.GOLD and ai == AssetClass.EQUITY):
                c = -0.18
            elif (ai == AssetClass.SOVEREIGN_BOND and aj == AssetClass.EQUITY) or (aj == AssetClass.SOVEREIGN_BOND and ai == AssetClass.EQUITY):
                c = -0.10
            else:
                c = 0.12
            corr[i, j] = c
            corr[j, i] = c
    # Ensure positive-definiteness via eigenvalue floor
    eigvals, eigvecs = np.linalg.eigh(corr)
    eigvals = np.maximum(eigvals, 1e-4)
    pd_corr = eigvecs @ np.diag(eigvals) @ eigvecs.T
    d = np.sqrt(np.diag(pd_corr))
    return pd_corr / np.outer(d, d)


def generate_synthetic_market(
    universe: Dict[str, InstrumentSpec],
    horizon_days: int = 504,
    seed: int = 42,
    crash_shock_day: Optional[int] = None,
    crash_shock_magnitude: float = -0.35,
) -> MarketSeries:
    """Generate correlated multi-regime asset paths with optional deterministic crash injection."""
    rng = np.random.default_rng(seed)
    tickers = list(universe.keys())
    specs = [universe[t] for t in tickers]
    n_assets = len(tickers)

    corr = _build_correlation_matrix(specs)
    chol = np.linalg.cholesky(corr)

    base_mu = np.array([s.expected_annual_return for s in specs], dtype=np.float64)
    base_sigma = np.array([s.annual_volatility for s in specs], dtype=np.float64)
    asset_classes = [s.asset_class for s in specs]

    dt = 1.0 / 252.0
    sqrt_dt = np.sqrt(dt)

    prices_float = np.zeros((horizon_days + 1, n_assets), dtype=np.float64)
    prices_float[0] = np.array([float(s.initial_price) for s in specs], dtype=np.float64)
    # Par accrual curve for fixed-income Ornstein-Uhlenbeck spread mean reversion
    fi_classes = {
        AssetClass.SOVEREIGN_BOND,
        AssetClass.CORP_BOND_AAA,
        AssetClass.CORP_BOND_AA,
        AssetClass.UNLISTED_IG_DEBT,
        AssetClass.LIQUID_CASH_FUND,
    }
    fi_par_curve = prices_float[0].copy()

    regimes: List[MarketRegime] = [MarketRegime.BULL]
    regime_idx = 0

    for day in range(1, horizon_days + 1):
        # Regime transition
        if crash_shock_day is not None and crash_shock_day <= day < crash_shock_day + 12:
            regime_idx = 2  # CRASH
        else:
            regime_idx = int(rng.choice(len(_REGIME_ORDER), p=_TRANSITION_MATRIX[regime_idx]))

        regime = _REGIME_ORDER[regime_idx]
        regimes.append(regime)

        # Regime-conditioned drift & volatility multipliers
        mu_day = base_mu.copy()
        sigma_day = base_sigma.copy()

        for i, ac in enumerate(asset_classes):
            if regime == MarketRegime.BULL:
                if ac == AssetClass.EQUITY:
                    mu_day[i] *= 1.12
            elif regime == MarketRegime.HIGH_VOL:
                sigma_day[i] *= 1.50 if ac == AssetClass.EQUITY else 1.20
                if ac == AssetClass.EQUITY:
                    mu_day[i] *= 0.55
            elif regime == MarketRegime.CRASH:
                if ac == AssetClass.EQUITY:
                    mu_day[i] = -0.38 - 0.03 * (specs[i].risk_score - 5)
                    sigma_day[i] *= 2.20
                elif ac == AssetClass.GOLD:
                    mu_day[i] = 0.18
                    sigma_day[i] *= 1.25
                elif ac == AssetClass.SOVEREIGN_BOND:
                    mu_day[i] = 0.095
                elif ac in (AssetClass.CORP_BOND_AA, AssetClass.UNLISTED_IG_DEBT):
                    mu_day[i] = 0.02
                    sigma_day[i] *= 1.60
            elif regime == MarketRegime.CREDIT_STRESS:
                if ac == AssetClass.UNLISTED_IG_DEBT:
                    mu_day[i] = 0.01
                    sigma_day[i] *= 1.90
                elif ac in (AssetClass.CORP_BOND_AA, AssetClass.CORP_BOND_AAA):
                    mu_day[i] = 0.03 if ac == AssetClass.CORP_BOND_AA else 0.06
                    sigma_day[i] *= 1.60
                elif ac == AssetClass.EQUITY:
                    mu_day[i] *= 0.65
                    sigma_day[i] *= 1.35
                elif ac == AssetClass.SOVEREIGN_BOND:
                    mu_day[i] = 0.088

        z = rng.standard_normal(n_assets)
        eps = chol @ z
        log_ret = (mu_day - 0.5 * sigma_day ** 2) * dt + sigma_day * sqrt_dt * eps

        # Mean-reverting spread pull for fixed-income instruments so bond prices track coupon accrual realistically
        for i, ac in enumerate(asset_classes):
            if ac in fi_classes:
                fi_par_curve[i] *= np.exp(base_mu[i] * dt)
                spread_dev = np.log(max(prices_float[day - 1, i], 1.0) / fi_par_curve[i])
                kappa = 2.0 if ac == AssetClass.LIQUID_CASH_FUND else 1.4
                log_ret[i] -= kappa * spread_dev * dt

        # Explicit stress shock (e.g. -35% crash over 5 trading days)
        if crash_shock_day is not None and crash_shock_day <= day < crash_shock_day + 5:
            daily_shock = np.log1p(crash_shock_magnitude) / 5.0
            for i, ac in enumerate(asset_classes):
                if ac == AssetClass.EQUITY:
                    log_ret[i] += daily_shock
                elif ac == AssetClass.UNLISTED_IG_DEBT:
                    log_ret[i] += daily_shock * 0.25

        # Bound single-tick normal simulation moves safely away from corrupt-data tripwire
        log_ret = np.clip(log_ret, -0.22, 0.22)
        prices_float[day] = np.maximum(prices_float[day - 1] * np.exp(log_ret), 1.0)

    prices_by_day: List[Dict[str, Decimal]] = []
    benchmark_index: List[float] = [100.0]

    # Benchmark: 50% top liquid equities + 50% sovereign/AAA bonds
    bench_weights = np.zeros(n_assets, dtype=np.float64)
    eq_idx = [i for i, s in enumerate(specs) if s.asset_class == AssetClass.EQUITY and s.is_esg_compliant]
    fi_idx = [i for i, s in enumerate(specs) if s.asset_class in (AssetClass.SOVEREIGN_BOND, AssetClass.CORP_BOND_AAA)]
    for i in eq_idx:
        bench_weights[i] = 0.50 / max(len(eq_idx), 1)
    for i in fi_idx:
        bench_weights[i] = 0.50 / max(len(fi_idx), 1)

    for day in range(horizon_days + 1):
        row = {
            tickers[i]: max(Decimal("1.00"), q_money(Decimal(f"{prices_float[day, i]:.4f}")))
            for i in range(n_assets)
        }
        prices_by_day.append(row)
        if day > 0:
            daily_rets = prices_float[day] / prices_float[day - 1] - 1.0
            bench_ret = float(np.dot(bench_weights, daily_rets))
            benchmark_index.append(benchmark_index[-1] * (1.0 + bench_ret))

    return MarketSeries(
        horizon_days=horizon_days,
        tickers=tickers,
        prices_by_day=prices_by_day,
        true_regimes=regimes,
        benchmark_index=benchmark_index,
    )
