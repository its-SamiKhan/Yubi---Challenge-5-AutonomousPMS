"""Quantitative performance, risk, latency, and 10x scalability metrics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
import time
from typing import Any, Dict, List

import numpy as np

from src.agents.orchestrator import FleetSimulationResult, PortfolioOrchestrator
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec
from src.domain.client_factory import generate_client_profiles
from src.market.generator import generate_synthetic_market

RISK_FREE_ANNUAL = 0.06


@dataclass(frozen=True)
class PortfolioPerfMetrics:
    total_return_pct: float
    cagr_pct: float
    annual_vol_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    calmar_ratio: float
    tracking_error_pct: float


@dataclass(frozen=True)
class BenchmarkMetrics:
    num_clients: int
    horizon_days: int
    account_days: int
    risk_free_rate_pct: float
    initial_fleet_aum_inr: float
    final_fleet_aum_inr: float
    fleet_perf: PortfolioPerfMetrics
    benchmark_return_pct: float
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
    sim_wall_seconds: float
    throughput_acct_days_per_sec: float
    tick_latency_p50_ms: float
    tick_latency_p95_ms: float
    tick_latency_p99_ms: float
    scale_10x_clients: int
    scale_10x_days: int
    scale_10x_account_days: int
    scale_10x_wall_seconds: float
    scale_10x_throughput_acct_days_per_sec: float
    scale_10x_active_breaches: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_series_metrics(
    nav_series: List[float],
    benchmark_series: List[float] | None = None,
    risk_free_annual: float = RISK_FREE_ANNUAL,
) -> PortfolioPerfMetrics:
    arr = np.asarray(nav_series, dtype=np.float64)
    if len(arr) < 2:
        return PortfolioPerfMetrics(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    rets = np.diff(arr) / np.maximum(arr[:-1], 1e-9)
    n_days = len(rets)
    total_ret = float(arr[-1] / arr[0] - 1.0)
    cagr = float((arr[-1] / arr[0]) ** (252.0 / n_days) - 1.0)

    ann_vol = float(np.std(rets, ddof=1) * np.sqrt(252.0)) if n_days > 1 else 0.0
    rf_daily = risk_free_annual / 252.0
    excess = rets - rf_daily
    mean_excess_ann = float(np.mean(excess) * 252.0)

    sharpe = mean_excess_ann / ann_vol if ann_vol > 1e-9 else 0.0

    downside = np.minimum(excess, 0.0)
    downside_dev = float(np.sqrt(np.mean(downside ** 2)) * np.sqrt(252.0))
    sortino = mean_excess_ann / downside_dev if downside_dev > 1e-9 else 0.0

    running_peak = np.maximum.accumulate(arr)
    dd = arr / running_peak - 1.0
    max_dd = float(np.min(dd))
    calmar = cagr / abs(max_dd) if abs(max_dd) > 1e-9 else 0.0

    tracking_error = 0.0
    if benchmark_series is not None and len(benchmark_series) == len(nav_series):
        b_arr = np.asarray(benchmark_series, dtype=np.float64)
        b_rets = np.diff(b_arr) / np.maximum(b_arr[:-1], 1e-9)
        tracking_error = float(np.std(rets - b_rets, ddof=1) * np.sqrt(252.0))

    return PortfolioPerfMetrics(
        total_return_pct=round(total_ret * 100.0, 2),
        cagr_pct=round(cagr * 100.0, 2),
        annual_vol_pct=round(ann_vol * 100.0, 2),
        sharpe_ratio=round(sharpe, 3),
        sortino_ratio=round(sortino, 3),
        max_drawdown_pct=round(max_dd * 100.0, 2),
        calmar_ratio=round(calmar, 3),
        tracking_error_pct=round(tracking_error * 100.0, 2),
    )


def run_scalability_benchmark(
    universe: Dict[str, InstrumentSpec],
    base_settings: SimulationSettings,
    scale_clients: int = 500,
    scale_days: int = 100,
) -> Dict[str, Any]:
    """Run a 10x-client scalability micro-benchmark (500 accounts x 100 days = 50,000 account-days)."""
    scale_settings = base_settings.model_copy(
        update={
            "num_clients": scale_clients,
            "horizon_days": scale_days,
        }
    )
    clients = generate_client_profiles(num_clients=scale_clients, seed=base_settings.seed)
    market = generate_synthetic_market(universe, horizon_days=scale_days, seed=base_settings.seed + 7)
    orch = PortfolioOrchestrator(settings=scale_settings, universe=universe, clients=clients)

    t0 = time.perf_counter()
    res = orch.run(market=market)
    elapsed = time.perf_counter() - t0
    acct_days = scale_clients * scale_days

    return {
        "scale_clients": scale_clients,
        "scale_days": scale_days,
        "account_days": acct_days,
        "wall_seconds": round(elapsed, 3),
        "throughput_acct_days_per_sec": round(acct_days / max(elapsed, 1e-6), 1),
        "active_breaches": res.active_compliance_breaches,
        "all_chains_verified": res.all_chains_verified,
    }


def compute_fleet_metrics(
    result: FleetSimulationResult,
    scale_bench: Dict[str, Any] | None = None,
) -> BenchmarkMetrics:
    """Aggregate portfolio, latency, compliance, and 10x scalability telemetry."""
    perf = compute_series_metrics(result.fleet_nav_series, result.market.benchmark_index)
    bench_ret = (result.market.benchmark_index[-1] / result.market.benchmark_index[0] - 1.0) * 100.0

    lat = np.asarray(result.tick_latencies_ms, dtype=np.float64)
    p50 = float(np.percentile(lat, 50)) if len(lat) else 0.0
    p95 = float(np.percentile(lat, 95)) if len(lat) else 0.0
    p99 = float(np.percentile(lat, 99)) if len(lat) else 0.0

    acct_days = len(result.client_summaries) * result.market.horizon_days
    sb = scale_bench or {
        "scale_clients": 0,
        "scale_days": 0,
        "account_days": 0,
        "wall_seconds": 0.0,
        "throughput_acct_days_per_sec": 0.0,
        "active_breaches": 0,
    }

    return BenchmarkMetrics(
        num_clients=len(result.client_summaries),
        horizon_days=result.market.horizon_days,
        account_days=acct_days,
        risk_free_rate_pct=round(RISK_FREE_ANNUAL * 100.0, 2),
        initial_fleet_aum_inr=round(result.fleet_nav_series[0], 2),
        final_fleet_aum_inr=round(result.fleet_nav_series[-1], 2),
        fleet_perf=perf,
        benchmark_return_pct=round(bench_ret, 2),
        total_proposals=result.total_proposals,
        total_approved=result.total_approved,
        total_blocked=result.total_blocked,
        total_executed=result.total_executed,
        total_partial_fills=result.total_partial_fills,
        total_venue_rejects=result.total_venue_rejects,
        active_compliance_breaches=result.active_compliance_breaches,
        passive_drift_events=result.passive_drift_events,
        all_chains_verified=result.all_chains_verified,
        optimization_calls=result.optimization_calls,
        cache_hits=result.cache_hits,
        sim_wall_seconds=round(result.wall_time_seconds, 3),
        throughput_acct_days_per_sec=round(acct_days / max(result.wall_time_seconds, 1e-6), 1),
        tick_latency_p50_ms=round(p50, 3),
        tick_latency_p95_ms=round(p95, 3),
        tick_latency_p99_ms=round(p99, 3),
        scale_10x_clients=int(sb["scale_clients"]),
        scale_10x_days=int(sb["scale_days"]),
        scale_10x_account_days=int(sb["account_days"]),
        scale_10x_wall_seconds=float(sb["wall_seconds"]),
        scale_10x_throughput_acct_days_per_sec=float(sb["throughput_acct_days_per_sec"]),
        scale_10x_active_breaches=int(sb["active_breaches"]),
    )
