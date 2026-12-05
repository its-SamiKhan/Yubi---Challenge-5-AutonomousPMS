# Yubi Engineering Challenge — Problem 5: Autonomous Portfolio Management System

An institutional-grade, deterministic multi-agent wealth management platform that manages **50 completely different client investment accounts** every trading day across a simulated **2-year horizon (504 trading days = 25,200 account-days)** with **zero compliance violations**, **zero unsuitable trades**, and **100% mathematically verified accounting**.

> Built for **Yubi Engineering Campus Challenge (Problem 5)** — engineered to run identically, deterministically, and offline across **Windows, macOS, Linux, and Docker** with a single command.

---

## 1. Executive Overview & What Problem This Solves

In real-world wealth management, a **PMS** (*Portfolio Management Services* — professionally managed, customized investment accounts for individual high-net-worth clients rather than pooled mutual funds) must continuously rebalance client portfolios as market prices move, volatility spikes, or corporate credit deteriorates.

The hard engineering challenge is **safety at scale**:
- Every single client has a unique **IPS** (*Investment Policy Statement* — the strict legal rulebook defining a client's risk ceiling, banned industries/companies, and minimum cash buffer).
- In India, **SEBI** (*Securities and Exchange Board of India* — India's financial markets regulator) enforces statutory guardrails under the **SEBI (Portfolio Managers) Regulations, 2026**, such as a ₹50,00,000 minimum initial investment corpus, a 10% cap on **Unlisted IG Debt** (*Unlisted Investment-Grade Debt* — high-quality private corporate bonds not listed on a stock exchange, strictly 0% unless the client signs explicit consent), and a 25% cap on exposure to any single **Associate / Corporate Group** (*affiliated companies controlled by the same parent conglomerate*).
- An autonomous trading system cannot merely *try* to follow rules — it must make illegal, over-leveraged, or unsuitable trades **architecturally impossible** to execute, even if an AI agent malfunctions or receives corrupted market quotes.

### Headline Verified Results (From `reports/benchmark_report.json`, Seed `42`)

| Headline Metric | Verified Result | Plain-English Meaning |
|---|---:|---|
| **Fleet Coverage** | `50` accounts × `504` days (`25,200` account-days) | Two full trading years across 6 distinct client risk profiles |
| **Initial → Final Fleet AUM** | `₹2,757.07M` → `₹3,321.47M` | **AUM** (*Assets Under Management* — total rupees managed across all 50 accounts) grew **+20.47%** (`9.76%` annualized) |
| **Risk-Adjusted Ratios** | Sharpe `0.496` · Sortino `0.731` · Calmar `1.072` | Strong return per unit of risk and drawdown above a `6.0%` Indian 91-day T-bill baseline |
| **Max Drawdown** | **`-9.10%`** (vs. `-11.23%` 50/50 index) | **Max Drawdown** (*largest peak-to-trough percentage drop*) stayed 19% shallower than the benchmark |
| **Executed Orders** | `2,109` executed · `0` internal rejections | Exposure-aware sizing + firewall blocked `100%` of adversarial test attacks (`test_compliance_adversarial.py`) |
| **Active Compliance Breaches** | **`0`** | Zero executed trades ever created or worsened a rule violation |
| **Audit Chain Integrity** | **`100% PASS`** (`50 / 50` accounts) | Every trade and rejection is tamper-proof via **SHA-256 Hash Chaining** |
| **End-to-End Runtime** | **`32.815 s`** (`< 180 s` ceiling) | Runs all `18` test suites + `50×504` simulation + `10×` scalability benchmark in ~33 seconds |

---

## 2. Quick Start — Run Everything With a Single Command (Windows, macOS & Linux)

### Option A — Universal Local Run via `uv` (Windows PowerShell, Windows CMD, macOS & Linux)

This is the recommended universal method. It needs **no Docker** and **no GNU `make`**, and runs the exact same end-to-end verification pipeline on all operating systems.

**One-time prerequisite (if `uv` — a fast deterministic Python package manager — is not installed yet):**
- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS / Linux:**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

**Run full verification (`18` tests + `50×504` simulation + SHA-256 audit + `10×` benchmark):**
```bash
uv run --locked python -m src.main
```

**Launch the interactive 4-tab Web Dashboard (all OSes):**
```bash
uv run --locked python -m src.main --serve
```
Then open **[http://localhost:8000](http://localhost:8000)** in any browser.

---

### Option B — Universal Container Run via Docker (Zero Python Setup)

Works identically on Windows, macOS, and Linux Docker Desktop without installing Python or `uv`.

```bash
# 1. Build the deterministic offline image (< 350 MB)
docker build --no-cache -t yubi-p5-pms .

# 2. Run the full test suite + 50x504 simulation + 10x benchmark (< 180s)
docker run --rm yubi-p5-pms

# 3. Launch the interactive Web Dashboard on http://localhost:8000
docker run --rm -p 8000:8000 yubi-p5-pms serve
```
*(Windows PowerShell 5.1 tip: run each command separately or separate commands with `;` instead of `&&`.)*

---

### Option C — Makefile Shortcuts (macOS / Linux / Windows WSL)

```bash
make run          # Full pipeline: pytest + 50x504 simulation + hash audit + 10x benchmark
make serve        # Launch FastAPI + self-contained dark-mode Web UI on http://localhost:8000
make test         # Run the 18 automated test suites with verbose output
make benchmark    # Run 50x504 simulation + 10x scalability benchmark (skipping pytest)
make check-words  # Verify SUBMISSION.md stays strictly <= 800 words
```

---

### Out-of-Sample & Custom Data Evaluation Flags

Evaluators can verify zero hardcoded logic by testing unseen random seeds or external CSV/JSON market feeds:

```bash
uv run --locked python -m src.main run --seed 777
uv run --locked python -m src.main run --market-csv path/to/unseen_prices.csv
```

---

## 3. System Architecture & Step-by-Step Trading Day Lifecycle

```mermaid
flowchart LR
    M["Market Feed\n(Regime-Switching GBM / CSV)"] --> A1["1. RegimeAgent\n(EWMA Vol & Drawdown)"]
    A1 --> A2["2. StrategistAgent\n(Event-Driven SLSQP Optimizer)"]
    A2 --> A3["3. RebalanceAgent\n(Drift-Band & FIFO Tax-Aware)"]
    A3 --> A4["4. RiskAgent\n(95% VaR / CVaR Screen)"]
    A4 -->|"Phase A: SELLs\nPhase B: BUYs"| FW["PreTradeComplianceFirewall\n(12 Invariants + SEBI PMS 2026\n+ HMAC ApprovedOrder Token)"]
    FW -->|"Signed Token Only"| EX["ExecutionSimulator\n(Slippage, Brokerage/STT, Partial Fills)"]
    EX -->|"Exact Decimal\nDouble-Entry"| LED["AuditLedger\n(FIFO Tax Lots + SHA-256 Hash Chain)"]
    FW -.->|"Rejected Proposals"| LED
    LED --> API["FastAPI + 4-Tab Offline UI"]
```

### What Happens Inside a Single Simulated Trading Day

1. **Market Pricing & Regime Detection (`MarketEngine` → `RegimeAgent`):**
   Daily asset prices evolve via correlated **GBM** (*Geometric Brownian Motion* — standard stochastic price path model) for equities/gold and **Ornstein-Uhlenbeck Mean Reversion** (*a pull keeping bond prices anchored near coupon accrual*) for fixed income. `RegimeAgent` observes *only past and current prices* (zero future lookahead) using **EWMA** (*Exponentially Weighted Moving Average* — giving higher weight to recent shocks) covariance and classifies the market into `BULL`, `HIGH_VOL`, `CREDIT_STRESS`, or `CRASH`.
2. **Event-Driven Target Optimization (`StrategistAgent`):**
   When the portfolio initializes, hits a 15-day rebalance cadence, experiences a confirmed stress regime shift (`CRASH`/`CREDIT_STRESS`), or needs an IPS cure, `StrategistAgent` solves a constrained **SLSQP** (*Sequential Least Squares Programming* — fast gradient-based mathematical optimizer) problem tailored to each client's risk limits, exclusions, and cash buffer. On calm in-between days, it reuses cached warm-started weights (`92.3%` cache hit rate).
3. **Tax-Aware Drift Rebalancing & Idle Cash Sweep (`RebalanceAgent`):**
   Compares current portfolio weights against target weights. If an asset drifted beyond `4.5%` (or violates an updated IPS rule), `RebalanceAgent` issues integer lot-sized sell/buy proposals while checking **FIFO Tax Lots** (*First-In, First-Out tracking of each purchase batch so selling prefers older holdings and minimizes short-term capital gains tax*), and automatically sweeps surplus cash above `min_cash_reserve_pct + 1%` into `LIQUID_ETF` / `GSEC_10Y` to eliminate dead `0%` cash drag.
4. **Tail-Risk Pre-Screening (`RiskAgent`):**
   Computes portfolio 95% **VaR** (*Value at Risk* — worst expected daily loss at 95% confidence) and **CVaR** (*Conditional Value at Risk* — average loss in the worst 5% tail) and throttles aggressive risk-increasing buys during `CRASH` regimes.
5. **Sequential Firewall, Two-Phase Settlement & Hash-Chained Ledger (`PreTradeComplianceFirewall` → `ExecutionSimulator` → `AuditLedger`):**
   Every tick executes in **Two-Phase Tick Settlement**: all `SELL` proposals are validated, executed, and settled into the **Double-Entry Ledger** (*an accounting system where every rupee leaving cash is mathematically matched by asset value plus fees, preventing money from appearing or disappearing*) *first*, and only then are `BUY` proposals evaluated against true settled cash. Every approved and rejected decision is sealed into a **SHA-256 Hash Chain** (*a cryptographic chain where each record hashes the previous record's hash + payload, making retroactive tampering mathematically detectable*).

---

## 4. Architectural Decisions & Why We Made Them (Trade-Offs Explained)

1. **Deterministic Multi-Agent Software Pipeline vs. Live LLM-in-the-Loop:**
   - *Decision:* Specialized deterministic Python/NumPy/SciPy agents instead of calling external LLM APIs per trading tick.
   - *Why:* Calling an LLM for 50 accounts × 504 days (`25,200` decisions) would fail offline Docker checks, introduce API latency, and risk non-deterministic hallucinations. Deterministic quantitative agents guarantee reproducibility (`seed=42` always produces identical INR balances to the paisa) and run end-to-end in `32.82s`.
2. **Structural Firewall Enforcement via HMAC-Signed `ApprovedOrder` Tokens:**
   - *Decision:* `ExecutionSimulator` rejects any order unless it carries a cryptographic **HMAC** (*Hash-based Message Authentication Code* — a tamper-proof cryptographic stamp proving an order was approved by the firewall) minted using the firewall's private in-memory secret.
   - *Why:* A plain helper function like `if is_compliant(order):` can be accidentally bypassed by a buggy caller. Cryptographic token gating makes unapproved execution structurally impossible.
3. **Python `Decimal` (`ROUND_HALF_EVEN`) for Accounting vs. `NumPy/SciPy` Floats for Optimization:**
   - *Decision:* Run `scipy.optimize` in 64-bit floats for fast matrix math, then convert quantities to integer lots and execute **100% of cash, prices, fees, and NAV** (*Net Asset Value* — a client's total live account worth: Cash + Current Market Value of all held assets) in `decimal.Decimal` using banker's rounding (`ROUND_HALF_EVEN`).
   - *Why:* Binary floats (`0.1 + 0.2 != 0.3`) accumulate subtle paisa rounding drift across thousands of trades, breaking exact double-entry conservation.
4. **Sequential Projected-State Batch Validation & Two-Phase Tick Settlement:**
   - *Decision:* Evaluate same-tick orders sequentially against a cloned projected portfolio state, and settle all `SELL`s before validating `BUY`s.
   - *Why:* During development, our invariant tests caught a subtle real bug: when an illiquid unlisted-debt `SELL` received a `PARTIAL_FILL` (~65%) under market stress, pre-crediting 100% of expected sell proceeds allowed same-tick `BUY`s to dip cash below `min_cash_reserve_pct`. Settling `SELL`s first eliminated those 6 breaches completely (`6 → 0`).
5. **Worst-Case Slippage & Fee Reservation (`max_total_cost`):**
   - *Decision:* Reserve cash for every `BUY` using `mark_price * (1 + 25 bps)` **Slippage** (*the difference between the quote price when an order is placed and the slightly worse actual fill price*) plus worst-case brokerage and **STT** (*Securities Transaction Tax* — statutory Indian equity transaction tax), locked inside `ApprovedOrder.max_total_cost`.
   - *Why:* Reserving cash only at mark price can cause post-trade cash reserves to slip below the legal floor once execution fees settle.
6. **Event-Driven Optimization Cadence + Regime Hysteresis:**
   - *Decision:* Run SLSQP only on inception, 15-day intervals, IPS cures, or stress regime shifts guarded by a 3-day **Hysteresis** (*requiring sustained confirmation before switching states so brief noise does not trigger flip-flopping*).
   - *Why:* Optimizing all 50 accounts every day wastes CPU and causes buy-high/sell-low whipsaw; event-driven caching cuts optimization calls by `92.3%`.
7. **Passive Market Drift vs. Active Trade Breaches:**
   - *Decision:* Distinguish **Passive Market Drift** (*when an existing asset rallies in price and crosses a weight cap on its own without any trade*) from active breaches: block any `BUY` that creates or worsens a cap breach, while allowing `SELL` orders that strictly reduce the breach.
   - *Why:* Blocking all trades on an over-cap position would trap the portfolio unable to cure itself.
8. **Per-Client SHA-256 Hash-Chained Audit Ledger:**
   - *Decision:* Append both executed trades and firewall-rejected proposals to `AuditLedger` linked by `SHA256(prev_hash || canonical_payload)`.
   - *Why:* Proves post-hoc that zero unapproved orders reached the ledger and detects any tampering down to a single digit.
9. **Offline Self-Contained 4-Tab Dashboard (Zero External CDNs):**
   - *Decision:* Hand-crafted HTML/CSS/Canvas/JS in `src/api/static/` served directly by FastAPI with zero external CDN scripts, fonts, or Node build steps.
   - *Why:* Works identically inside air-gapped Docker containers and live Yubi defense sessions with zero network failures.

---

## 5. The 12 Non-Negotiable Compliance Invariants

| Rule ID | Plain-English Meaning | SEBI PMS 2026 / Fiduciary Rationale | How It Is Tested |
|---|---|---|---|
| `INV-01` | Cash cannot go negative or drop below client's cash reserve floor on BUYs (zero leverage) | Protects client liquidity buffer using worst-case slippage + fees | `test_compliance_adversarial.py`, `test_property_hypothesis.py` |
| `INV-02` | Minimum ₹50,00,000 PMS corpus, integral lot size & ₹25,000 min order notional | Enforces SEBI (Portfolio Managers) Regulations 2026 ticket-size floor | `test_compliance_adversarial.py`, `test_invariants.py` |
| `INV-03` | Asset risk score (1–10) cannot exceed client's `max_asset_risk_score` | Prevents Conservative clients from buying high-beta mid/small-cap equity | `test_compliance_adversarial.py`, `test_api.py` (`risk` preset) |
| `INV-04` | Zero allocation to restricted tickers, excluded sectors, or non-ESG assets (if ESG-only) | Upholds binding client ethical & sector exclusions | `test_compliance_adversarial.py`, `test_api.py` (`esg` preset) |
| `INV-05` | Non-sovereign single-issuer weight `<= max_single_issuer_pct` (10%–15%) | Prevents single-company default concentration risk | `test_compliance_adversarial.py` (including passive-drift cure) |
| `INV-06` | Aggregate sector weight `<= max_sector_pct` (25%–35%) | Ensures cross-sector diversification | `test_compliance_adversarial.py`, `test_property_hypothesis.py` |
| `INV-07` | Unlisted IG debt strictly `0%` without consent; `<= 10%` AUM with consent | Direct SEBI PMS 2026 unlisted debt ceiling enforcement | `test_compliance_adversarial.py`, `test_api.py` (`unlisted` preset) |
| `INV-08` | Aggregate corporate/associate group exposure strictly `<= 25%` of AUM | Direct SEBI PMS 2026 group-exposure cap (tested across Tata/HDFC/Reliance) | `test_compliance_adversarial.py` (cumulative multi-order batch) |
| `INV-09` | Rolling 30-day portfolio turnover bounded by `max_monthly_turnover_pct` | Prevents excessive churning & fee drag (exempts cures/de-escalation sells) | `test_compliance_adversarial.py` |
| `INV-10` | Exact `Decimal` conservation: `Cash + Σ(Q×P) = NAV` and `ΔCash + Notional + Fees = 0` | Guarantees zero accounting drift or phantom rupees | `test_ledger_accounting.py`, `test_invariants.py` |
| `INV-11` | **Fail-Closed Circuit Breaker** (*halts trading automatically rather than guessing*) on `NaN`, `<= 0`, stale, or `>45%` spike quotes | Prevents catastrophic execution on corrupt market feeds | `test_compliance_adversarial.py`, `test_api.py` (`nan` preset) |
| `INV-12` | Per-client SHA-256 hash-chained audit trail across all approved & rejected orders | Cryptographic non-repudiation & tamper detection | `test_ledger_accounting.py`, `test_invariants.py` |

---

## 6. Understanding the Results & Benchmarks

Exact measurements from the latest verified run (`reports/benchmark_report.json`, `seed=42`, risk-free rate `rf=6.0%` p.a. matching Indian 91-day T-bills):

| Metric | Measured Value | What This Proves |
|---|---:|---|
| **Pytest Suite** | `18 / 18` passed (`12.95 s`) | Unit, ledger, adversarial, Hypothesis fuzzing, `-35%` crash, IPS downgrade, CSV, and API checks all pass |
| **Fleet Return / CAGR** | `+20.47%` / `9.76%` **CAGR** (*Compound Annual Growth Rate*) | Positive compounding across 50 heterogeneous accounts despite volatile/stress regimes |
| **Sharpe / Sortino / Calmar** | `0.496` / `0.731` / `1.072` | **Sharpe Ratio** (*excess return / total vol*), **Sortino Ratio** (*excess return / downside vol*), **Calmar Ratio** (*CAGR / Max Drawdown*) |
| **Tracking Error** | `2.63%` | **Tracking Error** (*volatility of return difference vs. the 50/50 benchmark index*) |
| **50×504 Simulation Runtime** | `5.477 s` (`4,601.0` acct-days/s) | High-throughput execution despite exact `Decimal` accounting and SLSQP optimization |
| **Tick Latency (p50 / p95 / p99)** | `2.93 / 81.82 / 123.51 ms` | **p50 / p95 / p99 Latency** (*median, 95th-percentile, and slowest-1% daily fleet tick time across all 50 accounts*) |
| **10× Scalability (`500×100`)** | `13.986 s` (`3,575.0` acct-days/s, `0` breaches) | Linear scaling at 10× client count (`500` accounts × `100` days = `50,000` account-days) |
| **Out-of-Sample Generalization (5 Seeds)** | `seed=101`: `+11.70%` (`-6.24%` DD vs `-7.97%`)<br>`seed=777`: `+51.06%` (`1.744` Sharpe, `-4.88%` DD)<br>`seed=2026`: `+7.19%` (`-8.00%` DD vs `-10.62%`)<br>`seed=999`: `+29.16%` (`0.967` Sharpe, `-4.69%` DD) | `0` active breaches and **lower Max Drawdown than the 50/50 benchmark across all 5 unseen seeds** |

### Inside the 4-Tab Interactive Dashboard (`--serve` / `make serve`)
1. **`Overview`:** Single-line executive KPI strip, interactive `Fleet NAV vs. 50/50 Benchmark` canvas with hover crosshair & regime bands, Risk-Profile Cohort comparison, and the 12-Invariant Matrix.
2. **`Clients (50)`:** Sortable/searchable master-detail explorer displaying each client's IPS guardrail chips, normalized NAV curve, reconciled `CASH_INR` + asset holdings summing to `100%`, and SHA-256 audit blotter with one-click hash copy.
3. **`Firewall Lab`:** Interactive attack workbench with 5 one-click adversarial presets (`Risk Ceiling`, `Unlisted Debt`, `Non-ESG`, `Cash Overdraw`, `Corrupt Price`) returning a structured rule verdict banner, HMAC mint status, audit hash link, and expandable raw JSON.
4. **`Benchmarks & Audit`:** Live tick latency percentiles, optimization cache hit rate, execution/partial-fill counts, and recent fleet firewall decisions.

---

## 7. Repository Structure & File-by-File Guide

```text
yubi-challenge-p5-autonomous-pms/
├── README.md                              # Complete engineering guide, architecture & cross-OS quickstart
├── SUBMISSION.md                          # <= 800-word technical report matching all 8 Yubi sections
├── Dockerfile                             # Multi-stage python:3.13-slim-bookworm production image (< 350 MB)
├── Makefile                               # Unix shortcuts: run, test, benchmark, serve, docker-run, check-words
├── pyproject.toml                         # Strictly pinned dependencies (==) for reproducible builds
├── uv.lock                                # Deterministic lockfile across Windows, macOS, and Linux
├── .github/workflows/docker-verify.yml    # CI verifying Linux Docker cold-build + Windows/macOS/Linux uv runs
├── src/
│   ├── main.py                            # Universal cross-OS CLI entrypoint (run / benchmark / --serve)
│   ├── config/
│   │   ├── settings.py                    # Typed Pydantic v2 config (seed, horizon, SEBI caps, slippage/fees)
│   │   └── universe.py                    # 16 multi-asset instruments (Equities, G-Sec, AAA/AA NCDs, Unlisted IG, Gold)
│   ├── market/
│   │   ├── generator.py                   # 4-regime Markov-switching correlated GBM + mean-reverting bond curves
│   │   └── loader.py                      # External CSV/JSON market feed loader for out-of-sample evaluation
│   ├── domain/
│   │   ├── models.py                      # Strict Pydantic v2 + Decimal schemas & HMAC ApprovedOrder token
│   │   ├── client_factory.py              # Procedural generator for 50 heterogeneous client IPS profiles
│   │   └── ledger.py                      # Double-entry accounting ledger, FIFO tax lots & SHA-256 hash chain
│   ├── compliance/
│   │   ├── rules.py                       # Modular SEBI PMS 2026 rules, fee bounds & exposure aggregators
│   │   └── firewall.py                    # Unbypassable 12-invariant PreTradeComplianceFirewall + HMAC minting
│   ├── execution/
│   │   └── simulator.py                   # Slippage, STT/brokerage fees, partial fills & max_total_cost gate
│   ├── agents/
│   │   ├── base.py                        # Typed AgentMessage & deterministic inter-agent MessageBus
│   │   ├── regime_agent.py                # Agent 1: Causal EWMA covariance & 3-day hysteresis regime detector
│   │   ├── strategist_agent.py            # Agent 2: Event-driven constrained SLSQP optimizer with warm starts
│   │   ├── rebalance_agent.py             # Agent 3: Drift-band, compliance-cure & FIFO STCG-aware order builder
│   │   ├── risk_agent.py                  # Agent 4: Portfolio 95% VaR/CVaR pre-screening monitor
│   │   └── orchestrator.py                # Coordinates 50x504 Two-Phase Tick Settlement loop
│   ├── analytics/
│   │   ├── metrics.py                     # Sharpe, Sortino, Calmar, Max DD, p50/p95/p99 & 10x scalability bench
│   │   └── reporter.py                    # JSON report exporter & Rich terminal summary tables
│   └── api/
│       ├── server.py                      # FastAPI REST endpoints & live POST /api/firewall/test-trade
│       └── static/                        # Offline dark-mode 4-tab UI (index.html, styles.css, app.js)
└── tests/
    ├── test_invariants.py                 # Full 50x504 formal verification of all 12 system invariants
    ├── test_compliance_adversarial.py     # Rogue agent attacks proving 100% block rate + passive-drift cure
    ├── test_property_hypothesis.py        # Hypothesis property-based fuzzing across randomized IPS & batches
    ├── test_ledger_accounting.py          # Double-entry conservation, FIFO lots & SHA-256 tamper detection
    ├── test_stress_and_ood.py             # -35% crash shock, mid-horizon IPS downgrade, CSV feed & concurrency
    └── test_api.py                        # End-to-end FastAPI & 5 adversarial preset endpoint tests
```

---

## 8. Glossary of Finance & Systems Terms

| Term | Plain-English Definition |
|---|---|
| **AUM** | *Assets Under Management* — total market value of cash and investments managed across client accounts. |
| **CAGR** | *Compound Annual Growth Rate* — smoothed yearly percentage return over a multi-year period. |
| **Calmar Ratio** | Annualized return divided by the absolute Max Drawdown; measures return relative to worst-case loss. |
| **Double-Entry Accounting** | Bookkeeping invariant where every cash debit/credit equals the exact asset notional plus fees (`ΔCash + Notional + Fees = 0`). |
| **EWMA** | *Exponentially Weighted Moving Average* — risk estimator placing greater weight on recent market movements. |
| **Fail-Closed** | Safety design that halts or blocks execution whenever input prices are missing, negative, `NaN`, or corrupted. |
| **FIFO** | *First-In, First-Out* — tax-lot accounting rule that sells the oldest purchased units of an asset first. |
| **HMAC** | *Hash-based Message Authentication Code* — cryptographic signature verifying an order token came genuinely from the firewall. |
| **Hysteresis** | Requiring a signal to persist for multiple consecutive days before changing state, preventing rapid back-and-forth flickering. |
| **IPS** | *Investment Policy Statement* — binding mandate specifying a client's risk limits, exclusions, cash floor, and concentration caps. |
| **NAV** | *Net Asset Value* — total live worth of an account (`Cash + Σ Quantity × Market Price`). |
| **NCD** | *Non-Convertible Debenture* — fixed-income corporate debt instrument that cannot be converted into equity shares. |
| **PMS** | *Portfolio Management Services* — segregated, customized investment accounts governed by SEBI regulations in India. |
| **SEBI** | *Securities and Exchange Board of India* — statutory Indian capital-markets regulator. |
| **SHA-256 Hash Chain** | Tamper-evident cryptographic log where each entry embeds the SHA-256 digest of the previous entry (`hash_n = SHA256(hash_{n-1} \|\| payload)`). |
| **Sharpe Ratio** | Excess annualized return above the `6.0%` risk-free rate divided by annualized return volatility. |
| **Slippage** | Price difference between the quoted mark price and the actual market execution price due to liquidity/spread. |
| **Sortino Ratio** | Excess annualized return divided strictly by downside volatility (penalizing only negative swings). |
| **VaR / CVaR** | *Value at Risk / Conditional Value at Risk* — 95% confidence worst-day loss threshold and expected loss beyond that threshold. |
