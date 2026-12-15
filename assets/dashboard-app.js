/**
 * Global Market Valuation Dashboard Controller
 * Implements Theme Toggle, ERP Benchmark Switch, Sortable Table (row identity preserved),
 * Mobile Cards, Interactive SVG Scatter/ERP/10Y-History Charts, and Scenario Calculator Modal.
 */
(function () {
  const Engine = window.GlobalValuationEngine;
  if (!Engine) return;

  const ui = {
    region: "ALL",
    regime: "ALL",
    search: "",
    erpMode: "LOCAL", // LOCAL | US10Y
    sortKey: "order",
    sortDir: "ascending", // ascending | descending
    activeDialogId: null,
    scenarioPe: 15,
    scenarioEpsAdjPct: 0,
  };

  const dom = {
    metaColorScheme: document.querySelector('meta[name="color-scheme"]'),
    themeBtns: [...document.querySelectorAll(".theme-btn")],
    erpBtns: [...document.querySelectorAll(".erp-btn")],
    regionTabs: [...document.querySelectorAll("#region-tabs .tab-btn")],
    regimePills: [...document.querySelectorAll("#regime-pills .pill-btn")],
    searchInput: document.getElementById("index-search"),
    chkAuto: document.getElementById("chk-auto"),
    btnRefresh: document.getElementById("btn-refresh"),
    btnExportCsv: document.getElementById("btn-export-csv"),
    statusDot: document.getElementById("status-dot"),
    statusText: document.getElementById("status-text"),
    bondStrip: document.getElementById("bond-strip"),
    kpiGrid: document.getElementById("kpi-grid"),
    thermoGrid: document.getElementById("thermometer-grid"),
    table: document.getElementById("valuation-table"),
    tbody: document.getElementById("valuation-tbody"),
    sortStatus: document.getElementById("sort-status"),
    thBondLabel: document.getElementById("th-bond-label"),
    thErpLabel: document.getElementById("th-erp-label"),
    mobileCards: document.getElementById("mobile-cards"),
    scatterWrap: document.getElementById("scatter-chart-wrap"),
    erpWrap: document.getElementById("erp-chart-wrap"),
    erpChartTitle: document.getElementById("erp-chart-title"),
    erpChartSub: document.getElementById("erp-chart-sub"),
    tooltip: document.getElementById("chart-tooltip"),
    dialog: document.getElementById("index-dialog"),
    dialogCloseBtn: document.getElementById("dialog-close-btn"),
    dialogTitle: document.getElementById("dialog-title"),
    dialogSubtitle: document.getElementById("dialog-subtitle"),
    dialogKpis: document.getElementById("dialog-kpis"),
    dialogHistoryChart: document.getElementById("dialog-history-chart"),
    dialogReversionTable: document.getElementById("dialog-reversion-table"),
    scenarioPresets: document.getElementById("scenario-presets"),
    sliderPe: document.getElementById("slider-pe"),
    sliderEps: document.getElementById("slider-eps"),
    valSliderPe: document.getElementById("val-slider-pe"),
    valSliderEps: document.getElementById("val-slider-eps"),
    scenarioResult: document.getElementById("scenario-result"),
    btnResetScenario: document.getElementById("btn-reset-scenario"),
    dialogAttribution: document.getElementById("dialog-attribution"),
  };

  const rowMap = new Map(); // id -> <tr>
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

  // ---------------------------------------------------------------------------
  // Formatting helpers
  // ---------------------------------------------------------------------------
  function fmtPrice(val) {
    if (!Number.isFinite(val)) return "—";
    if (val >= 1000) return val.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return val.toFixed(2);
  }

  function fmtNum(val, dec = 2, suffix = "") {
    if (!Number.isFinite(val)) return "—";
    return `${val.toFixed(dec)}${suffix}`;
  }

  function fmtSigned(val, dec = 2, suffix = "") {
    if (!Number.isFinite(val)) return "—";
    const sign = val > 0 ? "+" : "";
    return `${sign}${val.toFixed(dec)}${suffix}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // ---------------------------------------------------------------------------
  // Theme Switcher (Modern Web Guidance: meta color-scheme + localStorage + sync)
  // ---------------------------------------------------------------------------
  function getStoredScheme() {
    try {
      const s = localStorage.getItem("color-scheme");
      return s === "light" || s === "dark" ? s : "system";
    } catch (_) {
      return "system";
    }
  }

  function applyTheme(mode) {
    const content = mode === "light" || mode === "dark" ? mode : "light dark";
    if (dom.metaColorScheme) dom.metaColorScheme.content = content;
    try {
      if (mode === "light" || mode === "dark") {
        localStorage.setItem("color-scheme", mode);
      } else {
        localStorage.removeItem("color-scheme");
      }
    } catch (_) {}
    for (const btn of dom.themeBtns) {
      btn.setAttribute("aria-pressed", btn.dataset.theme === mode ? "true" : "false");
    }
  }

  // ---------------------------------------------------------------------------
  // Tooltip Helpers
  // ---------------------------------------------------------------------------
  function showTooltip(html, clientX, clientY) {
    dom.tooltip.innerHTML = html;
    dom.tooltip.style.display = "block";
    const pad = 14;
    const rect = dom.tooltip.getBoundingClientRect();
    const left = Math.min(window.innerWidth - rect.width - 10, clientX + pad);
    const top = Math.max(10, Math.min(window.innerHeight - rect.height - 10, clientY - rect.height / 2));
    dom.tooltip.style.left = `${Math.max(8, left)}px`;
    dom.tooltip.style.top = `${top}px`;
  }

  function hideTooltip() {
    dom.tooltip.style.display = "none";
  }

  // ---------------------------------------------------------------------------
  // Status & Bond Strip & KPI Cards
  // ---------------------------------------------------------------------------
  function renderStatusAndBonds(engState) {
    dom.statusDot.className = "dot";
    if (engState.liveStatus === "live") {
      dom.statusDot.classList.add("live");
      dom.statusText.textContent = `即時報價連線正常（CNBC + 騰訊財經 CORS 直連重算）｜最後更新：${engState.updatedAtHkt || "剛剛"}`;
    } else if (engState.liveStatus === "snapshot_only") {
      dom.statusText.textContent = `已載入最新校準快照（${engState.updatedAtHkt || "—"}），正在等待／更新即時報價…`;
    } else if (engState.liveStatus === "error") {
      dom.statusDot.classList.add("err");
      dom.statusText.textContent = `數據載入失敗：${engState.lastError || "請按刷新重試"}`;
    }

    const b = engState.bonds || {};
    const bondItems = [
      { name: "美國 10Y", val: b["US10Y"]?.yieldPct ?? engState.us10YYieldPct, tag: b["US10Y"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "中國 10Y", val: b["CN10Y-CN"]?.yieldPct ?? 1.504, tag: b["CN10Y-CN"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "香港 10Y", val: b["HK10Y-HK"]?.yieldPct ?? 3.829, tag: b["HK10Y-HK"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "日本 10Y", val: b["JP10Y-JP"]?.yieldPct ?? 2.562, tag: b["JP10Y-JP"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "德國 10Y", val: b["DE10Y-DE"]?.yieldPct ?? 3.107, tag: b["DE10Y-DE"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "英國 10Y", val: b["GB10Y-GB"]?.yieldPct ?? 4.975, tag: b["GB10Y-GB"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "韓國 10Y", val: b["KR10Y-KR"]?.yieldPct ?? 3.588, tag: b["KR10Y-KR"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "台灣 10Y", val: 1.850, tag: "核實基準" },
      { name: "新加坡 10Y", val: 2.155, tag: "核實基準" },
      { name: "印度 10Y", val: b["IN10Y-IN"]?.yieldPct ?? 7.193, tag: b["IN10Y-IN"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "澳洲 10Y", val: b["AU10Y-AU"]?.yieldPct ?? 4.671, tag: b["AU10Y-AU"]?.source === "cnbc_live" ? "Live" : "基準" },
      { name: "巴西 10Y", val: b["BR10Y-BR"]?.yieldPct ?? 14.375, tag: b["BR10Y-BR"]?.source === "cnbc_live" ? "Live" : "基準" },
    ];
    dom.bondStrip.innerHTML = bondItems
      .map(
        (x) =>
          `<div class="bond-chip"><span class="b-name">${escapeHtml(x.name)}</span><span class="b-val">${Number(x.val).toFixed(2)}%</span><span class="b-tag">${escapeHtml(x.tag)}</span></div>`
      )
      .join("");
  }

  function renderKpis(allItems) {
    if (!allItems.length) return;
    const byId = Object.fromEntries(allItems.map((x) => [x.record.id, x]));
    const acwi = byId["ACWI"];
    const spx = byId["SPX"];
    const spxew = byId["SPXEW"];
    const em = byId["EM"];

    const cheapest = [...allItems].sort((a, b) => a.metrics.percentile10Y - b.metrics.percentile10Y).slice(0, 3);
    const highestErp = [...allItems].sort((a, b) => b.metrics.erpPct - a.metrics.erpPct).slice(0, 3);

    const spxVsEwSpread = spx && spxew ? spx.metrics.forwardPe - spxew.metrics.forwardPe : 0;
    const spxVsEmSpread = spx && em ? spx.metrics.forwardPe - em.metrics.forwardPe : 0;

    dom.kpiGrid.innerHTML = `
      <div class="kpi-card">
        <div class="kpi-title"><span>全球與美股核心基準</span><span>即時 Forward P/E</span></div>
        <div class="kpi-main">${acwi ? fmtNum(acwi.metrics.forwardPe, 2, "x") : "—"} <span style="font-size:13px;font-weight:600;color:var(--text-muted);">ACWI (${acwi ? fmtNum(acwi.metrics.percentile10Y, 0, "%") : "—"} 分位)</span></div>
        <div class="kpi-list">
          <div class="kpi-row"><button type="button" class="link-btn" data-open-id="SPX">🇺🇸 標普 500</button><span><strong>${spx ? fmtNum(spx.metrics.forwardPe, 2, "x") : "—"}</strong> · ${spx ? fmtNum(spx.metrics.percentile10Y, 1, "%") : ""}</span></div>
          <div class="kpi-row"><button type="button" class="link-btn" data-open-id="WORLD">🌐 MSCI World</button><span><strong>${byId["WORLD"] ? fmtNum(byId["WORLD"].metrics.forwardPe, 2, "x") : "—"}</strong> · ${byId["WORLD"] ? fmtNum(byId["WORLD"].metrics.percentile10Y, 1, "%") : ""}</span></div>
        </div>
      </div>

      <div class="kpi-card">
        <div class="kpi-title"><span>全球 10Y 分位最便宜 Top 3</span><span>按歷史百分位</span></div>
        <div class="kpi-list">
          ${cheapest
            .map(
              (x) =>
                `<div class="kpi-row"><button type="button" class="link-btn" data-open-id="${escapeHtml(x.record.id)}">${escapeHtml(x.record.flag)} ${escapeHtml(x.record.nameZh)}</button><span class="val-up">${fmtNum(x.metrics.forwardPe, 2, "x")} (${fmtNum(x.metrics.percentile10Y, 1, "%")})</span></div>`
            )
            .join("")}
        </div>
      </div>

      <div class="kpi-card">
        <div class="kpi-title"><span>股債性價比最高 Top 3</span><span>${ui.erpMode === "US10Y" ? "美債 10Y ERP" : "當地 10Y ERP"}</span></div>
        <div class="kpi-list">
          ${highestErp
            .map(
              (x) =>
                `<div class="kpi-row"><button type="button" class="link-btn" data-open-id="${escapeHtml(x.record.id)}">${escapeHtml(x.record.flag)} ${escapeHtml(x.record.nameZh)}</button><span class="val-up">${fmtSigned(x.metrics.erpPct, 2, "%")}</span></div>`
            )
            .join("")}
        </div>
      </div>

      <div class="kpi-card">
        <div class="kpi-title"><span>美股集中度與跨市場價差</span><span>倍數溢價拆解</span></div>
        <div class="kpi-main">${fmtSigned(spxVsEwSpread, 2, "x")} <span style="font-size:13px;font-weight:600;color:var(--text-muted);">SPX vs 等權重</span></div>
        <div class="kpi-list">
          <div class="kpi-row"><button type="button" class="link-btn" data-open-id="SPXEW">🇺🇸 標普 500 等權重</button><span>${spxew ? fmtNum(spxew.metrics.forwardPe, 2, "x") : "—"}</span></div>
          <div class="kpi-row"><button type="button" class="link-btn" data-open-id="EM">🌏 SPX vs MSCI EM 溢價</button><span><strong>${fmtSigned(spxVsEmSpread, 2, "x")}</strong></span></div>
        </div>
      </div>
    `;
  }

  // ---------------------------------------------------------------------------
  // Filter & Sort Helpers
  // ---------------------------------------------------------------------------
  function getFilteredItems(allItems) {
    const q = ui.search.trim().toLowerCase();
    return allItems.filter(({ record, metrics }) => {
      if (ui.region !== "ALL" && record.region !== ui.region) return false;
      if (ui.regime !== "ALL" && metrics.regime.code !== ui.regime) return false;
      if (q) {
        const hay = `${record.id} ${record.nameZh} ${record.nameEn} ${record.regionLabel}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function getSortValue(item, key) {
    const { record, metrics } = item;
    if (key === "order") return Number(record.order || 999);
    if (key === "meanForwardPe") return Number(record.history10Y?.meanForwardPe || 0);
    if (key === "ntmEpsGrowthPct") return Number(record.calibration?.ntmEpsGrowthPct || 0);
    if (key === "forwardPeg") return metrics.forwardPeg === null ? 9999 : metrics.forwardPeg;
    return Number(metrics[key] ?? 0);
  }

  function sortItems(items) {
    const factor = ui.sortDir === "ascending" ? 1 : -1;
    return [...items].sort((a, b) => {
      const va = getSortValue(a, ui.sortKey);
      const vb = getSortValue(b, ui.sortKey);
      if (Number.isFinite(va) && Number.isFinite(vb)) {
        return factor * (va - vb);
      }
      return factor * collator.compare(String(va), String(vb));
    });
  }

  // ---------------------------------------------------------------------------
  // Module 1: 10Y Channel Thermometer Overview
  // ---------------------------------------------------------------------------
  function renderThermometers(filteredItems) {
    if (!filteredItems.length) {
      dom.thermoGrid.innerHTML = `<div style="color:var(--text-muted);font-size:13px;">沒有符合目前篩選條件的指數。</div>`;
      return;
    }
    dom.thermoGrid.innerHTML = filteredItems
      .map(({ record, metrics }) => {
        // Map zScore [-2.2, +2.2] to [4%, 96%]
        const clampedZ = Math.max(-2.2, Math.min(2.2, metrics.zScore));
        const posPct = ((clampedZ + 2.2) / 4.4) * 92 + 4;
        const meanPe = Number(record.history10Y?.meanForwardPe || metrics.forwardPe);
        const sdPe = Number(record.history10Y?.sdForwardPe || 1);
        const m2 = Math.max(1, meanPe - 2 * sdPe);
        const p2 = meanPe + 2 * sdPe;
        return `
          <button type="button" class="thermo-card" data-open-id="${escapeHtml(record.id)}">
            <div class="thermo-top">
              <span class="thermo-title">${escapeHtml(record.flag)} ${escapeHtml(record.nameZh)} <span class="idx-sub">${escapeHtml(record.id)}</span></span>
              <span class="thermo-pe">${fmtNum(metrics.forwardPe, 2, "x")}</span>
            </div>
            <div class="thermo-track" aria-hidden="true">
              <div class="thermo-mean-tick" title="10Y 均值 ${meanPe.toFixed(2)}x"></div>
              <div class="thermo-dot" style="left:${posPct.toFixed(1)}%;border-color:${
                metrics.zScore <= -0.35
                  ? "var(--up)"
                  : metrics.zScore >= 1.0
                    ? "var(--down)"
                    : metrics.zScore >= 0.35
                      ? "var(--amber)"
                      : "var(--primary)"
              };"></div>
            </div>
            <div class="thermo-labels">
              <span>-2SD ${m2.toFixed(1)}x</span>
              <span class="badge ${metrics.regime.cls}">${fmtNum(metrics.percentile10Y, 1, "%")} (${fmtSigned(metrics.zScore, 2)}σ)</span>
              <span>+2SD ${p2.toFixed(1)}x</span>
            </div>
          </button>
        `;
      })
      .join("");
  }

  // ---------------------------------------------------------------------------
  // Module 2: Sortable Table (preserving <tr> element identity) + Mobile Cards
  // ---------------------------------------------------------------------------
  function buildOrUpdateRow(item) {
    const { record, metrics } = item;
    const cal = record.calibration || {};
    const hist = record.history10Y || {};
    let tr = rowMap.get(record.id);
    if (!tr) {
      tr = document.createElement("tr");
      tr.dataset.id = record.id;
      tr.innerHTML = `
        <th scope="row">
          <div class="idx-cell-main">
            <span>${escapeHtml(record.flag)}</span>
            <div>
              <button type="button" class="idx-name-btn" data-open-id="${escapeHtml(record.id)}">${escapeHtml(record.nameZh)}</button>
              <div class="idx-sub">${escapeHtml(record.id)} · ${escapeHtml(record.currency)}${record.quoteSpec?.isEtfQuoted ? ` (ETF ${escapeHtml(record.quoteSpec.etfProxy)})` : ""}</div>
            </div>
          </div>
        </th>
        <td data-col="price"></td>
        <td data-col="changePct"></td>
        <td data-col="forwardPe"></td>
        <td data-col="meanForwardPe"></td>
        <td data-col="percentile10Y"></td>
        <td data-col="zScore"></td>
        <td data-col="trailingPe"></td>
        <td data-col="pb"></td>
        <td data-col="dividendYieldPct"></td>
        <td data-col="ntmEpsGrowthPct"></td>
        <td data-col="forwardPeg"></td>
        <td data-col="activeBondYieldPct"></td>
        <td data-col="erpPct"></td>
        <td data-col="meanReversionUpsidePct"></td>
      `;
      rowMap.set(record.id, tr);
    }

    const setCell = (col, rawVal, html, cls = "") => {
      const td = tr.querySelector(`td[data-col="${col}"]`);
      if (!td) return;
      td.dataset.value = String(rawVal);
      td.className = cls;
      td.innerHTML = html;
    };

    tr.querySelector("th").dataset.value = String(record.order);
    setCell("price", metrics.price, `<strong>${fmtPrice(metrics.price)}</strong>`);
    setCell(
      "changePct",
      metrics.changePct,
      fmtSigned(metrics.changePct, 2, "%"),
      metrics.changePct > 0 ? "val-up" : metrics.changePct < 0 ? "val-down" : "val-muted"
    );
    setCell("forwardPe", metrics.forwardPe, `<strong>${fmtNum(metrics.forwardPe, 2, "x")}</strong>`);
    setCell("meanForwardPe", hist.meanForwardPe || 0, fmtNum(Number(hist.meanForwardPe || 0), 2, "x"));

    const fillColor =
      metrics.percentile10Y <= 25
        ? "var(--up)"
        : metrics.percentile10Y >= 75
          ? "var(--down)"
          : "var(--primary)";
    setCell(
      "percentile10Y",
      metrics.percentile10Y,
      `<span class="mini-pct-bar"><span class="mini-bar-bg"><span class="mini-bar-fill" style="width:${Math.max(3, Math.min(100, metrics.percentile10Y)).toFixed(0)}%;background:${fillColor};display:block;"></span></span><span>${fmtNum(metrics.percentile10Y, 1, "%")}</span></span>`
    );

    setCell(
      "zScore",
      metrics.zScore,
      `<span class="badge ${metrics.regime.cls}">${fmtSigned(metrics.zScore, 2)}σ</span>`
    );
    setCell("trailingPe", metrics.trailingPe, fmtNum(metrics.trailingPe, 2, "x"));
    setCell("pb", metrics.pb, fmtNum(metrics.pb, 2, "x"));
    setCell("dividendYieldPct", metrics.dividendYieldPct, fmtNum(metrics.dividendYieldPct, 2, "%"));
    setCell(
      "ntmEpsGrowthPct",
      cal.ntmEpsGrowthPct || 0,
      fmtSigned(Number(cal.ntmEpsGrowthPct || 0), 1, "%"),
      Number(cal.ntmEpsGrowthPct) >= 0 ? "val-up" : "val-down"
    );
    setCell(
      "forwardPeg",
      metrics.forwardPeg === null ? 9999 : metrics.forwardPeg,
      metrics.forwardPeg !== null ? fmtNum(metrics.forwardPeg, 2, "x") : '<span class="val-muted">N/M</span>',
      metrics.forwardPeg !== null && metrics.forwardPeg <= 1.0 ? "val-up" : ""
    );
    setCell("activeBondYieldPct", metrics.activeBondYieldPct, fmtNum(metrics.activeBondYieldPct, 2, "%"));
    setCell(
      "erpPct",
      metrics.erpPct,
      fmtSigned(metrics.erpPct, 2, "%"),
      metrics.erpPct >= 2.0 ? "val-up" : metrics.erpPct < 0 ? "val-down" : ""
    );
    setCell(
      "meanReversionUpsidePct",
      metrics.meanReversionUpsidePct,
      fmtSigned(metrics.meanReversionUpsidePct, 1, "%"),
      metrics.meanReversionUpsidePct >= 0 ? "val-up" : "val-down"
    );

    return tr;
  }

  function renderTableAndCards(sortedItems) {
    dom.thBondLabel.textContent = ui.erpMode === "US10Y" ? "美債 10Y 息" : "當地 10Y 債息";
    dom.thErpLabel.textContent = ui.erpMode === "US10Y" ? "ERP (美債)" : "ERP (當地)";

    const visibleIds = new Set(sortedItems.map((x) => x.record.id));
    for (const [id, tr] of rowMap.entries()) {
      if (!visibleIds.has(id) && tr.parentNode === dom.tbody) {
        tr.remove();
      }
    }

    const orderedRows = sortedItems.map((item) => buildOrUpdateRow(item));
    const applyReorder = () => {
      for (const row of orderedRows) {
        if (row.parentNode === dom.tbody && typeof dom.tbody.moveBefore === "function") {
          dom.tbody.moveBefore(row, null);
        } else {
          dom.tbody.appendChild(row);
        }
      }
    };
    applyReorder();

    // Update header aria-sort attributes
    for (const th of dom.table.tHead.rows[0].cells) {
      if (th.dataset.key === ui.sortKey) {
        th.setAttribute("aria-sort", ui.sortDir);
      } else {
        th.removeAttribute("aria-sort");
      }
    }

    // Mobile zero-horizontal-scroll cards
    if (!sortedItems.length) {
      dom.mobileCards.innerHTML = `<div style="color:var(--text-muted);font-size:13px;">沒有符合篩選條件的指數。</div>`;
    } else {
      dom.mobileCards.innerHTML = sortedItems
        .map(({ record, metrics }) => {
          const cal = record.calibration || {};
          return `
            <button type="button" class="m-card" data-open-id="${escapeHtml(record.id)}" style="width:100%;text-align:left;font-family:inherit;">
              <div class="m-card-head">
                <div>
                  <strong>${escapeHtml(record.flag)} ${escapeHtml(record.nameZh)}</strong>
                  <div class="idx-sub">${escapeHtml(record.id)} · ${fmtPrice(metrics.price)} (<span class="${metrics.changePct >= 0 ? "val-up" : "val-down"}">${fmtSigned(metrics.changePct, 2, "%")}</span>)</div>
                </div>
                <span class="badge ${metrics.regime.cls}">${escapeHtml(metrics.regime.label)}</span>
              </div>
              <div class="m-card-grid">
                <div class="m-kv"><span class="m-k">Forward P/E</span><span class="m-v">${fmtNum(metrics.forwardPe, 2, "x")}</span></div>
                <div class="m-kv"><span class="m-k">10Y 分位 / 均值</span><span class="m-v">${fmtNum(metrics.percentile10Y, 1, "%")} (${fmtNum(Number(record.history10Y?.meanForwardPe || 0), 1, "x")})</span></div>
                <div class="m-kv"><span class="m-k">${ui.erpMode === "US10Y" ? "美債10Y ERP" : "當地10Y ERP"}</span><span class="m-v ${metrics.erpPct >= 0 ? "val-up" : "val-down"}">${fmtSigned(metrics.erpPct, 2, "%")}</span></div>
                <div class="m-kv"><span class="m-k">NTM 增長 / PEG</span><span class="m-v">${fmtSigned(Number(cal.ntmEpsGrowthPct || 0), 1, "%")} · ${metrics.forwardPeg !== null ? fmtNum(metrics.forwardPeg, 2, "x") : "N/M"}</span></div>
                <div class="m-kv"><span class="m-k">P/B · 股息率</span><span class="m-v">${fmtNum(metrics.pb, 2, "x")} · ${fmtNum(metrics.dividendYieldPct, 2, "%")}</span></div>
                <div class="m-kv"><span class="m-k">回歸均值空間</span><span class="m-v ${metrics.meanReversionUpsidePct >= 0 ? "val-up" : "val-down"}">${fmtSigned(metrics.meanReversionUpsidePct, 1, "%")}</span></div>
              </div>
            </button>
          `;
        })
        .join("");
    }
  }

  // ---------------------------------------------------------------------------
  // Module 3: Responsive SVG Scatter Quadrant & ERP Ranking Bar Chart
  // ---------------------------------------------------------------------------
  const REGION_COLOR = {
    GLOBAL: "#6366f1",
    US: "#0284c7",
    HK_CN: "#e11d48",
    APAC: "#0d9488",
    EU_LATAM: "#d97706",
  };

  function renderScatterChart(items) {
    if (!items.length) {
      dom.scatterWrap.innerHTML = `<div style="color:var(--text-muted);font-size:13px;">無資料</div>`;
      return;
    }
    const W = 620, H = 400;
    const pad = { l: 48, r: 24, t: 22, b: 44 };
    const iw = W - pad.l - pad.r;
    const ih = H - pad.t - pad.b;

    const maxG = Math.max(45, ...items.map((x) => Math.min(75, Number(x.record.calibration?.ntmEpsGrowthPct || 0)) + 5));
    const minG = Math.min(0, ...items.map((x) => Number(x.record.calibration?.ntmEpsGrowthPct || 0) - 2));
    const maxPe = Math.max(28, ...items.map((x) => x.metrics.forwardPe + 2));
    const minPe = 3;

    const sx = (g) => pad.l + ((g - minG) / (maxG - minG)) * iw;
    const sy = (pe) => pad.t + (1 - (pe - minPe) / (maxPe - minPe)) * ih;

    // PEG = 1.0x and PEG = 1.5x rays (PE = PEG * g)
    const ray = (peg) => {
      const gStart = Math.max(minG, minPe / peg);
      const gEnd = Math.min(maxG, maxPe / peg);
      if (gEnd <= gStart) return "";
      return `<line x1="${sx(gStart).toFixed(1)}" y1="${sy(gStart * peg).toFixed(1)}" x2="${sx(gEnd).toFixed(1)}" y2="${sy(gEnd * peg).toFixed(1)}" stroke="${peg === 1 ? "var(--teal)" : "var(--amber)"}" stroke-width="1.3" stroke-dasharray="5 4" opacity="0.7" />`;
    };

    const yTicks = [5, 10, 15, 20, 25, 30].filter((v) => v >= minPe && v <= maxPe);
    const xTicks = [0, 10, 20, 30, 40, 50, 60, 70].filter((v) => v >= minG && v <= maxG);

    const gridSvg =
      yTicks
        .map(
          (v) =>
            `<line x1="${pad.l}" y1="${sy(v).toFixed(1)}" x2="${W - pad.r}" y2="${sy(v).toFixed(1)}" stroke="var(--chart-grid)" stroke-width="1" />` +
            `<text x="${pad.l - 6}" y="${(sy(v) + 4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${v}x</text>`
        )
        .join("") +
      xTicks
        .map(
          (v) =>
            `<line x1="${sx(v).toFixed(1)}" y1="${pad.t}" x2="${sx(v).toFixed(1)}" y2="${H - pad.b}" stroke="var(--chart-grid)" stroke-width="1" />` +
            `<text x="${sx(v).toFixed(1)}" y="${H - pad.b + 16}" text-anchor="middle" font-size="10.5" fill="var(--text-muted)">${v}%</text>`
        )
        .join("");

    const dotsSvg = items
      .map(({ record, metrics }) => {
        const g = Math.min(74, Number(record.calibration?.ntmEpsGrowthPct || 0));
        const cx = sx(g);
        const cy = sy(metrics.forwardPe);
        const color = REGION_COLOR[record.region] || "var(--primary)";
        return `
          <g class="scatter-pt" data-open-id="${escapeHtml(record.id)}" style="cursor:pointer;">
            <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="7" fill="${color}" fill-opacity="0.84" stroke="var(--surface)" stroke-width="1.8" />
            <text x="${(cx + 8).toFixed(1)}" y="${(cy + 3.5).toFixed(1)}" font-size="10" font-weight="600" fill="var(--text-sec)">${escapeHtml(record.id)}</text>
          </g>
        `;
      })
      .join("");

    dom.scatterWrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Forward P/E 與 NTM EPS 增長率散點象限圖">
        ${gridSvg}
        ${ray(1.0)}
        ${ray(1.5)}
        <text x="${W - pad.r - 4}" y="${pad.t + 14}" text-anchor="end" font-size="10.5" fill="var(--teal)">虛線：PEG = 1.0x / 1.5x</text>
        <text x="${W / 2}" y="${H - 8}" text-anchor="middle" font-size="11.5" font-weight="600" fill="var(--text-sec)">共識 NTM EPS 預期增長率 (%)</text>
        <text x="14" y="${H / 2}" text-anchor="middle" font-size="11.5" font-weight="600" fill="var(--text-sec)" transform="rotate(-90 14 ${H / 2})">即時 Forward P/E (x)</text>
        ${dotsSvg}
      </svg>
    `;

    for (const pt of dom.scatterWrap.querySelectorAll(".scatter-pt")) {
      const id = pt.dataset.openId;
      const found = items.find((x) => x.record.id === id);
      if (!found) continue;
      pt.addEventListener("mouseenter", (e) => {
        const { record, metrics } = found;
        showTooltip(
          `<strong>${escapeHtml(record.flag)} ${escapeHtml(record.nameZh)} (${escapeHtml(record.id)})</strong><br/>` +
            `Forward P/E: <b>${fmtNum(metrics.forwardPe, 2, "x")}</b> · NTM EPS: <b>${fmtSigned(Number(record.calibration?.ntmEpsGrowthPct || 0), 1, "%")}</b><br/>` +
            `PEG: <b>${metrics.forwardPeg !== null ? fmtNum(metrics.forwardPeg, 2, "x") : "N/M"}</b> · 10Y 分位: <b>${fmtNum(metrics.percentile10Y, 1, "%")}</b>`,
          e.clientX,
          e.clientY
        );
      });
      pt.addEventListener("mousemove", (e) => {
        showTooltip(dom.tooltip.innerHTML, e.clientX, e.clientY);
      });
      pt.addEventListener("mouseleave", hideTooltip);
    }
  }

  function renderErpChart(items) {
    dom.erpChartTitle.textContent =
      ui.erpMode === "US10Y"
        ? "③-B 全球股市 ERP 排行（美債 10Y 統一基準）"
        : "③-B 全球股市 ERP 排行（當地 10Y 國債基準）";
    dom.erpChartSub.textContent =
      ui.erpMode === "US10Y"
        ? `以美國 10Y 國債 (${fmtNum(Engine.getState().us10YYieldPct, 2, "%")}) 為統一無風險門檻衡量全球股債溢價。`
        : "以各國當地 10 年期公債殖利率衡量本土股債相對性價比（越高代表股票相對債券越便宜）。";

    if (!items.length) {
      dom.erpWrap.innerHTML = `<div style="color:var(--text-muted);font-size:13px;">無資料</div>`;
      return;
    }

    const sorted = [...items].sort((a, b) => b.metrics.erpPct - a.metrics.erpPct);
    const W = 620;
    const rowH = 19;
    const pad = { l: 138, r: 54, t: 18, b: 28 };
    const H = Math.max(300, pad.t + pad.b + sorted.length * rowH);
    const iw = W - pad.l - pad.r;

    const vals = sorted.map((x) => x.metrics.erpPct);
    const minV = Math.min(-3, ...vals) - 0.5;
    const maxV = Math.max(8, ...vals) + 1.0;
    const sx = (v) => pad.l + ((v - minV) / (maxV - minV)) * iw;
    const zeroX = sx(0);

    const barsSvg = sorted
      .map((item, idx) => {
        const { record, metrics } = item;
        const y = pad.t + idx * rowH;
        const val = metrics.erpPct;
        const x1 = Math.min(zeroX, sx(val));
        const bw = Math.max(2, Math.abs(sx(val) - zeroX));
        const fill = val >= 3 ? "var(--up)" : val >= 0 ? "var(--primary)" : "var(--down)";
        const labelX = val >= 0 ? x1 + bw + 5 : x1 - 5;
        const anchor = val >= 0 ? "start" : "end";
        return `
          <g class="erp-bar-row" data-open-id="${escapeHtml(record.id)}" style="cursor:pointer;">
            <text x="${pad.l - 6}" y="${y + 12}" text-anchor="end" font-size="10.5" font-weight="600" fill="var(--text-sec)">${escapeHtml(record.flag)} ${escapeHtml(record.nameZh.replace("指數", ""))}</text>
            <rect x="${x1.toFixed(1)}" y="${y + 2}" width="${bw.toFixed(1)}" height="12" rx="3" fill="${fill}" fill-opacity="0.86" />
            <text x="${labelX.toFixed(1)}" y="${y + 11.5}" text-anchor="${anchor}" font-size="10.5" font-weight="700" fill="var(--text)">${fmtSigned(val, 2, "%")}</text>
          </g>
        `;
      })
      .join("");

    dom.erpWrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="全球股市股權風險溢價 ERP 排行圖">
        <line x1="${zeroX.toFixed(1)}" y1="${pad.t - 4}" x2="${zeroX.toFixed(1)}" y2="${H - pad.b + 4}" stroke="var(--text-muted)" stroke-width="1.2" stroke-dasharray="3 3" />
        <text x="${zeroX.toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10.5" fill="var(--text-muted)">0.0% 股債平價線</text>
        ${barsSvg}
      </svg>
    `;

    for (const row of dom.erpWrap.querySelectorAll(".erp-bar-row")) {
      const id = row.dataset.openId;
      const found = sorted.find((x) => x.record.id === id);
      if (!found) continue;
      row.addEventListener("mouseenter", (e) => {
        const { record, metrics } = found;
        showTooltip(
          `<strong>${escapeHtml(record.flag)} ${escapeHtml(record.nameZh)}</strong><br/>` +
            `Forward 盈利率 (1/PE): <b>${fmtNum(metrics.forwardEarningsYieldPct, 2, "%")}</b><br/>` +
            `減 10Y 債息 (${fmtNum(metrics.activeBondYieldPct, 2, "%")}): <b>${fmtSigned(metrics.erpPct, 2, "%")}</b>`,
          e.clientX,
          e.clientY
        );
      });
      row.addEventListener("mousemove", (e) => {
        showTooltip(dom.tooltip.innerHTML, e.clientX, e.clientY);
      });
      row.addEventListener("mouseleave", hideTooltip);
    }
  }

  // ---------------------------------------------------------------------------
  // Module 4: Single-Index Deep-Dive Modal (<dialog closedby="any">)
  // ---------------------------------------------------------------------------
  function renderDialogHistoryChart(record, metrics) {
    const hist = record.history10Y || {};
    const series = hist.series || [];
    if (!series.length) {
      dom.dialogHistoryChart.innerHTML = "";
      return;
    }

    const W = 820, H = 260;
    const pad = { l: 48, r: 22, t: 18, b: 36 };
    const iw = W - pad.l - pad.r;
    const ih = H - pad.t - pad.b;

    const mean = Number(hist.meanForwardPe || metrics.forwardPe);
    const sd = Number(hist.sdForwardPe || 1);
    const m2 = Math.max(1, mean - 2 * sd);
    const m1 = Math.max(1, mean - sd);
    const p1 = mean + sd;
    const p2 = mean + 2 * sd;

    const allVals = [...series.map((p) => Number(p.fwdPe)), m2, p2, metrics.forwardPe];
    const minY = Math.max(0, Math.floor(Math.min(...allVals) - 1));
    const maxY = Math.ceil(Math.max(...allVals) + 1);

    const sx = (idx) => pad.l + (idx / Math.max(1, series.length - 1)) * iw;
    const sy = (val) => pad.t + (1 - (val - minY) / Math.max(0.1, maxY - minY)) * ih;

    const pts = series.map((p, i) => `${sx(i).toFixed(1)},${sy(Number(p.fwdPe)).toFixed(1)}`).join(" ");
    const liveX = sx(series.length - 1);
    const liveY = sy(metrics.forwardPe);

    const stepX = Math.max(1, Math.floor(series.length / 6));
    const xLabels = series
      .map((p, i) =>
        i % stepX === 0 || i === series.length - 1
          ? `<text x="${sx(i).toFixed(1)}" y="${H - 12}" text-anchor="middle" font-size="10.5" fill="var(--text-muted)">${escapeHtml(p.date)}</text>`
          : ""
      )
      .join("");

    const yGrid = [m2, m1, mean, p1, p2]
      .map(
        (v, idx) =>
          `<line x1="${pad.l}" y1="${sy(v).toFixed(1)}" x2="${W - pad.r}" y2="${sy(v).toFixed(1)}" stroke="${
            idx === 2 ? "var(--chart-mean)" : "var(--chart-grid)"
          }" stroke-width="${idx === 2 ? "1.6" : "1"}" stroke-dasharray="${idx === 2 ? "6 4" : "3 3"}" />` +
          `<text x="${pad.l - 6}" y="${(sy(v) + 3.5).toFixed(1)}" text-anchor="end" font-size="10" fill="var(--text-muted)">${v.toFixed(1)}x</text>`
      )
      .join("");

    dom.dialogHistoryChart.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${escapeHtml(record.nameZh)} 10年歷史 Forward P/E 走勢與通道">
        <rect x="${pad.l}" y="${sy(p2).toFixed(1)}" width="${iw}" height="${Math.max(0, sy(m2) - sy(p2)).toFixed(1)}" fill="var(--chart-band-2sd)" />
        <rect x="${pad.l}" y="${sy(p1).toFixed(1)}" width="${iw}" height="${Math.max(0, sy(m1) - sy(p1)).toFixed(1)}" fill="var(--chart-band-1sd)" />
        ${yGrid}
        ${xLabels}
        <polyline fill="none" stroke="var(--chart-line)" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" points="${pts}" />
        <circle cx="${liveX.toFixed(1)}" cy="${liveY.toFixed(1)}" r="6" fill="var(--accent)" stroke="var(--surface)" stroke-width="2.5" />
        <text x="${(liveX - 8).toFixed(1)}" y="${Math.max(pad.t + 12, liveY - 10).toFixed(1)}" text-anchor="end" font-size="11.5" font-weight="700" fill="var(--primary)">即時 ${metrics.forwardPe.toFixed(2)}x</text>
        <text x="${pad.l + 6}" y="${pad.t + 14}" font-size="10.5" fill="var(--text-muted)">淺藍帶：±1SD | 灰帶：±2SD | 綠虛線：10Y 均值 (${mean.toFixed(2)}x)</text>
      </svg>
    `;
  }

  function updateScenarioOutput(record, metrics) {
    const cal = record.calibration || {};
    const impEps = Number(cal.impliedForwardEps || metrics.price / Math.max(0.1, metrics.forwardPe));
    const adjEps = impEps * (1 + ui.scenarioEpsAdjPct / 100);
    const targetLevel = ui.scenarioPe * adjEps;
    const upsidePct = metrics.price > 0 ? ((targetLevel / metrics.price) - 1) * 100 : 0;

    dom.valSliderPe.textContent = `${ui.scenarioPe.toFixed(2)}x`;
    dom.valSliderEps.textContent = fmtSigned(ui.scenarioEpsAdjPct, 1, "%");
    dom.scenarioResult.innerHTML = `
      <div class="d-kpi">
        <div class="d-kpi-k">情境隱含 NTM EPS</div>
        <div class="d-kpi-v">${adjEps.toFixed(2)} ${escapeHtml(record.currency)}</div>
      </div>
      <div class="d-kpi">
        <div class="d-kpi-k">目標理論點位 / 價格</div>
        <div class="d-kpi-v">${fmtPrice(targetLevel)}</div>
      </div>
      <div class="d-kpi">
        <div class="d-kpi-k">較即時現價潛在空間</div>
        <div class="d-kpi-v ${upsidePct >= 0 ? "val-up" : "val-down"}">${fmtSigned(upsidePct, 1, "%")}</div>
      </div>
    `;
  }

  function openIndexDialog(id, resetSliders = true) {
    const allItems = Engine.computeAll(ui.erpMode);
    const found = allItems.find((x) => x.record.id === id);
    if (!found) return;

    const { record, metrics } = found;
    const cal = record.calibration || {};
    const hist = record.history10Y || {};
    ui.activeDialogId = id;

    dom.dialogTitle.textContent = `${record.flag} ${record.nameZh} (${record.nameEn} · ${record.id})`;
    dom.dialogSubtitle.textContent = `即時點位：${fmtPrice(metrics.price)} ${record.currency} (${fmtSigned(metrics.changePct, 2, "%")}) · 歷史週期：${hist.period || "2016Q4–2026Q4"}`;

    dom.dialogKpis.innerHTML = `
      <div class="d-kpi"><div class="d-kpi-k">即時 Forward P/E</div><div class="d-kpi-v">${fmtNum(metrics.forwardPe, 2, "x")}</div></div>
      <div class="d-kpi"><div class="d-kpi-k">10Y 歷史分位 / Z</div><div class="d-kpi-v">${fmtNum(metrics.percentile10Y, 1, "%")} (${fmtSigned(metrics.zScore, 2)}σ)</div></div>
      <div class="d-kpi"><div class="d-kpi-k">Trailing P/E · P/B</div><div class="d-kpi-v">${fmtNum(metrics.trailingPe, 2, "x")} · ${fmtNum(metrics.pb, 2, "x")}</div></div>
      <div class="d-kpi"><div class="d-kpi-k">NTM 增長 · PEG</div><div class="d-kpi-v">${fmtSigned(Number(cal.ntmEpsGrowthPct || 0), 1, "%")} · ${metrics.forwardPeg !== null ? fmtNum(metrics.forwardPeg, 2, "x") : "N/M"}</div></div>
      <div class="d-kpi"><div class="d-kpi-k">${ui.erpMode === "US10Y" ? "美債10Y ERP" : "當地10Y ERP"}</div><div class="d-kpi-v ${metrics.erpPct >= 0 ? "val-up" : "val-down"}">${fmtSigned(metrics.erpPct, 2, "%")}</div></div>
    `;

    renderDialogHistoryChart(record, metrics);

    const mean = Number(hist.meanForwardPe || metrics.forwardPe);
    const sd = Number(hist.sdForwardPe || 1);
    const anchors = [
      { label: "-2SD 極度折價", pe: Math.max(1, mean - 2 * sd), price: metrics.targetMinus2SdPrice, up: metrics.upsideMinus2SdPct },
      { label: "-1SD 偏低區間", pe: Math.max(1, mean - sd), price: metrics.targetMinus1SdPrice, up: metrics.upsideMinus1SdPct },
      { label: "10Y 歷史均值", pe: mean, price: metrics.targetMeanPrice, up: metrics.meanReversionUpsidePct },
      { label: "+1SD 偏高區間", pe: mean + sd, price: metrics.targetPlus1SdPrice, up: metrics.upsidePlus1SdPct },
      { label: "+2SD 歷史泡沫區", pe: mean + 2 * sd, price: metrics.targetPlus2SdPrice, up: metrics.upsidePlus2SdPct },
    ];

    dom.dialogReversionTable.innerHTML = `
      <thead>
        <tr>
          <th>統計估值錨點</th>
          <th>目標 Forward P/E</th>
          <th>隱含指數目標點位</th>
          <th>較現價潛在空間</th>
        </tr>
      </thead>
      <tbody>
        ${anchors
          .map(
            (a) => `
          <tr>
            <td><strong>${escapeHtml(a.label)}</strong></td>
            <td>${a.pe.toFixed(2)}x</td>
            <td><strong>${fmtPrice(a.price)}</strong></td>
            <td class="${a.up >= 0 ? "val-up" : "val-down"}">${fmtSigned(a.up, 1, "%")}</td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    `;

    if (resetSliders) {
      ui.scenarioPe = Number(mean.toFixed(2));
      ui.scenarioEpsAdjPct = 0;
      const minPeSlider = Math.max(2, Math.floor(Math.min(mean - 2.5 * sd, metrics.forwardPe) - 1));
      const maxPeSlider = Math.ceil(Math.max(mean + 2.5 * sd, metrics.forwardPe) + 5);
      dom.sliderPe.min = String(minPeSlider);
      dom.sliderPe.max = String(maxPeSlider);
      dom.sliderPe.value = String(ui.scenarioPe);
      dom.sliderEps.value = "0";
    }

    dom.scenarioPresets.innerHTML = anchors
      .map(
        (a) =>
          `<button type="button" class="preset-btn" data-preset-pe="${a.pe.toFixed(2)}">套用 ${escapeHtml(a.label.split(" ")[0])} (${a.pe.toFixed(2)}x)</button>`
      )
      .join("");

    updateScenarioOutput(record, metrics);

    dom.dialogAttribution.innerHTML = `
      <strong>口徑與來源說明 (${escapeHtml(cal.asOfDate || "")})：</strong>
      ${escapeHtml(cal.methodologyNote || "")}<br/>
      <strong>主要來源：</strong>${escapeHtml(cal.primarySource || "")} ｜
      <strong>隱含 NTM EPS：</strong>${Number(cal.impliedForwardEps || 0).toFixed(4)} ${escapeHtml(record.currency)} ｜
      <strong>當地無風險利率：</strong>${escapeHtml(record.bondSpec?.labelZh || "")} (${fmtNum(metrics.local10YYieldPct, 3, "%")}) ｜
      <strong>美債 10Y：</strong>${fmtNum(metrics.us10YYieldPct, 3, "%")}
    `;

    if (!dom.dialog.open) {
      dom.dialog.showModal();
    }
  }

  // ---------------------------------------------------------------------------
  // Master Render
  // ---------------------------------------------------------------------------
  function renderAll() {
    const engState = Engine.getState();
    renderStatusAndBonds(engState);

    const allItems = Engine.computeAll(ui.erpMode);
    if (!allItems.length) return;

    renderKpis(allItems);
    const filtered = getFilteredItems(allItems);
    const sorted = sortItems(filtered);

    renderThermometers(filtered);
    renderTableAndCards(sorted);
    renderScatterChart(filtered);
    renderErpChart(filtered);

    if (ui.activeDialogId && dom.dialog.open) {
      openIndexDialog(ui.activeDialogId, false);
    }
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------
  function handleSort(button) {
    const th = button.closest("th");
    if (!th || !th.dataset.key) return;
    const key = th.dataset.key;
    if (ui.sortKey === key) {
      ui.sortDir = ui.sortDir === "ascending" ? "descending" : "ascending";
    } else {
      ui.sortKey = key;
      ui.sortDir = key === "order" || key === "forwardPe" || key === "percentile10Y" || key === "zScore" || key === "forwardPeg" ? "ascending" : "descending";
    }
    renderAll();
    dom.sortStatus.textContent = `已依 ${button.textContent.trim()} ${ui.sortDir === "ascending" ? "由小到大" : "由大到小"} 排序`;
  }

  dom.table.addEventListener("command", (event) => {
    if (event.command === "--sort" && event.source) handleSort(event.source);
  });

  if (!("commandForElement" in HTMLButtonElement.prototype)) {
    for (const btn of dom.table.tHead.querySelectorAll('button[command="--sort"]')) {
      btn.addEventListener("click", () => handleSort(btn));
    }
  }

  // Theme buttons + cross-tab sync
  applyTheme(getStoredScheme());
  for (const btn of dom.themeBtns) {
    btn.addEventListener("click", () => applyTheme(btn.dataset.theme));
  }
  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") applyTheme(getStoredScheme());
  });

  // ERP mode toggle
  for (const btn of dom.erpBtns) {
    btn.addEventListener("click", () => {
      ui.erpMode = btn.dataset.erp;
      for (const b of dom.erpBtns) {
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      }
      renderAll();
    });
  }

  // Region tabs
  for (const tab of dom.regionTabs) {
    tab.addEventListener("click", () => {
      ui.region = tab.dataset.region;
      for (const t of dom.regionTabs) {
        t.setAttribute("aria-selected", t === tab ? "true" : "false");
      }
      renderAll();
    });
  }

  // Regime filter pills
  for (const pill of dom.regimePills) {
    pill.addEventListener("click", () => {
      ui.regime = pill.dataset.regime;
      for (const p of dom.regimePills) {
        p.setAttribute("aria-pressed", p === pill ? "true" : "false");
      }
      renderAll();
    });
  }

  dom.searchInput.addEventListener("input", () => {
    ui.search = dom.searchInput.value || "";
    renderAll();
  });

  dom.btnRefresh.addEventListener("click", () => {
    Engine.refreshLive().catch(() => {});
  });

  dom.chkAuto.addEventListener("change", () => {
    if (dom.chkAuto.checked) Engine.startAutoRefresh(60000);
    else Engine.stopAutoRefresh();
  });

  dom.btnExportCsv.addEventListener("click", () => {
    const items = sortItems(getFilteredItems(Engine.computeAll(ui.erpMode)));
    const csv = Engine.generateCsv(items, ui.erpMode);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `global_market_valuation_live_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  // Delegated click-to-open modal across KPI, Thermometer, Table, Mobile Cards, Charts
  document.addEventListener("click", (e) => {
    const target = e.target.closest("[data-open-id]");
    if (target) {
      openIndexDialog(target.dataset.openId, true);
      return;
    }
    const row = e.target.closest("#valuation-tbody tr[data-id]");
    if (row) {
      openIndexDialog(row.dataset.id, true);
    }
  });

  // Dialog close + Safari fallback for closedby="any"
  dom.dialogCloseBtn.addEventListener("click", () => dom.dialog.close());
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    dom.dialog.addEventListener("click", (event) => {
      if (event.target !== dom.dialog) return;
      const rect = dom.dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dom.dialog.close();
    });
  }

  // Scenario sliders & preset buttons
  dom.scenarioPresets.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset-pe]");
    if (!btn || !ui.activeDialogId) return;
    ui.scenarioPe = Number(btn.dataset.presetPe);
    dom.sliderPe.value = String(ui.scenarioPe);
    const found = Engine.computeAll(ui.erpMode).find((x) => x.record.id === ui.activeDialogId);
    if (found) updateScenarioOutput(found.record, found.metrics);
  });

  dom.btnResetScenario.addEventListener("click", () => {
    if (!ui.activeDialogId) return;
    const found = Engine.computeAll(ui.erpMode).find((x) => x.record.id === ui.activeDialogId);
    if (!found) return;
    ui.scenarioPe = Number(found.metrics.forwardPe.toFixed(2));
    ui.scenarioEpsAdjPct = 0;
    dom.sliderPe.value = String(ui.scenarioPe);
    dom.sliderEps.value = "0";
    updateScenarioOutput(found.record, found.metrics);
  });

  const onSliderInput = () => {
    if (!ui.activeDialogId) return;
    ui.scenarioPe = Number(dom.sliderPe.value);
    ui.scenarioEpsAdjPct = Number(dom.sliderEps.value);
    const found = Engine.computeAll(ui.erpMode).find((x) => x.record.id === ui.activeDialogId);
    if (found) updateScenarioOutput(found.record, found.metrics);
  };
  dom.sliderPe.addEventListener("input", onSliderInput);
  dom.sliderEps.addEventListener("input", onSliderInput);

  // Boot sequence
  Engine.subscribe(renderAll);
  Engine.loadSnapshot("./data/valuation-snapshot.json")
    .then(() => {
      renderAll();
      return Engine.refreshLive();
    })
    .then(() => {
      if (dom.chkAuto.checked) Engine.startAutoRefresh(60000);
    })
    .catch((err) => {
      console.error("[Dashboard Boot Error]", err);
    });
})();
