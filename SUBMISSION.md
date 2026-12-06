**Submission Header:** Problem 5 - Autonomous Portfolio Management System

**Candidate Name:** Sami Khan

**Institution & Roll Identifier:** VIT Bhopal | 23BCE11116

**GitHub Repository Link:** https://github.com/its-SamiKhan/Yubi---Challenge-5-AutonomousPMS

**Target Commit Hash:** 23ad92041973baa9c41231f6170e45d65c54d778

## 1. Problem Definition
Institutional wealth platforms must manage heterogeneous portfolios across shifting regimes without violating client Investment Policy Statements (IPS) or statutory mandates. Under SEBI (Portfolio Managers) Regulations, 2026, managers enforce a ₹50 lakh minimum corpus, 10% unlisted investment-grade debt ceiling (0% without consent), and 25% associate/group cap. This system manages 50 distinct accounts over 504 trading days (25,200 account-days) with zero breaches, zero unsuitable trades, exact conservation, and deterministic reproducibility.

## 2. Solution Approach with usecase
We implement a deterministic four-agent pipeline gated by an unbypassable pre-trade compliance firewall:
1. **RegimeAgent:** Classifies `BULL`, `HIGH_VOL`, `CRASH`, or `CREDIT_STRESS` causally via rolling volatility, drawdown, credit spreads, EWMA covariance, and 3-day hysteresis.
2. **StrategistAgent:** Solves IPS-constrained optimization per account on inception, stress shifts, 15-day cadences, or IPS cures using warm-started weights.
3. **RebalanceAgent:** Generates lot-sized, exposure-headroom-aware orders via 4.5% drift bands, FIFO STCG/LTCG tax awareness, and idle-cash sweeps into `LIQUID_ETF`/`GSEC_10Y`.
4. **RiskAgent:** Filters tail-risk orders exceeding 95% VaR/CVaR bounds.
5. **PreTradeComplianceFirewall & ExecutionSimulator:** Enforces 12 invariants, mints HMAC-SHA256 `ApprovedOrder` tokens, and settles via `AuditLedger`.

*Trade-off:* Deterministic optimization replaces external LLM API calls, eliminating latency, non-determinism, and offline container failures while guaranteeing auditability.

## 3. User Interface Design
`make serve` launches a FastAPI + dark-mode dashboard (`src/api/static/index.html`, zero CDNs) with single-line KPIs, a `0 COMPLIANCE BREACHES` badge, Fleet vs. 50/50 Benchmark canvas with regime overlays, 50-account IPS/blotter drilldowns, `CASH_INR` + holdings summing to 100%, and a **Live Adversarial Stress Tester** (`POST /api/firewall/test-trade`) with 5 attack presets.

## 4. System Architecture & Technical Approach
`StrategistAgent` minimizes `-w^T mu + 0.5*lambda*(w^T Sigma w) + gamma*||w - w_prev||^2 + eta*||w||^2` via `scipy.optimize` (SLSQP with analytical gradients) under cash-reserve, issuer, sector, associate-group, and unlisted-debt constraints. Fixed-income prices follow mean-reverting yield accrual around par. All cash, prices, notionals, fees, and tax lots use `decimal.Decimal` (`ROUND_HALF_EVEN`) for zero float drift. Every approved and rejected decision appends `hash_n = SHA256(hash_{n-1} || canonical_payload)` to per-client `AuditLedger` chains. `ExecutionSimulator` rejects any order lacking a valid firewall HMAC signature and enforces `ApprovedOrder.max_total_cost`.

## 5. Invariants, Concurrency & Edge Conditions
The firewall enforces 12 invariants: (1) cash reserve floor (`25 bps` slippage + worst-case brokerage/STT reserved on BUYs), (2) ₹50L corpus & lot/min-notional granularity, (3) asset risk ceiling, (4) ESG/sector/ticker exclusions, (5) non-sovereign issuer cap, (6) sector cap, (7) SEBI 0%/10% unlisted IG debt ceiling, (8) SEBI 25% associate-group cap, (9) 30-day turnover guardrail (exempting cure/de-escalation sells), (10) double-entry conservation (`cash_delta + signed_notional + fees = 0`), (11) fail-closed circuit breaker on `NaN`, `<= 0`, or >45% spikes, and (12) SHA-256 audit chains. Tests verify rogue attacks, Hypothesis fuzzing, `-35%` crashes, mid-horizon IPS downgrades, CSV feeds, passive-drift cures, API presets, and multi-threaded determinism.

## 6. Empirical Benchmarks & Performance Metrics
Baseline run on Python 3.13 (`seed=42`, Indian 91-day T-bill risk-free rate `rf=6.0%` p.a., 16 assets, 50 accounts × 504 days):
- **Suite & Runtime:** `18/18` pytest tests pass in `12.95s`; full `uv run --locked python -m src.main` finishes in **`32.815s`** (`50×504` simulation: `5.477s`, `4,601.0 acct-days/s`).
- **Fleet Financials:** AUM `₹2,757.07M` → `₹3,321.47M` (`+20.47%` / `9.76%` CAGR vs. `27.04%` 50/50 index), Sharpe `0.496`, Sortino `0.731`, Calmar `1.072`, Max DD **`-9.10%`** (vs. `-11.23%`), Tracking Error `2.63%`. Across 5 unseen seeds (`0` breaches, beating benchmark Max DD on all 5): `101` (`+11.70%`, `-6.24%` DD), `777` (`+51.06%`, `1.744` Sharpe, `-4.88%` DD), `2026` (`+7.19%`, `-8.00%` DD), `999` (`+29.16%`, `0.967` Sharpe, `-4.69%` DD).
- **Compliance & Latency:** `2,109` trades (`34` partial fills), **`0` active breaches**, `100%` hash chains verified; tick latency `p50/p95/p99 = 2.93 / 81.82 / 123.51 ms`; `1,950` SLSQP solves vs. `23,300` cache hits (`92.3%` hit rate).
- **10× Scale (`500` accounts × `100` days):** `13.986s` (`3,575.0 acct-days/s`, `0` breaches).

## 7. Trade-Off Analysis & Scalability Limits
Exact `Decimal` accounting and per-client SLSQP trade raw throughput for mathematical precision and individual IPS fidelity, mitigated by event-driven caching (`2.93ms` p50 tick). At `10×` scale (`500` accounts), synchronized rebalance ticks drive `p99` spikes (`123.51ms`; `13.986s` total). Remediation: shard per-client optimizations across `ProcessPoolExecutor` workers or batch identical IPS archetypes.

## 8. AI Assistance Audit Log (Mandatory)
Built with **Google Antigravity** (Gemini). In Phase 4, `tests/test_invariants.py` caught **6 active cash-reserve breaches** (e.g., `CLI_039` Day 260 cash at `1.88% < 3.00%`). **Diagnosis:** `evaluate_batch()` sorted `SELL`s before `BUY`s in one unexecuted batch and credited 100% of `min_net_proceeds` into `working_state.cash`; when illiquid unlisted-debt `SELL`s received `PARTIAL_FILL`s (`~65%`) from `ExecutionSimulator`, settled cash fell short while approved `BUY`s filled 100%. **Fix:** Introduced **Two-Phase Tick Settlement** in `PortfolioOrchestrator` (settle `SELL`s into `AuditLedger` before validating `BUY`s) and disabled pre-crediting unsettled `SELL` cash in `evaluate_batch()`, cutting active breaches from 6 to **0**.
