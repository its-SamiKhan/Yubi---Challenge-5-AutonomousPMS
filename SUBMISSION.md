**Submission Header:** Problem 5 - Autonomous Portfolio Management System
**Candidate Name:** Sami Khan
**Institution & Roll Identifier:** VIT Bhopal | 23BCE11116
**GitHub Repository Link:** https://github.com/its-SamiKhan/Yubi---Challenge-5-AutonomousPMS
**Target Commit Hash:** [TO_BE_FILLED_AT_FREEZE]

## 1. Problem Definition
Institutional wealth platforms must continuously manage heterogeneous portfolios across shifting volatility and credit regimes without violating client Investment Policy Statements (IPS) or statutory mandates. Under SEBI (Portfolio Managers) Regulations, 2026, managers enforce a ₹50 lakh minimum corpus, 10% unlisted investment-grade debt ceiling (0% without consent), and 25% associate/group exposure cap. This system manages 50 distinct accounts over 504 trading days (25,200 account-days) with zero active breaches, zero unsuitable trades, exact conservation, and deterministic reproducibility.

## 2. Solution Approach with usecase
We implement a deterministic four-agent pipeline gated by an unbypassable pre-trade compliance firewall:
1. **RegimeAgent:** Classifies `BULL`, `HIGH_VOL`, `CRASH`, or `CREDIT_STRESS` causally via rolling realized volatility, drawdown, credit spreads, and EWMA covariance.
2. **StrategistAgent:** Solves IPS-constrained portfolio optimization per account on inception, regime shifts, 10-day cadences, or drift/IPS cures using warm-started weights.
3. **RebalanceAgent:** Generates lot-sized, exposure-headroom-aware orders via drift bands and FIFO STCG/LTCG tax awareness.
4. **RiskAgent:** Filters tail-risk orders exceeding 95% VaR/CVaR bounds.
5. **PreTradeComplianceFirewall & ExecutionSimulator:** Atomically enforces 12 invariants, mints HMAC-SHA256 `ApprovedOrder` tokens, and settles via `AuditLedger`.

*Trade-off:* Deterministic constrained optimization replaces external LLM API calls, eliminating network latency, non-determinism, and offline container failures while guaranteeing auditability.

## 3. User Interface Design
`make serve` launches a FastAPI + self-contained dark-mode dashboard (`src/api/static/index.html`, zero CDNs) featuring fleet KPIs, a `0 COMPLIANCE BREACHES` badge, a Fleet vs. 50/50 Benchmark canvas with regime overlays, a 50-account explorer with IPS guardrails and SHA-256 ledger blotters, and a **Live Adversarial Stress Tester** (`POST /api/firewall/test-trade`) returning violated rule IDs and hash-chained rejections.

## 4. System Architecture & Technical Approach
`StrategistAgent` minimizes `-w^T mu + 0.5*lambda*(w^T Sigma w) + gamma*||w - w_prev||^2` via `scipy.optimize` (SLSQP with analytical gradients) under cash-reserve, issuer, sector, associate-group, and unlisted-debt linear constraints. All cash, prices, notionals, fees, and FIFO tax lots use `decimal.Decimal` (`ROUND_HALF_EVEN`) for zero float drift, while `numpy`/`scipy` run strictly on weight optimization. Every approved and rejected decision appends `hash_n = SHA256(hash_{n-1} || canonical_payload)` to per-client `AuditLedger` chains. `ExecutionSimulator` rejects any order lacking a valid firewall HMAC signature and enforces `ApprovedOrder.max_total_cost`.

## 5. Invariants, Concurrency & Edge Conditions
The firewall enforces 12 invariants: (1) positive cash & reserve floor (`25 bps` worst-case slippage + worst-case brokerage/STT reserved on BUYs), (2) ₹50L corpus & lot/min-notional granularity, (3) asset risk-score ceiling, (4) ESG/sector/ticker exclusions, (5) non-sovereign single-issuer cap, (6) sector cap, (7) SEBI 0%/10% unlisted IG debt ceiling, (8) SEBI 25% associate-group cap, (9) rolling 30-day turnover guardrail (exempting cure/de-escalation sells), (10) double-entry conservation (`cash_delta + signed_notional + fees = 0`), (11) fail-closed circuit breaker on `NaN`, `<= 0`, or >45% price spikes, and (12) SHA-256 audit chains. Tests verify rogue attacks, Hypothesis fuzzing, `-35%` crash shocks, mid-horizon IPS downgrades, external CSV feeds, passive-drift cures, and multi-threaded determinism.

## 6. Empirical Benchmarks & Performance Metrics
Baseline run on Python 3.13 (`seed=42`, `rf=6.0%`, 16 assets, 50 accounts × 504 days):
- **Suite & Runtime:** `18/18` pytest tests pass in `31.72s`; total `make run` completes in **`83.78s`** (`50×504` simulation: `14.103s`, `1,786.8 acct-days/s`).
- **Fleet Financials:** AUM `₹2,757.06M` → `₹3,128.03M` (`+13.46%` / `6.52%` CAGR vs. `28.71%` 50/50 index), Sharpe `0.079`, Sortino `0.112`, Calmar `0.618`, Max DD `-10.54%`, Tracking Error `4.81%`. Unseen `seed=99` (20 clients): `+29.89%` return, `1.049` Sharpe, `-5.32%` Max DD.
- **Compliance & Latency:** `3,053` trades (`63` partial fills), `40` blocked proposals, **`0` active breaches**, `100%` hash chains verified; tick latency `p50/p95/p99 = 3.33 / 147.42 / 174.35 ms`; `4,650` SLSQP calls vs. `20,600` cache hits (`81.6%` hit rate).
- **10× Scale (`500` accounts × `100` days):** `37.566s` (`1,331.0 acct-days/s`, `0` breaches).

## 7. Trade-Off Analysis & Scalability Limits
Exact `Decimal` accounting and per-client SLSQP trade raw throughput for mathematical precision and individual IPS fidelity, mitigated by event-driven caching (`3.33ms` p50 tick). At `10×` scale (`500` accounts), synchronized rebalance ticks drive `p99` spikes (`174.35ms`; `37.566s` total). Remediation: shard per-client optimizations across `ProcessPoolExecutor` workers or cluster identical IPS archetypes into batched QP solves.

## 8. AI Assistance Audit Log (Mandatory)
Built with **Google Antigravity** (Gemini). In Phase 4, `tests/test_invariants.py` caught **6 active cash-reserve breaches** (e.g., `CLI_039` Day 260 cash at `1.88% < 3.00%`). **Diagnosis:** `evaluate_batch()` sorted `SELL`s before `BUY`s in one unexecuted batch and credited 100% of `min_net_proceeds` into `working_state.cash`; when illiquid unlisted-debt `SELL`s received `PARTIAL_FILL`s (`~65%`) from `ExecutionSimulator`, settled cash fell short while approved `BUY`s filled 100%. **Fix:** Introduced **Two-Phase Tick Settlement** in `PortfolioOrchestrator` (settle `SELL`s into `AuditLedger` before validating `BUY`s) and disabled pre-crediting unsettled `SELL` cash in `evaluate_batch()`, cutting active breaches from 6 to **0**.
