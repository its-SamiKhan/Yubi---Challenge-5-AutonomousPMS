"""JSON export and Rich CLI dashboard reporting for simulation & benchmark runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.analytics.metrics import BenchmarkMetrics


def export_report_json(metrics: BenchmarkMetrics, output_path: Path, extra: Dict[str, Any] | None = None) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = metrics.to_dict()
    if extra:
        payload.update(extra)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def render_rich_summary(metrics: BenchmarkMetrics, report_path: Path, total_e2e_seconds: float) -> None:
    console = Console()
    console.print(
        Panel.fit(
            "[bold cyan]Yubi Problem 5 — Autonomous Portfolio Management System[/bold cyan]\n"
            f"50 Heterogeneous PMS Accounts × {metrics.horizon_days} Trading Days "
            f"({metrics.account_days:,} account-days)",
            border_style="cyan",
        )
    )

    perf = Table(title="Fleet Financial & Compliance Summary", show_header=True, header_style="bold magenta")
    perf.add_column("Metric", style="white")
    perf.add_column("Measured Value", style="bold green", justify="right")

    perf.add_row("Initial Fleet AUM (INR)", f"₹{metrics.initial_fleet_aum_inr:,.2f}")
    perf.add_row("Final Fleet AUM (INR)", f"₹{metrics.final_fleet_aum_inr:,.2f}")
    perf.add_row("Fleet Total Return / CAGR", f"{metrics.fleet_perf.total_return_pct:.2f}% / {metrics.fleet_perf.cagr_pct:.2f}%")
    perf.add_row("Benchmark Return (50/50 Index)", f"{metrics.benchmark_return_pct:.2f}%")
    perf.add_row(f"Sharpe / Sortino / Calmar (rf={metrics.risk_free_rate_pct:.1f}%)", f"{metrics.fleet_perf.sharpe_ratio:.3f} / {metrics.fleet_perf.sortino_ratio:.3f} / {metrics.fleet_perf.calmar_ratio:.3f}")
    perf.add_row("Max Drawdown / Tracking Error", f"{metrics.fleet_perf.max_drawdown_pct:.2f}% / {metrics.fleet_perf.tracking_error_pct:.2f}%")
    perf.add_row("Executed Trades (Partial / Reject)", f"{metrics.total_executed:,} ({metrics.total_partial_fills} / {metrics.total_venue_rejects})")
    perf.add_row("Blocked Unsuitable Proposals", f"{metrics.total_blocked:,}")
    perf.add_row("Active Compliance Breaches", f"[bold green]{metrics.active_compliance_breaches}[/bold green]")
    perf.add_row("Passive Drift Events Cured/Tracked", f"{metrics.passive_drift_events:,}")
    perf.add_row("SHA-256 Hash-Chain Verified (All 50)", "PASS (100%)" if metrics.all_chains_verified else "[red]FAIL[/red]")
    console.print(perf)

    lat = Table(title="Latency, Event-Driven Cache & 10x Scalability", show_header=True, header_style="bold blue")
    lat.add_column("Telemetry", style="white")
    lat.add_column("Value", style="bold yellow", justify="right")

    lat.add_row("50×504 Simulation Wall Time", f"{metrics.sim_wall_seconds:.3f} s")
    lat.add_row("Baseline Throughput", f"{metrics.throughput_acct_days_per_sec:,.1f} acct-days/s")
    lat.add_row("Fleet Tick Latency (p50 / p95 / p99)", f"{metrics.tick_latency_p50_ms:.2f} / {metrics.tick_latency_p95_ms:.2f} / {metrics.tick_latency_p99_ms:.2f} ms")
    lat.add_row("SLSQP Calls / Warm-Start Cache Hits", f"{metrics.optimization_calls:,} / {metrics.cache_hits:,}")
    lat.add_row(
        f"10x Scale ({metrics.scale_10x_clients} accts × {metrics.scale_10x_days}d)",
        f"{metrics.scale_10x_wall_seconds:.3f} s ({metrics.scale_10x_throughput_acct_days_per_sec:,.1f} acct-days/s, breaches={metrics.scale_10x_active_breaches})",
    )
    lat.add_row("Total Pipeline Runtime", f"{total_e2e_seconds:.2f} s")
    lat.add_row("Saved Report Artifact", str(report_path))
    console.print(lat)
