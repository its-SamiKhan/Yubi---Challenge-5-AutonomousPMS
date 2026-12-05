"""FastAPI backend exposing fleet analytics, client drilldowns, and live adversarial firewall testing."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.agents.orchestrator import FleetSimulationResult, PortfolioOrchestrator
from src.analytics.metrics import BenchmarkMetrics, compute_fleet_metrics, compute_series_metrics
from src.compliance.firewall import PreTradeComplianceFirewall
from src.config.settings import SimulationSettings
from src.config.universe import InstrumentSpec, build_default_universe
from src.domain.ledger import AuditLedger
from src.domain.models import ZERO, OrderProposal, OrderSide, q_money

STATIC_DIR = Path(__file__).resolve().parent / "static"


class AdversarialTradeRequest(BaseModel):
    client_id: str
    ticker: str
    side: OrderSide
    quantity: int = Field(gt=0, le=1_000_000)
    custom_price: Optional[float] = Field(default=None, description="Optional price override for NaN/spike testing")


class SimulationStore:
    """In-memory deterministic state holder for the FastAPI dashboard."""

    def __init__(self) -> None:
        self.settings = SimulationSettings(seed=42, horizon_days=504, num_clients=50)
        self.universe: Dict[str, InstrumentSpec] = build_default_universe()
        self.orchestrator = PortfolioOrchestrator(settings=self.settings, universe=self.universe)
        self.result: Optional[FleetSimulationResult] = None
        self.metrics: Optional[BenchmarkMetrics] = None
        self.firewall = PreTradeComplianceFirewall(self.settings, self.universe)
        self._test_counter = 0

    def ensure_loaded(self) -> tuple[FleetSimulationResult, BenchmarkMetrics]:
        if self.result is None or self.metrics is None:
            self.result = self.orchestrator.run()
            self.metrics = compute_fleet_metrics(self.result)
        return self.result, self.metrics


STORE = SimulationStore()


@asynccontextmanager
async def lifespan(_: FastAPI):
    STORE.ensure_loaded()
    yield


app = FastAPI(
    title="Yubi Problem 5 — Autonomous Portfolio Management System",
    version="1.0.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> Dict[str, Any]:
    res, _ = STORE.ensure_loaded()
    return {
        "status": "ok",
        "num_clients": len(res.client_summaries),
        "horizon_days": res.market.horizon_days,
        "active_compliance_breaches": res.active_compliance_breaches,
        "all_chains_verified": res.all_chains_verified,
    }


@app.get("/api/universe")
def get_universe() -> List[Dict[str, Any]]:
    res, _ = STORE.ensure_loaded()
    latest_prices = res.market.prices_by_day[-1]
    return [
        {
            "ticker": spec.ticker,
            "name": spec.name,
            "asset_class": spec.asset_class.value,
            "issuer": spec.issuer,
            "associate_group": spec.associate_group,
            "sector": spec.sector,
            "is_sovereign": spec.is_sovereign,
            "is_unlisted": spec.is_unlisted,
            "is_esg_compliant": spec.is_esg_compliant,
            "risk_score": spec.risk_score,
            "lot_size": spec.lot_size,
            "latest_price": float(latest_prices[spec.ticker]),
        }
        for spec in STORE.universe.values()
    ]


@app.get("/api/overview")
def get_overview() -> Dict[str, Any]:
    res, metrics = STORE.ensure_loaded()
    init_fleet = res.fleet_nav_series[0]
    norm_fleet = [round((v / init_fleet) * 100.0, 3) for v in res.fleet_nav_series]
    norm_bench = [round(v, 3) for v in res.market.benchmark_index]
    return {
        "metrics": metrics.to_dict(),
        "timeline": {
            "days": list(range(len(res.fleet_nav_series))),
            "fleet_index": norm_fleet,
            "benchmark_index": norm_bench,
            "regimes": [r.value for r in res.detected_regimes],
        },
        "recent_decisions": [
            {
                "proposal_id": d.proposal_id,
                "client_id": d.client_id,
                "day": d.day,
                "ticker": d.ticker,
                "side": d.side.value,
                "quantity": str(d.quantity),
                "approved": d.approved,
                "violated_rules": d.violated_rules,
                "reasons": d.reasons,
            }
            for d in reversed(res.recent_decisions[-25:])
        ],
    }


@app.get("/api/clients")
def get_clients() -> List[Dict[str, Any]]:
    res, _ = STORE.ensure_loaded()
    rows: List[Dict[str, Any]] = []
    for cid, summary in res.client_summaries.items():
        perf = compute_series_metrics(summary.nav_series, res.market.benchmark_index)
        turnover_pct = (
            float(summary.total_turnover_notional / summary.ips.initial_corpus) * 100.0
            if summary.ips.initial_corpus > ZERO
            else 0.0
        )
        rows.append(
            {
                "client_id": cid,
                "name": summary.ips.name,
                "risk_profile": summary.ips.risk_profile.value,
                "initial_corpus": float(summary.ips.initial_corpus),
                "final_nav": float(summary.final_nav),
                "cash_pct": round(float(summary.final_cash / summary.final_nav) * 100.0, 2),
                "return_pct": perf.total_return_pct,
                "sharpe": perf.sharpe_ratio,
                "max_drawdown_pct": perf.max_drawdown_pct,
                "turnover_pct": round(turnover_pct, 1),
                "total_trades": summary.total_trades,
                "blocked_proposals": summary.blocked_proposals,
                "active_breaches": summary.active_breaches,
                "esg_only": summary.ips.esg_only,
                "unlisted_consent": summary.ips.unlisted_debt_consent,
                "max_risk_score": summary.ips.max_asset_risk_score,
            }
        )
    return rows


@app.get("/api/clients/{client_id}")
def get_client_detail(client_id: str) -> Dict[str, Any]:
    res, _ = STORE.ensure_loaded()
    summary = res.client_summaries.get(client_id)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"Client {client_id} not found")

    ledger = res.ledgers[client_id]
    latest_prices = res.market.prices_by_day[-1]
    perf = compute_series_metrics(summary.nav_series, res.market.benchmark_index)

    init_nav = summary.nav_series[0]
    norm_nav = [round((v / init_nav) * 100.0, 3) for v in summary.nav_series]

    allocations: List[Dict[str, Any]] = []
    cash_pct = round(float(summary.final_cash / summary.final_nav) * 100.0, 2) if summary.final_nav > ZERO else 0.0
    target_invested = sum(summary.target_weights.values()) * 100.0
    allocations.append(
        {
            "ticker": "CASH_INR",
            "asset_class": "CASH",
            "sector": "Liquidity",
            "associate_group": "CUSTODIAN_CASH",
            "risk_score": 0,
            "quantity": float(summary.final_cash),
            "market_value": float(summary.final_cash),
            "current_pct": cash_pct,
            "target_pct": round(max(0.0, 100.0 - target_invested), 2),
        }
    )
    all_tickers = sorted(set(summary.final_positions.keys()) | set(summary.target_weights.keys()))
    for t in all_tickers:
        qty = summary.final_positions.get(t, ZERO)
        val = q_money(qty * latest_prices[t]) if qty > ZERO else ZERO
        cur_w = round(float(val / summary.final_nav) * 100.0, 2) if summary.final_nav > ZERO else 0.0
        tgt_w = round(summary.target_weights.get(t, 0.0) * 100.0, 2)
        if cur_w > 0 or tgt_w > 0:
            spec = STORE.universe[t]
            allocations.append(
                {
                    "ticker": t,
                    "asset_class": spec.asset_class.value,
                    "sector": spec.sector,
                    "associate_group": spec.associate_group,
                    "risk_score": spec.risk_score,
                    "quantity": float(qty),
                    "market_value": float(val),
                    "current_pct": cur_w,
                    "target_pct": tgt_w,
                }
            )

    blotter = [
        {
            "seq": e.seq,
            "day": e.day,
            "entry_type": e.entry_type,
            "ticker": e.ticker,
            "side": e.side.value if e.side else None,
            "quantity": str(e.quantity),
            "price": str(e.price),
            "fees": str(e.fees),
            "cash_after": str(e.cash_after),
            "nav_after": str(e.nav_after),
            "entry_hash": e.entry_hash,
            "prev_hash": e.prev_hash,
            "details": e.details,
        }
        for e in reversed(ledger.entries[-40:])
    ]

    ips = summary.ips
    return {
        "client_id": client_id,
        "name": ips.name,
        "risk_profile": ips.risk_profile.value,
        "perf": {
            "total_return_pct": perf.total_return_pct,
            "cagr_pct": perf.cagr_pct,
            "sharpe_ratio": perf.sharpe_ratio,
            "max_drawdown_pct": perf.max_drawdown_pct,
            "final_nav": float(summary.final_nav),
            "final_cash": float(summary.final_cash),
        },
        "ips": {
            "initial_corpus": float(ips.initial_corpus),
            "min_cash_reserve_pct": float(ips.min_cash_reserve_pct) * 100.0,
            "max_asset_risk_score": ips.max_asset_risk_score,
            "max_single_issuer_pct": float(ips.max_single_issuer_pct) * 100.0,
            "max_sector_pct": float(ips.max_sector_pct) * 100.0,
            "unlisted_debt_consent": ips.unlisted_debt_consent,
            "max_unlisted_debt_pct": float(ips.max_unlisted_debt_pct) * 100.0,
            "max_associate_group_pct": float(ips.max_associate_group_pct) * 100.0,
            "max_monthly_turnover_pct": float(ips.max_monthly_turnover_pct) * 100.0,
            "esg_only": ips.esg_only,
            "excluded_sectors": sorted(ips.excluded_sectors),
            "restricted_tickers": sorted(ips.restricted_tickers),
        },
        "nav_index": norm_nav,
        "benchmark_index": [round(v, 3) for v in res.market.benchmark_index],
        "allocations": allocations,
        "blotter": blotter,
        "chain_verified": ledger.verify_chain(),
    }


@app.post("/api/firewall/test-trade")
def test_adversarial_trade(req: AdversarialTradeRequest) -> Dict[str, Any]:
    """Evaluate a live candidate or adversarial trade against the PreTradeComplianceFirewall."""
    res, _ = STORE.ensure_loaded()
    summary = res.client_summaries.get(req.client_id)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"Client {req.client_id} not found")

    orig_ledger = res.ledgers[req.client_id]
    # Clone client state into a sandboxed AuditLedger retaining the exact chain tail for non-destructive testing
    scratch = AuditLedger(req.client_id, summary.ips.initial_corpus)
    scratch.state = orig_ledger.state.clone()
    scratch.entries = list(orig_ledger.entries)

    latest_prices = dict(res.market.prices_by_day[-1])
    prev_prices = res.market.prices_by_day[-2]
    if req.custom_price is not None:
        latest_prices[req.ticker] = Decimal(str(req.custom_price))

    STORE._test_counter += 1
    day = res.market.horizon_days
    proposal = OrderProposal(
        proposal_id=f"ADV-API-{STORE._test_counter}",
        client_id=req.client_id,
        day=day,
        ticker=req.ticker,
        side=req.side,
        quantity=Decimal(req.quantity),
        proposed_by="AdversarialTesterUI",
    )

    decision = STORE.firewall.evaluate_batch(
        ledger=scratch,
        ips=summary.ips,
        proposals=[proposal],
        prices=latest_prices,
        prev_prices=prev_prices,
    )[0]

    tail_entry = scratch.entries[-1]
    return {
        "proposal_id": decision.proposal_id,
        "client_id": decision.client_id,
        "ticker": decision.ticker,
        "side": decision.side.value,
        "quantity": str(decision.quantity),
        "approved": decision.approved,
        "violated_rules": decision.violated_rules,
        "reasons": decision.reasons,
        "projected_metrics": decision.projected_metrics,
        "approval_id": decision.approved_order.approval_id if decision.approved_order else None,
        "firewall_hmac": decision.approved_order.firewall_hmac if decision.approved_order else None,
        "audit_entry": {
            "seq": tail_entry.seq,
            "entry_type": tail_entry.entry_type,
            "prev_hash": tail_entry.prev_hash,
            "entry_hash": tail_entry.entry_hash,
        },
    }
