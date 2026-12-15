/**
 * Global Market Valuation Live Quote & Forward P/E / ERP Calculation Engine
 * Browser CORS direct integration via quote.cnbc.com + qt.gtimg.cn + data/valuation-snapshot.json
 */
(function () {
  const SKIP_CNBC_BONDS = new Set(["SG10Y-SG", "TW10Y-TW"]);

  const state = {
    snapshot: null,
    livePrices: {}, // id -> { price, changePct, yrHigh, quoteSource, quoteTime, isLive }
    bonds: {}, // sym -> { yieldPct, changePct, source }
    us10YYieldPct: 4.859,
    updatedAtHkt: null,
    updatedAtUtc: null,
    liveStatus: "loading", // loading | live | snapshot_only | error
    lastError: null,
    isRefreshing: false,
  };

  const listeners = new Set();
  let timerId = null;

  function notify() {
    for (const fn of listeners) {
      try {
        fn(getState());
      } catch (err) {
        console.error("[GlobalValuationEngine] listener error:", err);
      }
    }
  }

  function erfApprox(x) {
    const sign = x >= 0 ? 1 : -1;
    const ax = Math.abs(x);
    const t = 1 / (1 + 0.3275911 * ax);
    const y =
      1 -
      (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t +
        0.254829592) *
        t) *
        Math.exp(-ax * ax);
    return sign * y;
  }

  function normalCdf(z) {
    if (!Number.isFinite(z)) return 0.5;
    return 0.5 * (1 + erfApprox(z / Math.SQRT2));
  }

  function classifyRegime(zScore) {
    if (zScore <= -1.0) {
      return { code: "DEEP_CHEAP", label: "極度低估 (< -1SD)", cls: "regime-deep-cheap" };
    }
    if (zScore <= -0.35) {
      return { code: "CHEAP", label: "偏低估值", cls: "regime-cheap" };
    }
    if (zScore < 0.35) {
      return { code: "FAIR", label: "合理區間", cls: "regime-fair" };
    }
    if (zScore < 1.0) {
      return { code: "WARM", label: "偏高估值", cls: "regime-warm" };
    }
    return { code: "EXPENSIVE", label: "高估警戒 (> +1SD)", cls: "regime-expensive" };
  }

  function parseCnbcNum(raw) {
    if (raw === null || raw === undefined) return null;
    const s = String(raw).trim();
    if (!s || s === "—" || s === "-" || s.toUpperCase() === "NONE") return null;
    if (s.toUpperCase() === "UNCH") return 0;
    const cleaned = s.replace(/[,%\s+]/g, "");
    const num = Number(cleaned);
    return Number.isFinite(num) ? num : null;
  }

  function seedFromSnapshot(snap) {
    state.snapshot = snap;
    state.updatedAtHkt = snap.updatedAtHkt || null;
    state.updatedAtUtc = snap.updatedAtUtc || null;
    if (Number.isFinite(snap.us10YYieldPct)) {
      state.us10YYieldPct = Number(snap.us10YYieldPct);
    }
    if (snap.bonds) {
      for (const [k, v] of Object.entries(snap.bonds)) {
        if (!SKIP_CNBC_BONDS.has(k) && v && Number.isFinite(Number(v.yieldPct))) {
          state.bonds[k] = {
            yieldPct: Number(v.yieldPct),
            changePct: Number(v.changePct || 0),
            source: v.source || "snapshot",
          };
        }
      }
    }
    if (Array.isArray(snap.indices)) {
      for (const rec of snap.indices) {
        const l = rec.live || {};
        const cal = rec.calibration || {};
        state.livePrices[rec.id] = {
          price: Number.isFinite(Number(l.price)) ? Number(l.price) : Number(cal.refPrice),
          changePct: Number.isFinite(Number(l.changePct)) ? Number(l.changePct) : 0,
          yrHigh: Number.isFinite(Number(l.yrHigh)) ? Number(l.yrHigh) : null,
          quoteSource: l.quoteSource || "snapshot",
          quoteTime: l.quoteTime || cal.asOfDate || "",
          isLive: Boolean(l.isLive),
        };
      }
    }
  }

  async function loadSnapshot(url = "./data/valuation-snapshot.json") {
    try {
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const snap = await res.json();
      seedFromSnapshot(snap);
      state.liveStatus = "snapshot_only";
      notify();
      return snap;
    } catch (err) {
      state.liveStatus = "error";
      state.lastError = err.message || String(err);
      notify();
      throw err;
    }
  }

  async function fetchCnbcBatch(symbols) {
    const uniq = [...new Set((symbols || []).filter(Boolean))];
    if (!uniq.length) return {};
    const out = {};
    const chunkSize = 36;
    for (let i = 0; i < uniq.length; i += chunkSize) {
      const slice = uniq.slice(i, i + chunkSize);
      const url =
        "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols=" +
        encodeURIComponent(slice.join("|")) +
        "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json";
      try {
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 7500);
        const res = await fetch(url, { signal: ctrl.signal, cache: "no-store" });
        clearTimeout(timer);
        if (!res.ok) continue;
        const d = await res.json();
        const list = d?.FormattedQuoteResult?.FormattedQuote || [];
        const arr = Array.isArray(list) ? list : [list];
        for (const q of arr) {
          if (!q || !q.symbol) continue;
          const last = parseCnbcNum(q.last);
          if (last === null || last <= 0) continue;
          const chgPct = parseCnbcNum(q.change_pct) ?? 0;
          const yrHigh = parseCnbcNum(q.yrhiprice);
          out[q.symbol] = {
            price: last,
            changePct: chgPct,
            yrHigh,
            time: q.last_time || "",
          };
        }
      } catch (_) {}
    }
    return out;
  }

  async function fetchQtBatch(symbols) {
    const uniq = [...new Set((symbols || []).filter(Boolean))];
    if (!uniq.length) return {};
    const out = {};
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 7500);
      const res = await fetch(`https://qt.gtimg.cn/q=${uniq.join(",")}`, {
        signal: ctrl.signal,
        cache: "no-store",
      });
      clearTimeout(timer);
      if (!res.ok) return out;
      const buf = await res.arrayBuffer();
      let txt = "";
      try {
        txt = new TextDecoder("gbk").decode(buf);
      } catch (_) {
        txt = new TextDecoder("utf-8").decode(buf);
      }
      for (const line of txt.split("\n")) {
        const eq = line.indexOf("=");
        if (eq < 0) continue;
        const sym = line.slice(0, eq).trim().replace(/^v_/, "");
        const body = line.slice(eq + 1).trim().replace(/^"|";?$/g, "");
        if (!body) continue;
        const p = body.split("~");
        if (p.length < 34) continue;
        const price = parseFloat(p[3]);
        if (!Number.isFinite(price) || price <= 0) continue;
        const chgPct = parseFloat(p[32]) || 0;
        const yrHigh = p[33] ? parseFloat(p[33]) : null;
        out[sym] = {
          price,
          changePct: chgPct,
          yrHigh: Number.isFinite(yrHigh) ? yrHigh : null,
          time: p[30] || "",
        };
      }
    } catch (_) {}
    return out;
  }

  async function refreshLive() {
    if (!state.snapshot || !Array.isArray(state.snapshot.indices)) return false;
    if (state.isRefreshing) return false;
    state.isRefreshing = true;
    notify();

    const cnbcIndexSyms = [];
    const bondSyms = ["US10Y"];
    const qtSyms = [];

    for (const rec of state.snapshot.indices) {
      if (rec.quoteSpec?.cnbc) cnbcIndexSyms.push(rec.quoteSpec.cnbc);
      if (rec.quoteSpec?.qt) qtSyms.push(rec.quoteSpec.qt);
      const bSym = rec.bondSpec?.cnbcYieldSym;
      if (bSym && !SKIP_CNBC_BONDS.has(bSym)) bondSyms.push(bSym);
    }

    const [cnbcData, qtData] = await Promise.all([
      fetchCnbcBatch([...cnbcIndexSyms, ...bondSyms]),
      fetchQtBatch(qtSyms),
    ]);

    let updatedCount = 0;

    for (const bSym of new Set(bondSyms)) {
      if (SKIP_CNBC_BONDS.has(bSym)) continue;
      const hit = cnbcData[bSym];
      if (hit && hit.price > 0) {
        state.bonds[bSym] = {
          yieldPct: hit.price,
          changePct: hit.changePct,
          source: "cnbc_live",
        };
        if (bSym === "US10Y") {
          state.us10YYieldPct = hit.price;
        }
      }
    }

    for (const rec of state.snapshot.indices) {
      const qs = rec.quoteSpec || {};
      const cnbcHit = qs.cnbc ? cnbcData[qs.cnbc] : null;
      const qtHit = qs.qt ? qtData[qs.qt] : null;
      const preferQt = rec.id === "HSTECH" || rec.id === "CSI300" || !cnbcHit;
      const chosen = preferQt ? qtHit || cnbcHit : cnbcHit || qtHit;
      if (chosen && chosen.price > 0) {
        const prevEntry = state.livePrices[rec.id] || {};
        state.livePrices[rec.id] = {
          price: chosen.price,
          changePct: chosen.changePct,
          yrHigh: chosen.yrHigh ?? prevEntry.yrHigh ?? null,
          quoteSource: chosen === cnbcHit ? "cnbc_live" : "qt_live",
          quoteTime: chosen.time || prevEntry.quoteTime || "",
          isLive: true,
        };
        updatedCount += 1;
      }
    }

    if (updatedCount > 0) {
      state.liveStatus = "live";
      const now = new Date();
      try {
        state.updatedAtHkt =
          now.toLocaleString("sv-SE", { timeZone: "Asia/Hong_Kong" }).replace("T", " ") + " HKT";
      } catch (_) {
        state.updatedAtHkt = now.toISOString();
      }
      state.updatedAtUtc = now.toISOString();
    } else if (state.liveStatus !== "live") {
      state.liveStatus = "snapshot_only";
    }

    state.isRefreshing = false;
    notify();
    return updatedCount > 0;
  }

  function computeIndexMetrics(record, erpBenchmarkMode = "LOCAL") {
    const cal = record.calibration || {};
    const hist = record.history10Y || {};
    const bondSpec = record.bondSpec || {};
    const liveEntry = state.livePrices[record.id] || {};
    const snapLive = record.live || {};

    const livePrice = Number.isFinite(liveEntry.price)
      ? liveEntry.price
      : Number(snapLive.price || cal.refPrice || 0);
    const dayChangePct = Number.isFinite(liveEntry.changePct)
      ? liveEntry.changePct
      : Number(snapLive.changePct || 0);
    const yrHigh = Number.isFinite(liveEntry.yrHigh)
      ? liveEntry.yrHigh
      : Number.isFinite(Number(snapLive.yrHigh))
        ? Number(snapLive.yrHigh)
        : null;
    const drawdownFrom52wHighPct =
      yrHigh && yrHigh > 0 ? ((livePrice / yrHigh) - 1) * 100 : null;

    const fwdPe =
      cal.impliedForwardEps > 0 ? livePrice / cal.impliedForwardEps : Number(cal.refForwardPe || 0);
    const trailPe =
      cal.impliedTrailingEps > 0
        ? livePrice / cal.impliedTrailingEps
        : Number(cal.refTrailingPe || 0);
    const pb = cal.impliedBvps > 0 ? livePrice / cal.impliedBvps : Number(cal.pb || 0);
    const dividendYieldPct =
      livePrice > 0 && cal.impliedDps > 0
        ? (cal.impliedDps / livePrice) * 100
        : Number(cal.dividendYieldPct || 0);

    const mean = Number(hist.meanForwardPe || fwdPe);
    const sd = Number(hist.sdForwardPe || 1);
    const zScore = sd > 0 ? (fwdPe - mean) / sd : 0;
    const percentile10Y = normalCdf(zScore) * 100;

    const ntmGrowth = Number(cal.ntmEpsGrowthPct);
    const forwardPeg =
      Number.isFinite(ntmGrowth) && ntmGrowth > 0 && fwdPe > 0 ? fwdPe / ntmGrowth : null;
    const forwardEarningsYieldPct = fwdPe > 0 ? 100 / fwdPe : 0;

    const bondSym = bondSpec.cnbcYieldSym;
    const local10YYieldPct =
      bondSym && !SKIP_CNBC_BONDS.has(bondSym) && Number.isFinite(state.bonds[bondSym]?.yieldPct)
        ? state.bonds[bondSym].yieldPct
        : Number(bondSpec.baselineYieldPct ?? state.us10YYieldPct);
    const us10YYieldPct = Number(state.bonds["US10Y"]?.yieldPct ?? state.us10YYieldPct ?? 4.859);
    const activeBondYieldPct = erpBenchmarkMode === "US10Y" ? us10YYieldPct : local10YYieldPct;

    const erpLocalPct = forwardEarningsYieldPct - local10YYieldPct;
    const erpUsPct = forwardEarningsYieldPct - us10YYieldPct;
    const erpPct = erpBenchmarkMode === "US10Y" ? erpUsPct : erpLocalPct;

    const bandTarget = (peLevel) => {
      const clampedPe = Math.max(0.5, peLevel);
      if (cal.impliedForwardEps > 0) return clampedPe * cal.impliedForwardEps;
      if (fwdPe > 0 && livePrice > 0) return livePrice * (clampedPe / fwdPe);
      return livePrice;
    };
    const bandUpside = (target) => (livePrice > 0 ? ((target / livePrice) - 1) * 100 : 0);

    const targetMinus2SdPrice = bandTarget(mean - 2 * sd);
    const targetMinus1SdPrice = bandTarget(mean - sd);
    const targetMeanPrice = bandTarget(mean);
    const targetPlus1SdPrice = bandTarget(mean + sd);
    const targetPlus2SdPrice = bandTarget(mean + 2 * sd);

    return {
      price: livePrice,
      changePct: dayChangePct,
      yrHigh,
      drawdownFrom52wHighPct,
      forwardPe: fwdPe,
      trailingPe: trailPe,
      pb,
      dividendYieldPct,
      forwardPeg,
      forwardEarningsYieldPct,
      zScore,
      percentile10Y,
      local10YYieldPct,
      us10YYieldPct,
      activeBondYieldPct,
      erpLocalPct,
      erpUsPct,
      erpPct,
      targetMinus2SdPrice,
      upsideMinus2SdPct: bandUpside(targetMinus2SdPrice),
      targetMinus1SdPrice,
      upsideMinus1SdPct: bandUpside(targetMinus1SdPrice),
      targetMeanPrice,
      meanReversionUpsidePct: bandUpside(targetMeanPrice),
      targetPlus1SdPrice,
      upsidePlus1SdPct: bandUpside(targetPlus1SdPrice),
      targetPlus2SdPrice,
      upsidePlus2SdPct: bandUpside(targetPlus2SdPrice),
      regime: classifyRegime(zScore),
      quoteSource: liveEntry.quoteSource || "snapshot",
      quoteTime: liveEntry.quoteTime || cal.asOfDate || "",
      isLive: Boolean(liveEntry.isLive),
    };
  }

  function computeAll(erpBenchmarkMode = "LOCAL") {
    if (!state.snapshot || !Array.isArray(state.snapshot.indices)) return [];
    return [...state.snapshot.indices]
      .sort((a, b) => Number(a.order || 999) - Number(b.order || 999))
      .map((record) => ({
        record,
        metrics: computeIndexMetrics(record, erpBenchmarkMode),
      }));
  }

  function csvCell(val) {
    const s = val === null || val === undefined ? "" : String(val);
    if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
    return s;
  }

  function generateCsv(items, erpBenchmarkMode = "LOCAL") {
    const headers = [
      "序號",
      "代碼",
      "市場板塊",
      "指數名稱(繁中)",
      "指數名稱(英文)",
      "幣種",
      "即時點位/價格",
      "日漲跌幅(%)",
      "Forward P/E",
      "Trailing P/E",
      "P/B",
      "股息率(%)",
      "NTM EPS增長(%)",
      "Forward PEG",
      "10Y均值PE",
      "10Y標準差",
      "10Y分位數(%)",
      "Z-Score",
      "估值區間定位",
      "當地10Y國債(%)",
      "美債10Y(%)",
      erpBenchmarkMode === "US10Y" ? "當前採用ERP-美債10Y(%)" : "當前採用ERP-當地10Y(%)",
      "當地10Y ERP(%)",
      "美債10Y ERP(%)",
      "均值回歸目標價",
      "均值回歸空間(%)",
      "數據來源",
      "口徑日期",
    ];
    const lines = [headers.map(csvCell).join(",")];
    for (const { record, metrics } of items) {
      const cal = record.calibration || {};
      const hist = record.history10Y || {};
      lines.push(
        [
          record.order,
          record.id,
          record.regionLabel,
          record.nameZh,
          record.nameEn,
          record.currency,
          metrics.price.toFixed(2),
          metrics.changePct.toFixed(2),
          metrics.forwardPe.toFixed(2),
          metrics.trailingPe.toFixed(2),
          metrics.pb.toFixed(2),
          metrics.dividendYieldPct.toFixed(2),
          Number(cal.ntmEpsGrowthPct || 0).toFixed(1),
          metrics.forwardPeg !== null ? metrics.forwardPeg.toFixed(2) : "N/M",
          Number(hist.meanForwardPe || 0).toFixed(2),
          Number(hist.sdForwardPe || 0).toFixed(2),
          metrics.percentile10Y.toFixed(1),
          metrics.zScore.toFixed(2),
          metrics.regime.label,
          metrics.local10YYieldPct.toFixed(3),
          metrics.us10YYieldPct.toFixed(3),
          metrics.erpPct.toFixed(2),
          metrics.erpLocalPct.toFixed(2),
          metrics.erpUsPct.toFixed(2),
          metrics.targetMeanPrice.toFixed(2),
          metrics.meanReversionUpsidePct.toFixed(1),
          cal.primarySource || "",
          cal.asOfDate || "",
        ]
          .map(csvCell)
          .join(",")
      );
    }
    return "\uFEFF" + lines.join("\r\n");
  }

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function startAutoRefresh(ms = 60000) {
    stopAutoRefresh();
    timerId = setInterval(() => {
      refreshLive().catch(() => {});
    }, ms);
  }

  function stopAutoRefresh() {
    if (timerId !== null) {
      clearInterval(timerId);
      timerId = null;
    }
  }

  function getState() {
    return {
      snapshot: state.snapshot,
      livePrices: { ...state.livePrices },
      bonds: { ...state.bonds },
      us10YYieldPct: state.us10YYieldPct,
      updatedAtHkt: state.updatedAtHkt,
      updatedAtUtc: state.updatedAtUtc,
      liveStatus: state.liveStatus,
      lastError: state.lastError,
      isRefreshing: state.isRefreshing,
    };
  }

  window.GlobalValuationEngine = {
    loadSnapshot,
    refreshLive,
    computeIndexMetrics,
    computeAll,
    generateCsv,
    subscribe,
    startAutoRefresh,
    stopAutoRefresh,
    getState,
    normalCdf,
    classifyRegime,
  };
})();
