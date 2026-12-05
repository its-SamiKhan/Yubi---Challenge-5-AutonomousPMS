# Yubi Engineering Challenge — Problem 5: Autonomous Portfolio Management System

Institutional-grade, deterministic multi-agent asset management platform executing continuous portfolio optimization, risk governance, and atomic compliance enforcement across **50 heterogeneous client accounts over 504 trading days (25,200 account-days)** with **zero active compliance breaches** and **zero unsuitable trades**.

## Architectural Flow

```mermaid
flowchart LR
    M["Market Feed\n(Regime-Switching GBM / CSV)"] --> A1["1. RegimeAgent\n(EWMA Cov & Drawdown)"]
    A1 --> A2["2. StrategistAgent\n(Event-Driven SLSQP MVO)"]
    A2 --> A3["3. RebalanceAgent\n(Drift-Band & FIFO Tax-Aware)"]
    A3 --> A4["4. RiskAgent\n(95% VaR/CVaR Screen)"]
    A4 -->|"Phase A: SELLs\nPhase B: BUYs"| FW["PreTradeComplianceFirewall\n(12 Invariants + SEBI PMS 2026\n+ HMAC ApprovedOrder)"]
    FW -->|"Approved Token Only"| EX["ExecutionSimulator\n(Slippage, STT/Fees, Partial Fills)"]
    EX -->|"Exact Decimal\nDouble-Entry"| LED["AuditLedger\n(FIFO Lots + SHA-256 Hash Chain)"]
    FW -.->|"Rejected Proposals"| LED
```

### Key Architectural Guarantees
1. **Unbypassable Compliance Gate:** `ExecutionSimulator` structurally rejects any order without a cryptographic HMAC-SHA256 `ApprovedOrder` token minted exclusively by `PreTradeComplianceFirewall`, and strictly enforces `ApprovedOrder.max_total_cost`.
2. **Two-Phase Tick Settlement:** Within every tick, `SELL` orders are validated, executed, and settled into `AuditLedger` before `BUY` proposals are evaluated, eliminating cash-reserve breaches caused by partial fills on illiquid assets.
3. **Exact Financial Math & Auditability:** All cash, notionals, fees, and balances use `decimal.Decimal` (`ROUND_HALF_EVEN`) with zero float drift, backed by a per-client SHA-256 hash chain (`hash_n = SHA256(hash_{n-1} || canonical_payload)`).
4. **SEBI (Portfolio Managers) Regulations, 2026 Guardrails:** Enforces the ₹50,00,000 minimum PMS corpus floor, `<= 10%` unlisted investment-grade debt ceiling with explicit consent (`0%` without), and `<= 25%` aggregate associate/corporate-group exposure cap.
5. **Event-Driven Optimization Cadence:** `StrategistAgent` solves constrained SLSQP only on inception, regime shifts, 10-day rebalance intervals, or IPS/drift cures using warm-started weights (`> 80%` cache hit rate).

## Quickstart (One-Command Execution)

### Local (`uv` / `make`)
```bash
# 1. Run full pytest suite (18 tests) + 50x504 simulation + hash verification + 10x benchmark
make run

# 2. Launch FastAPI + Self-Contained Dark-Mode Dashboard on http://localhost:8000
make serve

# 3. Run out-of-sample evaluation with custom seed or external CSV/JSON feed
.venv/bin/python -m src.main run --seed 99
.venv/bin/python -m src.main run --market-csv path/to/prices.csv
```

### Docker (Deterministic & Offline)
```bash
# Build production multi-stage image (< 350 MB)
docker build --no-cache -t yubi-p5-pms .

# Run full automated test suite + 50x504 simulation + 10x benchmark (< 180s)
docker run --rm yubi-p5-pms

# Launch interactive Web Dashboard on http://localhost:8000
docker run --rm -p 8000:8000 yubi-p5-pms serve
```

## Project Layout

```text
yubi-challenge-p5-autonomous-pms/
├── README.md
├── SUBMISSION.md                 # <= 800-word technical defense write-up
├── Dockerfile                    # Pinned python:3.13-slim multi-stage build
├── Makefile                      # run, test, benchmark, serve, docker-run, check-words
├── pyproject.toml                # Strictly pinned dependencies
├── uv.lock                       # Deterministic lockfile
├── src/
│   ├── main.py                   # CLI entrypoint (run / benchmark / serve)
│   ├── config/                   # Pydantic v2 settings & 16-instrument universe
│   ├── market/                   # Regime-switching stochastic engine & CSV/JSON loader
│   ├── domain/                   # Decimal models, 50-client factory, SHA-256 ledger
│   ├── compliance/               # 12-rule SEBI PMS 2026 firewall & HMAC order minting
│   ├── execution/                # Slippage/fee/partial-fill venue simulator
│   ├── agents/                   # Regime, Strategist, Rebalance, Risk & Orchestrator
│   ├── analytics/                # Sharpe/Sortino/Calmar/latency/10x benchmark & reporter
│   └── api/                      # FastAPI server & offline dark-mode Web UI
└── tests/                        # Invariant, adversarial, Hypothesis, OOD & API tests
```
