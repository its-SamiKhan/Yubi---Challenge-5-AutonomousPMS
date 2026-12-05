"""External OHLCV/yield CSV and JSON market feed loader for out-of-sample evaluation."""

from __future__ import annotations

import csv
from decimal import Decimal
import json
from pathlib import Path
from typing import Dict, List, Optional

from src.config.universe import InstrumentSpec
from src.domain.models import q_money
from src.market.generator import MarketRegime, MarketSeries


def load_market_from_file(
    file_path: Path,
    universe: Dict[str, InstrumentSpec],
    horizon_days: Optional[int] = None,
) -> MarketSeries:
    """Load external price trajectories from wide CSV or JSON into MarketSeries.

    Wide CSV format:
        day,GSEC_10Y,LIQUID_ETF,...
        0,1000.00,1000.00,...
    JSON format:
        [{"day": 0, "GSEC_10Y": 1000.00, ...}, ...] or {"prices": [...]}
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Market feed file not found: {path}")

    tickers = list(universe.keys())
    raw_rows: List[Dict[str, str | float | int]] = []

    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and "prices" in payload:
            raw_rows = payload["prices"]
        elif isinstance(payload, list):
            raw_rows = payload
        else:
            raise ValueError("JSON market feed must be a list of day dicts or {'prices': [...]}")
    else:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            raw_rows = list(reader)

    if not raw_rows:
        raise ValueError(f"Market feed {path} contains zero rows")

    # Sort by day column if present
    if "day" in raw_rows[0]:
        raw_rows.sort(key=lambda r: int(r["day"]))

    if horizon_days is not None:
        raw_rows = raw_rows[: horizon_days + 1]

    prices_by_day: List[Dict[str, Decimal]] = []
    benchmark_index: List[float] = [100.0]

    for idx, row in enumerate(raw_rows):
        day_prices: Dict[str, Decimal] = {}
        for t in tickers:
            if t in row and row[t] not in ("", None):
                day_prices[t] = q_money(Decimal(str(row[t])))
            elif idx > 0:
                day_prices[t] = prices_by_day[-1][t]
            else:
                day_prices[t] = universe[t].initial_price
        prices_by_day.append(day_prices)

        if idx > 0:
            rets = [
                float(day_prices[t] / prices_by_day[idx - 1][t]) - 1.0
                for t in tickers
            ]
            avg_ret = sum(rets) / len(rets)
            benchmark_index.append(benchmark_index[-1] * (1.0 + avg_ret))

    actual_horizon = len(prices_by_day) - 1
    regimes = [MarketRegime.BULL] * len(prices_by_day)

    return MarketSeries(
        horizon_days=actual_horizon,
        tickers=tickers,
        prices_by_day=prices_by_day,
        true_regimes=regimes,
        benchmark_index=benchmark_index,
    )
