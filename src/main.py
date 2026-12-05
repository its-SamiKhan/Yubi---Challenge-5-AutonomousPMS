"""CLI entrypoint for running tests, 50x504 simulation, 10x benchmark, and FastAPI UI."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from src.agents.orchestrator import PortfolioOrchestrator
from src.analytics.metrics import compute_fleet_metrics, run_scalability_benchmark
from src.analytics.reporter import export_report_json, render_rich_summary
from src.config.settings import SimulationSettings
from src.config.universe import build_default_universe
from src.market.loader import load_market_from_file


def _configure_utf8_console() -> None:
    """Ensure UTF-8 console output on Windows (avoids cp1252 crashes on ₹ and Rich glyphs)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def _default_bind_host() -> str:
    """Bind 0.0.0.0 inside containers; 127.0.0.1 locally for Windows/macOS friendliness."""
    return "0.0.0.0" if Path("/.dockerenv").exists() else "127.0.0.1"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Yubi Challenge Problem 5 — Autonomous Portfolio Management System"
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="run",
        choices=["run", "serve", "benchmark"],
        help="Execution mode: 'run' (tests + 50x504 sim + 10x bench), 'benchmark' (sim + bench), or 'serve' (FastAPI UI)",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic simulation seed")
    parser.add_argument("--days", type=int, default=504, help="Trading horizon days (default: 504)")
    parser.add_argument("--clients", type=int, default=50, help="Number of heterogeneous PMS clients")
    parser.add_argument("--market-csv", type=Path, default=None, help="External CSV/JSON market feed path")
    parser.add_argument(
        "--report-out",
        type=Path,
        default=Path("reports") / "benchmark_report.json",
        help="Destination JSON report path",
    )
    parser.add_argument("--skip-tests", action="store_true", help="Skip pytest step during run")
    parser.add_argument("--serve", action="store_true", help="Launch FastAPI + Web UI server")
    parser.add_argument("--host", type=str, default=_default_bind_host())
    parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    args = _parse_args(argv)
    if args.serve or args.mode == "serve":
        import uvicorn

        print(f"Launching Yubi PMS Control Plane -> http://localhost:{args.port} (bind {args.host}:{args.port})")
        uvicorn.run("src.api.server:app", host=args.host, port=args.port, reload=False)
        return 0

    t_e2e_start = time.perf_counter()
    pytest_summary: dict[str, object] = {"ran": False}

    if args.mode == "run" and not args.skip_tests:
        print("[1/4] Running full pytest invariant, adversarial, Hypothesis, and stress suite...")
        t_test = time.perf_counter()
        env = dict(os.environ)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.run([sys.executable, "-m", "pytest", "tests"], check=False, env=env)
        test_secs = round(time.perf_counter() - t_test, 3)
        pytest_summary = {"ran": True, "exit_code": proc.returncode, "wall_seconds": test_secs}
        if proc.returncode != 0:
            print(f"ERROR: pytest failed with exit code {proc.returncode}", file=sys.stderr)
            return proc.returncode

    settings = SimulationSettings(
        seed=args.seed,
        horizon_days=args.days,
        num_clients=args.clients,
        market_csv_path=args.market_csv,
        report_output_path=args.report_out,
    )
    universe = build_default_universe()

    market = None
    if args.market_csv is not None:
        market = load_market_from_file(args.market_csv, universe, horizon_days=args.days)

    print(f"[2/4] Executing {settings.num_clients} accounts × {settings.horizon_days} days multi-agent simulation...")
    orchestrator = PortfolioOrchestrator(settings=settings, universe=universe)
    sim_result = orchestrator.run(market=market)

    if not sim_result.all_chains_verified:
        print("ERROR: SHA-256 audit hash-chain verification failed!", file=sys.stderr)
        return 2
    if sim_result.active_compliance_breaches != 0:
        print(
            f"ERROR: Active compliance breaches detected: {sim_result.active_compliance_breaches}",
            file=sys.stderr,
        )
        return 3

    print("[3/4] Running 10x scalability micro-benchmark (500 accounts × 100 days)...")
    scale_bench = run_scalability_benchmark(universe, settings, scale_clients=500, scale_days=100)

    print("[4/4] Computing risk-adjusted metrics & saving benchmark artifact...")
    metrics = compute_fleet_metrics(sim_result, scale_bench=scale_bench)
    total_e2e = round(time.perf_counter() - t_e2e_start, 3)

    report_path = export_report_json(
        metrics,
        settings.report_output_path,
        extra={"pytest": pytest_summary, "total_e2e_wall_seconds": total_e2e},
    )
    render_rich_summary(metrics, report_path, total_e2e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
