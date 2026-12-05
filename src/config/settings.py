"""Typed Pydantic v2 configuration for simulation, compliance, and runtime."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class SimulationSettings(BaseModel):
    """Central configuration for deterministic PMS simulation and benchmarking."""

    seed: int = Field(default=42, ge=0, description="Deterministic PRNG seed")
    horizon_days: int = Field(default=504, ge=1, le=5040, description="Trading days (2 years = 504)")
    num_clients: int = Field(default=50, ge=1, le=1000, description="Number of client accounts")
    rebalance_interval_days: int = Field(
        default=10,
        ge=1,
        description="Periodic optimization cadence in trading days (event-driven triggers also run)",
    )
    drift_tolerance_pct: Decimal = Field(
        default=Decimal("0.035"),
        description="Absolute weight drift band before rebalance proposal",
    )
    min_order_notional_inr: Decimal = Field(
        default=Decimal("25000.00"),
        description="Minimum economic order notional (INR) to avoid micro-churn",
    )
    sebi_min_pms_corpus_inr: Decimal = Field(
        default=Decimal("5000000.00"),
        description="SEBI (Portfolio Managers) Regulations 2026 minimum ₹50L PMS corpus",
    )
    sebi_max_unlisted_ig_debt_pct: Decimal = Field(
        default=Decimal("0.10"),
        description="SEBI PMS 2026 10% ceiling on unlisted non-convertible investment-grade debt",
    )
    sebi_max_associate_group_pct: Decimal = Field(
        default=Decimal("0.25"),
        description="SEBI PMS 2026 25% aggregate cap per associate/affiliated issuer group",
    )
    max_slippage_bps: Decimal = Field(
        default=Decimal("25"),
        description="Worst-case slippage reserve (bps) used by firewall for cash reservation",
    )
    brokerage_bps: Decimal = Field(
        default=Decimal("10"),
        description="Base brokerage fee in basis points",
    )
    stt_equity_bps: Decimal = Field(
        default=Decimal("10"),
        description="Securities Transaction Tax (bps) on equity trades",
    )
    max_price_jump_pct: Decimal = Field(
        default=Decimal("0.45"),
        description="Single-tick jump threshold above which price is flagged as corrupt/halted",
    )
    market_csv_path: Optional[Path] = Field(
        default=None,
        description="Optional external OHLCV/price CSV or JSON path for out-of-sample evaluation",
    )
    report_output_path: Path = Field(
        default=Path("reports") / "benchmark_report.json",
        description="Destination path for machine-readable benchmark report",
    )
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000, ge=1, le=65535)
