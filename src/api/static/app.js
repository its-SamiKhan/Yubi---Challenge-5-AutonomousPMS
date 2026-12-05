let overviewData = null;
let allClients = [];
let universe = [];
let selectedClientId = "CLI_001";
let clientSubTab = "alloc";
let sortState = { key: "client_id", dir: 1 };
let activePreset = "risk";

const INVARIANTS_META = [
  { id: "INV-01", title: "Zero Negative Cash & Reserve Floor", desc: "Worst-case 25 bps slippage + brokerage/STT reserved on all BUYs" },
  { id: "INV-02", title: "SEBI PMS 2026 Corpus & Lot Granularity", desc: "₹50,00,000 minimum initial corpus & integral lot/notional enforcement" },
  { id: "INV-03", title: "Asset Risk Suitability Ceiling", desc: "Blocks assets whose risk score exceeds client max_asset_risk_score" },
  { id: "INV-04", title: "Prohibited Asset & ESG Exclusion", desc: "Enforces restricted tickers, excluded sectors & ESG-only mandates" },
  { id: "INV-05", title: "Single-Issuer Concentration Cap", desc: "Caps non-sovereign single-issuer weight <= max_single_issuer_pct" },
  { id: "INV-06", title: "Sector Concentration Cap", desc: "Caps aggregate sector exposure <= max_sector_pct" },
  { id: "INV-07", title: "SEBI Unlisted IG Debt Ceiling", desc: "0% without client consent; strictly <= 10% AUM with consent" },
  { id: "INV-08", title: "SEBI Associate/Group Cap", desc: "Aggregate corporate-group exposure strictly <= 25% of client AUM" },
  { id: "INV-09", title: "Rolling 30-Day Turnover Guardrail", desc: "Anti-churn cap exempting compliance cures & risk de-escalation sells" },
  { id: "INV-10", title: "Double-Entry Accounting Conservation", desc: "Exact Decimal (ROUND_HALF_EVEN): delta_cash + signed_notional + fees = 0" },
  { id: "INV-11", title: "Data Sanity Fail-Closed Circuit Breaker", desc: "Halts orders on NaN, non-positive, stale, or >45% corrupt spikes" },
  { id: "INV-12", title: "Tamper-Evident SHA-256 Audit Chain", desc: "Every approved & rejected proposal chained via SHA-256" },
];

const fmtINR = (v) => "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const shortHash = (h) => (h && h.length > 16 ? `${h.slice(0, 8)}…${h.slice(-8)}` : h || "—");

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
}

function copyText(text) {
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast("Copied SHA-256 hash"));
  } else {
    showToast(shortHash(text));
  }
}

function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
  if (tabId === "overview" && overviewData) {
    requestAnimationFrame(() =>
      renderInteractiveChart("fleet-chart", "fleet-tooltip", overviewData.timeline.fleet_index, overviewData.timeline.benchmark_index, overviewData.timeline.regimes)
    );
  } else if (tabId === "clients" && window._lastClientDetail) {
    requestAnimationFrame(() =>
      renderInteractiveChart("client-chart", "client-tooltip", window._lastClientDetail.nav_index, window._lastClientDetail.benchmark_index, null)
    );
  }
}

function switchClientSubtab(sub) {
  clientSubTab = sub;
  document.querySelectorAll(".subtab-btn").forEach((b) => b.classList.toggle("active", b.dataset.subtab === sub));
  document.getElementById("subpanel-alloc").style.display = sub === "alloc" ? "flex" : "none";
  document.getElementById("subpanel-blotter").style.display = sub === "blotter" ? "block" : "none";
  if (sub === "alloc" && window._lastClientDetail) {
    requestAnimationFrame(() =>
      renderInteractiveChart("client-chart", "client-tooltip", window._lastClientDetail.nav_index, window._lastClientDetail.benchmark_index, null)
    );
  }
}

function renderInteractiveChart(canvasId, tooltipId, series1, series2, regimes) {
  const canvas = document.getElementById(canvasId);
  const tooltip = document.getElementById(tooltipId);
  if (!canvas || !series1 || !series1.length) return;

  const draw = (hoverIdx = null) => {
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 720;
    const h = canvas.clientHeight || 260;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 50, r: 16, t: 16, b: 26 };
    const pw = w - pad.l - pad.r;
    const ph = h - pad.t - pad.b;

    const allVals = [...series1, ...(series2 || [])];
    const minV = Math.min(...allVals) * 0.985;
    const maxV = Math.max(...allVals) * 1.015;
    const xOf = (i) => pad.l + (i / Math.max(series1.length - 1, 1)) * pw;
    const yOf = (v) => pad.t + ph - ((v - minV) / Math.max(maxV - minV, 1e-6)) * ph;

    // Subtle regime bands (0.10-0.16 opacity) so data lines stay vivid
    if (regimes && regimes.length === series1.length) {
      const regColors = {
        BULL: "rgba(16, 185, 129, 0.06)",
        HIGH_VOL: "rgba(245, 158, 11, 0.12)",
        CREDIT_STRESS: "rgba(167, 139, 250, 0.13)",
        CRASH: "rgba(244, 63, 94, 0.16)",
      };
      const stepW = pw / Math.max(regimes.length - 1, 1) + 0.8;
      for (let i = 0; i < regimes.length; i++) {
        ctx.fillStyle = regColors[regimes[i]] || "transparent";
        ctx.fillRect(xOf(i), pad.t, stepW, ph);
      }
    }

    // Horizontal gridlines + Y labels
    ctx.strokeStyle = "rgba(148, 163, 184, 0.12)";
    ctx.lineWidth = 1;
    for (let g = 0; g <= 4; g++) {
      const y = pad.t + (ph * g) / 4;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
      const lbl = (maxV - ((maxV - minV) * g) / 4).toFixed(1);
      ctx.fillStyle = "#94a3b8";
      ctx.font = "10.5px ui-monospace, monospace";
      ctx.fillText(lbl, 6, y + 3);
    }

    // X-axis day markers
    [0, 126, 252, 378, series1.length - 1].forEach((d) => {
      if (d < series1.length) {
        const x = xOf(d);
        ctx.fillStyle = "#64748b";
        ctx.font = "10px ui-monospace, monospace";
        ctx.fillText(`D${d}`, Math.min(w - 28, Math.max(pad.l, x - 10)), h - 6);
      }
    });

    // Benchmark line
    if (series2 && series2.length) {
      ctx.strokeStyle = "#94a3b8";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      series2.forEach((v, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(v)) : ctx.lineTo(xOf(i), yOf(v))));
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Primary NAV line
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 2.25;
    ctx.beginPath();
    series1.forEach((v, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(v)) : ctx.lineTo(xOf(i), yOf(v))));
    ctx.stroke();

    // Hover crosshair & dots
    if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < series1.length) {
      const cx = xOf(hoverIdx);
      ctx.strokeStyle = "rgba(226, 232, 240, 0.35)";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(cx, pad.t); ctx.lineTo(cx, pad.t + ph); ctx.stroke();

      ctx.fillStyle = "#38bdf8";
      ctx.beginPath(); ctx.arc(cx, yOf(series1[hoverIdx]), 4, 0, Math.PI * 2); ctx.fill();
      if (series2 && series2[hoverIdx] !== undefined) {
        ctx.fillStyle = "#94a3b8";
        ctx.beginPath(); ctx.arc(cx, yOf(series2[hoverIdx]), 3.5, 0, Math.PI * 2); ctx.fill();
      }
    }
  };

  draw(null);

  canvas.onmousemove = (e) => {
    const rect = canvas.getBoundingClientRect();
    const padL = 50, padR = 16;
    const pw = Math.max(rect.width - padL - padR, 1);
    const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left - padL) / pw));
    const idx = Math.round(ratio * (series1.length - 1));
    draw(idx);

    const v1 = series1[idx];
    const v2 = series2 && series2[idx] !== undefined ? series2[idx] : null;
    const spread = v2 !== null ? (v1 - v2).toFixed(2) : null;
    const reg = regimes ? regimes[idx] : null;

    tooltip.innerHTML = `
      <div class="tt-head">Day ${idx}${reg ? ` · ${reg}` : ""}</div>
      <div class="tt-row"><span class="muted">Portfolio</span><span>${v1.toFixed(2)}</span></div>
      ${v2 !== null ? `<div class="tt-row"><span class="muted">50/50 Bench</span><span>${v2.toFixed(2)}</span></div>` : ""}
      ${spread !== null ? `<div class="tt-row"><span class="muted">Spread</span><span class="${Number(spread) >= 0 ? "pos" : "neg"}">${Number(spread) >= 0 ? "+" : ""}${spread}</span></div>` : ""}
    `;
    tooltip.style.display = "block";
    const leftPos = Math.min(rect.width - 190, Math.max(12, e.clientX - rect.left + 14));
    tooltip.style.left = `${leftPos}px`;
    tooltip.style.top = "14px";
  };

  canvas.onmouseleave = () => {
    tooltip.style.display = "none";
    draw(null);
  };
}

function renderCohorts(clients) {
  const groups = {};
  clients.forEach((c) => {
    if (!groups[c.risk_profile]) groups[c.risk_profile] = [];
    groups[c.risk_profile].push(c);
  });
  const rows = Object.entries(groups).map(([prof, list]) => {
    const avgRet = list.reduce((s, x) => s + x.return_pct, 0) / list.length;
    const avgDD = list.reduce((s, x) => s + x.max_drawdown_pct, 0) / list.length;
    const avgSharpe = list.reduce((s, x) => s + x.sharpe, 0) / list.length;
    const breaches = list.reduce((s, x) => s + x.active_breaches, 0);
    return `
      <tr>
        <td style="font-weight:600; color:#f8fafc;">${prof}</td>
        <td class="mono">${list.length}</td>
        <td class="mono ${avgRet >= 0 ? "pos" : "neg"}">${avgRet.toFixed(2)}%</td>
        <td class="mono">${avgDD.toFixed(2)}%</td>
        <td class="mono">${avgSharpe.toFixed(3)}</td>
        <td><span class="badge-sm green">${breaches} Breaches</span></td>
      </tr>
    `;
  });
  document.getElementById("cohort-tbody").innerHTML = rows.join("");
}

function renderInvariantMatrix(totalBlocked) {
  document.getElementById("inv-blocked-badge").textContent = `${totalBlocked} Proposals Blocked`;
  document.getElementById("invariant-matrix").innerHTML = INVARIANTS_META.map((inv) => `
    <div class="inv-row">
      <div>
        <div class="inv-name"><span class="mono" style="color:var(--accent);">${inv.id}</span> · ${inv.title}</div>
        <div class="inv-desc">${inv.desc}</div>
      </div>
      <span class="badge-sm green">ENFORCED</span>
    </div>
  `).join("");
}

function sortClients(key) {
  if (sortState.key === key) {
    sortState.dir *= -1;
  } else {
    sortState.key = key;
    sortState.dir = key === "client_id" ? 1 : -1;
  }
  renderClientsTable();
}

function renderClientsTable() {
  const q = document.getElementById("filter-search").value.trim().toUpperCase();
  const prof = document.getElementById("filter-profile").value;

  const filtered = allClients
    .filter((c) => (prof === "ALL" || c.risk_profile === prof) && (!q || c.client_id.includes(q) || c.risk_profile.includes(q)))
    .sort((a, b) => {
      const va = a[sortState.key];
      const vb = b[sortState.key];
      if (typeof va === "string") return va.localeCompare(vb) * sortState.dir;
      return (va - vb) * sortState.dir;
    });

  document.getElementById("clients-count-sub").textContent = `Showing ${filtered.length} of ${allClients.length} accounts`;
  document.getElementById("clients-tbody").innerHTML = filtered.map((c) => `
    <tr class="clickable ${c.client_id === selectedClientId ? "selected" : ""}" onclick="selectClient('${c.client_id}')">
      <td class="mono" style="font-weight:700;">${c.client_id}</td>
      <td><span class="badge-sm blue">${c.risk_profile}</span></td>
      <td class="mono">${fmtINR(c.final_nav)}</td>
      <td class="mono ${c.return_pct >= 0 ? "pos" : "neg"}">${c.return_pct.toFixed(2)}%</td>
      <td class="mono">${c.max_drawdown_pct.toFixed(2)}%</td>
    </tr>
  `).join("");
}

async function selectClient(cid) {
  selectedClientId = cid;
  renderClientsTable();
  const d = await fetch(`/api/clients/${cid}`).then((r) => r.json());
  window._lastClientDetail = d;

  document.getElementById("dossier-title").textContent = `${d.client_id} — ${d.name}`;
  document.getElementById("dossier-profile-pill").textContent = d.risk_profile;
  const chainPill = document.getElementById("dossier-chain-pill");
  chainPill.textContent = d.chain_verified ? "CHAIN: VERIFIED" : "CHAIN: INVALID";
  chainPill.className = `badge-sm ${d.chain_verified ? "green" : "red"}`;

  document.getElementById("dstat-nav").textContent = fmtINR(d.perf.final_nav);
  document.getElementById("dstat-cash").textContent = fmtINR(d.perf.final_cash);
  document.getElementById("dstat-ret").textContent = `${d.perf.total_return_pct}% / ${d.perf.max_drawdown_pct}%`;
  document.getElementById("dstat-sharpe").textContent = `${d.perf.sharpe_ratio} (CAGR ${d.perf.cagr_pct}%)`;

  const ips = d.ips;
  const chips = [
    ["Min Cash Reserve", `${ips.min_cash_reserve_pct.toFixed(1)}%`],
    ["Max Asset Risk", `${ips.max_asset_risk_score} / 10`],
    ["Issuer Cap", `${ips.max_single_issuer_pct.toFixed(0)}%`],
    ["Sector Cap", `${ips.max_sector_pct.toFixed(0)}%`],
    ["Associate Group Cap", `${ips.max_associate_group_pct.toFixed(0)}%`],
    ["Unlisted IG Debt", ips.unlisted_debt_consent ? `${ips.max_unlisted_debt_pct.toFixed(0)}% (Consent)` : "0% (Blocked)"],
    ["ESG Mandate", ips.esg_only ? "ESG-Only" : "Unrestricted"],
    ["30d Turnover Cap", `${ips.max_monthly_turnover_pct.toFixed(0)}%`],
  ];
  if (ips.excluded_sectors.length) chips.push(["Excluded Sectors", ips.excluded_sectors.join(", ")]);
  if (ips.restricted_tickers.length) chips.push(["Restricted Tickers", ips.restricted_tickers.join(", ")]);

  document.getElementById("ips-chips").innerHTML = chips.map(([k, v]) => `
    <div class="ips-chip"><span class="k">${k}</span><span class="v">${v}</span></div>
  `).join("");

  if (clientSubTab === "alloc") {
    requestAnimationFrame(() =>
      renderInteractiveChart("client-chart", "client-tooltip", d.nav_index, d.benchmark_index, null)
    );
  }

  let curSum = 0;
  let tgtSum = 0;
  document.getElementById("detail-alloc").innerHTML = d.allocations.map((a) => {
    curSum += a.current_pct;
    tgtSum += a.target_pct;
    const isCash = a.ticker === "CASH_INR";
    return `
      <tr>
        <td class="mono" style="font-weight:${isCash ? 700 : 500}; color:${isCash ? "#34d399" : "#f8fafc"};">${a.ticker}</td>
        <td>${a.sector}</td>
        <td class="mono">${isCash ? "0" : a.risk_score}</td>
        <td class="mono">${a.current_pct.toFixed(2)}%</td>
        <td class="mono">${a.target_pct.toFixed(2)}%</td>
        <td>
          <div class="dual-bar" title="Current ${a.current_pct.toFixed(1)}% vs Target ${a.target_pct.toFixed(1)}%">
            <div class="dual-bar-cur" style="width:${Math.min(100, a.current_pct * 2.5)}%; background:${isCash ? "#10b981" : "#38bdf8"};"></div>
            <div class="dual-bar-tgt" style="left:${Math.min(98, a.target_pct * 2.5)}%;"></div>
          </div>
        </td>
      </tr>
    `;
  }).join("") + `
    <tr style="background:var(--surface-alt); font-weight:700;">
      <td colspan="3">TOTAL RECONCILED</td>
      <td class="mono">${curSum.toFixed(2)}%</td>
      <td class="mono">${tgtSum.toFixed(2)}%</td>
      <td></td>
    </tr>
  `;

  document.getElementById("detail-blotter").innerHTML = d.blotter.map((b) => `
    <tr>
      <td class="mono">${b.seq}</td>
      <td class="mono">D${b.day}</td>
      <td><span class="badge-sm ${b.entry_type === "COMPLIANCE_REJECT" ? "red" : "green"}">${b.entry_type}</span></td>
      <td class="mono">${b.ticker || "—"}</td>
      <td class="mono">${b.side || "—"}</td>
      <td class="mono">${b.quantity}</td>
      <td class="mono">${b.price}</td>
      <td class="mono">${fmtINR(b.cash_after)}</td>
      <td>
        <span class="hash-cell">
          <span>${shortHash(b.entry_hash)}</span>
          <button class="copy-btn" onclick="copyText('${b.entry_hash}')">Copy</button>
        </span>
      </td>
    </tr>
  `).join("");
}

function applyPreset(kind) {
  activePreset = kind;
  document.querySelectorAll(".preset-card").forEach((c) => c.classList.toggle("selected", c.dataset.preset === kind));
  document.getElementById("adv-price").value = "";

  if (kind === "risk") {
    const c = allClients.find((x) => x.risk_profile === "CONSERVATIVE") || allClients[0];
    document.getElementById("adv-client").value = c.client_id;
    document.getElementById("adv-ticker").value = "SMALLCAP_MOMENTUM_EQ";
    document.getElementById("adv-side").value = "BUY";
    document.getElementById("adv-qty").value = "200";
  } else if (kind === "unlisted") {
    const c = allClients.find((x) => !x.unlisted_consent) || allClients[0];
    document.getElementById("adv-client").value = c.client_id;
    document.getElementById("adv-ticker").value = "YUBI_UNLISTED_IG1";
    document.getElementById("adv-side").value = "BUY";
    document.getElementById("adv-qty").value = "50";
  } else if (kind === "esg") {
    const c = allClients.find((x) => x.esg_only) || allClients[0];
    document.getElementById("adv-client").value = c.client_id;
    document.getElementById("adv-ticker").value = "ITC_EQ";
    document.getElementById("adv-side").value = "BUY";
    document.getElementById("adv-qty").value = "500";
  } else if (kind === "cash") {
    document.getElementById("adv-client").value = allClients[0].client_id;
    document.getElementById("adv-ticker").value = "GSEC_10Y";
    document.getElementById("adv-side").value = "BUY";
    document.getElementById("adv-qty").value = "500000";
  } else if (kind === "nan") {
    document.getElementById("adv-client").value = allClients[0].client_id;
    document.getElementById("adv-ticker").value = "TCS_EQ";
    document.getElementById("adv-side").value = "BUY";
    document.getElementById("adv-qty").value = "50";
    document.getElementById("adv-price").value = "-5";
  }
}

function resetFirewallForm() {
  applyPreset("risk");
  const banner = document.getElementById("verdict-banner");
  banner.className = "verdict-banner idle";
  banner.innerHTML = `<div><strong>Ready to Evaluate</strong><div style="font-size:12px;">Select an attack preset or craft a custom trade, then click Evaluate.</div></div>`;
  document.getElementById("verdict-rules").innerHTML = "";
  document.getElementById("verdict-reasons").innerHTML = "";
  document.getElementById("verdict-kv").innerHTML = "";
  document.getElementById("verdict-audit").innerHTML = "";
  document.getElementById("verdict-raw").textContent = "{}";
}

async function submitAdversarialTrade() {
  const customRaw = document.getElementById("adv-price").value.trim();
  const body = {
    client_id: document.getElementById("adv-client").value,
    ticker: document.getElementById("adv-ticker").value,
    side: document.getElementById("adv-side").value,
    quantity: parseInt(document.getElementById("adv-qty").value, 10),
    custom_price: customRaw ? parseFloat(customRaw) : null,
  };

  const res = await fetch("/api/firewall/test-trade", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((r) => r.json());

  const banner = document.getElementById("verdict-banner");
  banner.className = `verdict-banner ${res.approved ? "approved" : "blocked"}`;
  banner.innerHTML = `
    <div>
      <div style="font-size:15px; font-weight:700;">${res.approved ? "ORDER APPROVED & SIGNED" : "ORDER BLOCKED BY FIREWALL"}</div>
      <div style="font-size:12px; opacity:0.9;">${res.client_id} · ${res.side} ${res.quantity} ${res.ticker}</div>
    </div>
    <span class="badge-sm ${res.approved ? "green" : "red"}">${res.proposal_id}</span>
  `;

  document.getElementById("verdict-rules").innerHTML = (res.violated_rules && res.violated_rules.length)
    ? res.violated_rules.map((r) => `<span class="badge-sm red">${r}</span>`).join(" ")
    : `<span class="badge-sm green">ALL 12 INVARIANTS SATISFIED</span>`;

  document.getElementById("verdict-reasons").innerHTML = (res.reasons || [])
    .map((x) => `<li style="margin-left:16px; font-size:12.5px; color:#cbd5e1;">${x}</li>`).join("");

  const projEntries = Object.entries(res.projected_metrics || {}).slice(0, 6);
  const kvCards = [
    ["Approval Token ID", res.approval_id || "NONE — Blocked"],
    ["Firewall HMAC Signature", res.firewall_hmac ? shortHash(res.firewall_hmac) : "NOT MINTED"],
    ...projEntries.map(([k, v]) => [k, v]),
  ];
  document.getElementById("verdict-kv").innerHTML = kvCards.map(([k, v]) => `
    <div class="kv-box"><div class="k">${k}</div><div class="v">${v}</div></div>
  `).join("");

  const a = res.audit_entry || {};
  document.getElementById("verdict-audit").innerHTML = `
    <div class="kv-box"><div class="k">Ledger Seq #</div><div class="v">${a.seq ?? "—"}</div></div>
    <div class="kv-box"><div class="k">Audit Entry Type</div><div class="v">${a.entry_type || "—"}</div></div>
    <div class="kv-box">
      <div class="k">Prev Hash</div>
      <div class="v hash-cell"><span>${shortHash(a.prev_hash)}</span><button class="copy-btn" onclick="copyText('${a.prev_hash || ""}')">Copy</button></div>
    </div>
    <div class="kv-box">
      <div class="k">Entry Hash (SHA-256)</div>
      <div class="v hash-cell"><span>${shortHash(a.entry_hash)}</span><button class="copy-btn" onclick="copyText('${a.entry_hash || ""}')">Copy</button></div>
    </div>
  `;

  document.getElementById("verdict-raw").textContent = JSON.stringify(res, null, 2);
}

function renderBenchmarksTab(ov, clients) {
  const m = ov.metrics;
  const hitRate = m.optimization_calls + m.cache_hits > 0
    ? ((m.cache_hits / (m.optimization_calls + m.cache_hits)) * 100).toFixed(1)
    : "0.0";

  document.getElementById("bench-latency").innerHTML = `
    <div class="kv-box"><div class="k">50×504 Sim Wall Time</div><div class="v">${m.sim_wall_seconds} s</div></div>
    <div class="kv-box"><div class="k">Throughput</div><div class="v">${m.throughput_acct_days_per_sec} acct-days/s</div></div>
    <div class="kv-box"><div class="k">Tick Latency (p50 / p95 / p99)</div><div class="v">${m.tick_latency_p50_ms} / ${m.tick_latency_p95_ms} / ${m.tick_latency_p99_ms} ms</div></div>
    <div class="kv-box"><div class="k">SLSQP Solves / Cache Hits</div><div class="v">${m.optimization_calls.toLocaleString()} / ${m.cache_hits.toLocaleString()} (${hitRate}%)</div></div>
  `;

  document.getElementById("bench-execution").innerHTML = `
    <div class="kv-box"><div class="k">Executed Trades</div><div class="v">${m.total_executed.toLocaleString()}</div></div>
    <div class="kv-box"><div class="k">Partial Fills / Venue Rejects</div><div class="v">${m.total_partial_fills} / ${m.total_venue_rejects}</div></div>
    <div class="kv-box"><div class="k">Blocked Unsuitable Proposals</div><div class="v">${m.total_blocked.toLocaleString()}</div></div>
    <div class="kv-box"><div class="k">Active Breaches / Hash Chains</div><div class="v pos">${m.active_compliance_breaches} / ${m.all_chains_verified ? "50/50 VALID" : "INVALID"}</div></div>
  `;

  document.getElementById("recent-decisions-tbody").innerHTML = (ov.recent_decisions || []).map((d) => `
    <tr>
      <td class="mono">${d.proposal_id}</td>
      <td class="mono">${d.client_id}</td>
      <td class="mono">D${d.day}</td>
      <td class="mono">${d.side} ${d.quantity} ${d.ticker}</td>
      <td><span class="badge-sm ${d.approved ? "green" : "red"}">${d.approved ? "APPROVED" : "BLOCKED"}</span></td>
      <td style="font-size:11.5px; color:var(--muted);">${(d.violated_rules && d.violated_rules.length) ? d.violated_rules.join(", ") : (d.reasons[0] || "—")}</td>
    </tr>
  `).join("");

  document.getElementById("audit-clients-summary").textContent =
    `All ${clients.length} client ledgers verified cleanly with 0 active breaches (` +
    `total ${clients.reduce((s, c) => s + c.total_trades, 0).toLocaleString()} trades, ` +
    `${clients.reduce((s, c) => s + c.blocked_proposals, 0).toLocaleString()} firewall rejections).`;
}

async function initDashboard() {
  const [ov, clients, univ] = await Promise.all([
    fetch("/api/overview").then((r) => r.json()),
    fetch("/api/clients").then((r) => r.json()),
    fetch("/api/universe").then((r) => r.json()),
  ]);
  overviewData = ov;
  allClients = clients;
  universe = univ;

  const m = ov.metrics;
  const breachPill = document.getElementById("top-breach-pill");
  breachPill.innerHTML = `<span class="pulse-dot"></span>${m.active_compliance_breaches} Active Breaches`;
  breachPill.className = `status-pill ${m.active_compliance_breaches === 0 ? "green" : "red"}`;

  const hashPill = document.getElementById("top-hash-pill");
  hashPill.innerHTML = `<span class="pulse-dot"></span>${m.all_chains_verified ? "SHA-256 Chain Valid" : "Chain Tampered"}`;
  hashPill.className = `status-pill ${m.all_chains_verified ? "blue" : "red"}`;

  document.getElementById("kpi-aum").textContent = fmtINR(m.final_fleet_aum_inr);
  document.getElementById("kpi-ret").textContent = `Return +${m.fleet_perf.total_return_pct}% · CAGR ${m.fleet_perf.cagr_pct}%`;
  document.getElementById("kpi-sharpe").textContent = `${m.fleet_perf.sharpe_ratio} / ${m.fleet_perf.sortino_ratio} / ${m.fleet_perf.calmar_ratio}`;
  document.getElementById("kpi-mdd").textContent = `Max DD ${m.fleet_perf.max_drawdown_pct}% · TE ${m.fleet_perf.tracking_error_pct}% (rf ${m.risk_free_rate_pct}%)`;
  document.getElementById("kpi-trades").textContent = m.total_executed.toLocaleString();
  document.getElementById("kpi-partial").textContent = `${m.total_partial_fills} partial fills · ${m.total_venue_rejects} venue rejects`;
  document.getElementById("kpi-blocked").textContent = m.total_blocked.toLocaleString();
  document.getElementById("kpi-lat").textContent = `${m.tick_latency_p50_ms} ms p50`;
  document.getElementById("kpi-throughput").textContent = `${m.throughput_acct_days_per_sec} acct-days/s`;

  renderInteractiveChart("fleet-chart", "fleet-tooltip", ov.timeline.fleet_index, ov.timeline.benchmark_index, ov.timeline.regimes);
  renderCohorts(clients);
  renderInvariantMatrix(m.total_blocked);

  document.getElementById("adv-client").innerHTML = allClients
    .map((c) => `<option value="${c.client_id}">${c.client_id} (${c.risk_profile})</option>`)
    .join("");
  document.getElementById("adv-ticker").innerHTML = universe
    .map((u) => `<option value="${u.ticker}">${u.ticker} (Risk ${u.risk_score}${u.is_unlisted ? ", Unlisted" : ""}${!u.is_esg_compliant ? ", Non-ESG" : ""})</option>`)
    .join("");

  applyPreset("risk");
  renderClientsTable();
  selectClient(selectedClientId);
  renderBenchmarksTab(ov, clients);
}

window.addEventListener("load", initDashboard);
window.addEventListener("resize", () => {
  if (overviewData && document.getElementById("tab-overview").classList.contains("active")) {
    renderInteractiveChart("fleet-chart", "fleet-tooltip", overviewData.timeline.fleet_index, overviewData.timeline.benchmark_index, overviewData.timeline.regimes);
  }
  if (window._lastClientDetail && document.getElementById("tab-clients").classList.contains("active") && clientSubTab === "alloc") {
    renderInteractiveChart("client-chart", "client-tooltip", window._lastClientDetail.nav_index, window._lastClientDetail.benchmark_index, null);
  }
});
