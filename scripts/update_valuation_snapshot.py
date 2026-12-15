#!/usr/bin/env python3
"""Merge shard baselines, fetch live index/bond quotes & WSJ P/E ratios,
recompute 10Y valuation metrics, write data/valuation-snapshot.json, and
generate CSV + Excel (.xlsx) artifacts in models/.

Pure Python 3.12 standard library only.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import generate_excel_workbook  # noqa: E402

ROOT = SCRIPT_DIR.parent
DEFAULT_SHARDS_DIR = ROOT / "data" / "shards"
DEFAULT_OUT_SNAPSHOT = ROOT / "data" / "valuation-snapshot.json"
DEFAULT_OUT_MODELS_DIR = ROOT / "models"

SKIP_CNBC_BOND_SYMS = {"SG10Y-SG", "TW10Y-TW"}
DEFAULT_US10Y_YIELD_PCT = 4.867

CNBC_URL_TMPL = (
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
    "?symbols={symbols}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json"
)
QT_URL_TMPL = "https://qt.gtimg.cn/q={symbols}"
YAHOO_URL_TMPL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=5d"
WSJ_PE_YIELDS_URL = "https://www.wsj.com/market-data/stocks/peyields"

WSJ_TICKER_MAP = {
    "INX": "SPX",
    "RIXF": "NDX",
    "DJI": "DJI",
    "RUT": "RUT",
}

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0"}

_DATE_PREFIX_RE = re.compile(r"(\d{4})[-/]?(\d{2})[-/]?(\d{2})")


class ShardLoadError(RuntimeError):
    """Raised when shard files fail schema validation."""


class EmptyShardsError(ShardLoadError):
    """Raised when no shard JSON files exist yet."""


def _is_finite_num(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _parse_float(raw: Any, *, allow_non_positive: bool = False) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        num = float(raw)
    else:
        text = str(raw).strip()
        if not text or text.upper() in {"UNCH", "--", "N/A", "NA", "NONE", "NULL"}:
            return None
        cleaned = text.replace(",", "").replace("%", "").strip()
        try:
            num = float(cleaned)
        except ValueError:
            return None
    if not math.isfinite(num):
        return None
    if not allow_non_positive and num <= 0:
        return None
    return num


def _parse_cnbc_change_pct(raw: Any) -> float:
    if raw is None or isinstance(raw, bool):
        return 0.0
    text = str(raw).strip()
    if not text or text.upper() in {"UNCH", "--", "N/A", "NA"}:
        return 0.0
    parsed = _parse_float(text, allow_non_positive=True)
    return parsed if parsed is not None else 0.0


def _extract_iso_date(time_str: str) -> str:
    if not time_str:
        return ""
    m = _DATE_PREFIX_RE.search(time_str.strip())
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def normal_cdf(x: float) -> float:
    """Standard normal cumulative distribution function via math.erf."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def classify_regime(z_score: float) -> dict[str, str]:
    """Classify 10-year Forward P/E valuation regime from Z-score."""
    return generate_excel_workbook.classify_regime(z_score)


def load_and_merge_shards(shards_dir: Path) -> list[dict[str, Any]]:
    """Read, validate, and merge all JSON shard arrays in ``shards_dir``."""
    if not shards_dir.exists():
        raise EmptyShardsError(f"Shards directory does not exist: {shards_dir}")

    shard_files = sorted(shards_dir.glob("*.json"))
    if not shard_files:
        raise EmptyShardsError(f"No shard JSON files found in {shards_dir}")

    merged: list[dict[str, Any]] = []
    seen_ids: dict[str, str] = {}

    for shard_path in shard_files:
        try:
            raw = json.loads(shard_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ShardLoadError(f"Failed to parse JSON shard {shard_path.name}: {exc}") from exc

        if not isinstance(raw, list) or not raw:
            raise ShardLoadError(f"Shard {shard_path.name} must be a non-empty JSON array")

        for idx_pos, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ShardLoadError(f"Shard {shard_path.name}[{idx_pos}] must be a JSON object")

            rec_id = item.get("id")
            if not isinstance(rec_id, str) or not rec_id.strip():
                raise ShardLoadError(f"Shard {shard_path.name}[{idx_pos}] missing valid 'id'")

            if rec_id in seen_ids:
                raise ShardLoadError(
                    f"Duplicate index id '{rec_id}' found in {shard_path.name} "
                    f"(already defined in {seen_ids[rec_id]})"
                )
            seen_ids[rec_id] = shard_path.name

            order = item.get("order")
            if not isinstance(order, int) or isinstance(order, bool):
                raise ShardLoadError(f"Index '{rec_id}' in {shard_path.name} missing integer 'order'")

            for req_key in ("nameZh", "nameEn", "region", "regionLabel", "currency", "quoteSpec", "bondSpec", "calibration", "history10Y"):
                if req_key not in item or item[req_key] is None:
                    raise ShardLoadError(f"Index '{rec_id}' in {shard_path.name} missing '{req_key}'")

            cal = item["calibration"]
            hist = item["history10Y"]
            if not isinstance(cal, dict) or not isinstance(hist, dict):
                raise ShardLoadError(f"Index '{rec_id}' calibration/history10Y must be objects")

            for num_key in ("refPrice", "refForwardPe", "refTrailingPe", "impliedForwardEps", "impliedTrailingEps"):
                if not _is_finite_num(cal.get(num_key)) or float(cal[num_key]) <= 0:
                    raise ShardLoadError(
                        f"Index '{rec_id}' calibration.{num_key} must be a positive finite number"
                    )

            if not _is_finite_num(hist.get("meanForwardPe")) or not _is_finite_num(hist.get("sdForwardPe")):
                raise ShardLoadError(f"Index '{rec_id}' history10Y missing meanForwardPe/sdForwardPe")

            merged.append(copy.deepcopy(item))

    merged.sort(key=lambda r: (int(r["order"]), str(r["id"])))
    if len(merged) != 27:
        print(f"[warn] Merged {len(merged)} indices across {len(shard_files)} shards (expected 27)")
    return merged


def _http_get_bytes(url: str, headers: dict[str, str], timeout: int = 12) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_cnbc_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch live index and sovereign bond yield quotes from CNBC JSON API.

    Note: CNBC requires pipe ``|`` as the delimiter between multiple symbols.
    Explicitly skips null, empty, ``SG10Y-SG``, and ``TW10Y-TW``.
    """
    unique_syms = list(
        dict.fromkeys(
            s.strip()
            for s in symbols
            if isinstance(s, str) and s.strip() and s.strip() not in SKIP_CNBC_BOND_SYMS
        )
    )
    if not unique_syms:
        return {}

    results: dict[str, dict[str, Any]] = {}
    chunk_size = 20
    for start in range(0, len(unique_syms), chunk_size):
        batch = unique_syms[start : start + chunk_size]
        joined = "|".join(batch)
        encoded = urllib.parse.quote(joined, safe="|.,-")
        url = CNBC_URL_TMPL.format(symbols=encoded)
        try:
            raw_bytes = _http_get_bytes(url, BROWSER_HEADERS, timeout=12)
            payload = json.loads(raw_bytes.decode("utf-8"))
            quotes = (payload.get("FormattedQuoteResult") or {}).get("FormattedQuote") or []
            if isinstance(quotes, dict):
                quotes = [quotes]
            for item in quotes:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("symbol") or "").strip()
                if not sym or sym in SKIP_CNBC_BOND_SYMS:
                    continue
                is_bond = sym.endswith("10Y") or "-10Y" in sym or (
                    len(sym) >= 6 and sym[2:5] == "10Y"
                )
                val = _parse_float(item.get("last"), allow_non_positive=is_bond)
                if val is None:
                    continue
                if is_bond and val < -5.0:
                    continue
                chg_pct = _parse_cnbc_change_pct(item.get("change_pct"))
                yr_high = _parse_float(item.get("yrhiprice"), allow_non_positive=False)
                last_time = str(item.get("last_time") or item.get("last_timedate") or "").strip()
                results[sym] = {
                    "symbol": sym,
                    "price": val,
                    "changePct": chg_pct,
                    "high52w": yr_high,
                    "quoteTime": last_time,
                    "quoteDate": _extract_iso_date(last_time),
                    "source": "cnbc_live",
                }
        except Exception as exc:
            print(f"[warn] CNBC batch fetch failed ({batch[:4]}...): {exc}")
    return results


def fetch_qt_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch live index quotes from Tencent Finance (qt.gtimg.cn, GBK decoded)."""
    unique_syms = list(
        dict.fromkeys(s.strip() for s in symbols if isinstance(s, str) and s.strip())
    )
    if not unique_syms:
        return {}

    results: dict[str, dict[str, Any]] = {}
    chunk_size = 35
    for start in range(0, len(unique_syms), chunk_size):
        batch = unique_syms[start : start + chunk_size]
        url = QT_URL_TMPL.format(symbols=",".join(batch))
        try:
            raw_bytes = _http_get_bytes(url, BROWSER_HEADERS, timeout=10)
            raw_text = raw_bytes.decode("gbk", errors="replace")
            for line in raw_text.strip().splitlines():
                if "=" not in line:
                    continue
                left, right = line.split("=", 1)
                sym = left.strip()
                if sym.startswith("v_"):
                    sym = sym[2:]
                body = right.strip().strip('";')
                if not body:
                    continue
                parts = body.split("~")
                if len(parts) <= 32:
                    continue
                price = _parse_float(parts[3], allow_non_positive=False)
                if price is None:
                    continue
                prev_close = _parse_float(parts[4], allow_non_positive=False) or price
                chg_pct = _parse_float(parts[32], allow_non_positive=True)
                if chg_pct is None:
                    chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
                quote_time = parts[30].strip() if len(parts) > 30 else ""
                results[sym] = {
                    "symbol": sym,
                    "price": price,
                    "prevClose": prev_close,
                    "changePct": chg_pct,
                    "high52w": None,
                    "quoteTime": quote_time,
                    "quoteDate": _extract_iso_date(quote_time),
                    "source": "qt_live",
                }
        except Exception as exc:
            print(f"[warn] QT batch fetch failed ({batch[:4]}...): {exc}")
    return results


def fetch_yahoo_quote(sym: str) -> dict[str, Any] | None:
    """Fallback live quote fetcher via Yahoo Finance v8 chart API."""
    if not sym:
        return None
    url = YAHOO_URL_TMPL.format(symbol=urllib.parse.quote(sym))
    try:
        raw_bytes = _http_get_bytes(url, YAHOO_HEADERS, timeout=8)
        payload = json.loads(raw_bytes.decode("utf-8"))
        chart_res = (payload.get("chart") or {}).get("result") or []
        if not chart_res:
            return None
        res0 = chart_res[0]
        meta = res0.get("meta") or {}
        price = _parse_float(meta.get("regularMarketPrice"), allow_non_positive=False)
        if price is None:
            return None

        closes_raw = (((res0.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
        valid_closes = [c for c in (_parse_float(x, allow_non_positive=False) for x in closes_raw) if c is not None]

        prev_close = _parse_float(meta.get("previousClose"), allow_non_positive=False)
        if prev_close is None:
            if len(valid_closes) >= 2 and abs(price - valid_closes[-1]) / price < 0.01:
                prev_close = valid_closes[-2]
            elif valid_closes:
                prev_close = valid_closes[-1]
            else:
                prev_close = _parse_float(meta.get("chartPreviousClose"), allow_non_positive=False) or price

        chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        high52w = _parse_float(meta.get("fiftyTwoWeekHigh"), allow_non_positive=False)
        mkt_ts = meta.get("regularMarketTime")
        quote_time = ""
        if _is_finite_num(mkt_ts):
            quote_time = datetime.fromtimestamp(float(mkt_ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        return {
            "symbol": sym,
            "price": price,
            "changePct": chg_pct,
            "high52w": high52w,
            "quoteTime": quote_time,
            "quoteDate": _extract_iso_date(quote_time),
            "source": "yahoo_live",
        }
    except Exception as exc:
        print(f"[warn] Yahoo fallback failed for {sym}: {exc}")
        return None


def fetch_wsj_pe_yields() -> dict[str, dict[str, Any]]:
    """Fetch live Forward P/E, Trailing P/E, and Dividend Yield from WSJ.

    Parses ``window.__STATE__`` -> ``mdc_peAndYields_*`` instruments for
    ``SPX`` (``INX``), ``NDX`` (``RIXF``), ``DJI`` (``DJI``), and ``RUT`` (``RUT``).
    Wrapped cleanly so any WSJ outage/HTML change returns an empty dict.
    """
    updates: dict[str, dict[str, Any]] = {}
    try:
        raw_bytes = _http_get_bytes(
            WSJ_PE_YIELDS_URL,
            {**BROWSER_HEADERS, "Accept": "text/html,application/xhtml+xml"},
            timeout=15,
        )
        html = raw_bytes.decode("utf-8", errors="replace")
        marker_idx = html.find("window.__STATE__")
        if marker_idx < 0:
            raise ValueError("window.__STATE__ marker not found in WSJ page")
        eq_idx = html.find("=", marker_idx)
        brace_idx = html.find("{", eq_idx)
        if eq_idx < 0 or brace_idx < 0:
            raise ValueError("JSON start brace not found after window.__STATE__")

        state, _ = json.JSONDecoder().raw_decode(html, brace_idx)
        data_map = state.get("data", state)
        if not isinstance(data_map, dict):
            raise ValueError("Unexpected WSJ __STATE__ structure")

        for key, block in data_map.items():
            if not str(key).startswith("mdc_peAndYields_") or not isinstance(block, dict):
                continue
            inner = block.get("data") or {}
            if isinstance(inner, dict) and isinstance(inner.get("data"), dict):
                inner = inner["data"]
            if not isinstance(inner, dict):
                continue

            trade_date = _extract_iso_date(str(inner.get("tradeDate") or ""))
            instruments = inner.get("instruments") or []
            if not isinstance(instruments, list):
                continue

            for inst in instruments:
                if not isinstance(inst, dict):
                    continue
                ticker = str(inst.get("ticker") or "").strip().upper()
                index_id = WSJ_TICKER_MAP.get(ticker)
                if not index_id:
                    continue

                fwd_pe = _parse_float(inst.get("priceEarningsRatioEstimate"), allow_non_positive=False)
                trail_pe = _parse_float(inst.get("priceEarningsRatio"), allow_non_positive=False)
                div_yield = _parse_float(inst.get("yield"), allow_non_positive=False)
                if fwd_pe is None or trail_pe is None or div_yield is None:
                    continue

                updates[index_id] = {
                    "ticker": ticker,
                    "refForwardPe": round(fwd_pe, 2),
                    "refTrailingPe": round(trail_pe, 2),
                    "dividendYieldPct": round(div_yield, 2),
                    "tradeDate": trade_date,
                }
    except Exception as exc:
        print(f"[warn] WSJ live P/E updater failed (keeping shard baseline): {exc}")
        return {}
    return updates


def _select_index_quote(
    record: dict[str, Any],
    cnbc_quotes: dict[str, dict[str, Any]],
    qt_quotes: dict[str, dict[str, Any]],
    skip_live: bool = False,
) -> dict[str, Any] | None:
    if skip_live:
        return None
    qs = record.get("quoteSpec") or {}
    cnbc_sym = qs.get("cnbc")
    qt_sym = qs.get("qt")
    yahoo_sym = qs.get("yahoo")

    cnbc_q = cnbc_quotes.get(cnbc_sym) if isinstance(cnbc_sym, str) and cnbc_sym else None
    qt_q = qt_quotes.get(qt_sym) if isinstance(qt_sym, str) and qt_sym else None

    if cnbc_q and qt_q:
        cnbc_date = cnbc_q.get("quoteDate") or ""
        qt_date = qt_q.get("quoteDate") or ""
        if qt_date and cnbc_date and qt_date > cnbc_date:
            chosen = dict(qt_q)
            if cnbc_q.get("high52w") is not None:
                chosen["high52w"] = cnbc_q["high52w"]
            return chosen
        return dict(cnbc_q)
    if cnbc_q:
        return dict(cnbc_q)
    if qt_q:
        return dict(qt_q)
    if isinstance(yahoo_sym, str) and yahoo_sym:
        return fetch_yahoo_quote(yahoo_sym)
    return None


def _build_bonds_map(
    indices: list[dict[str, Any]],
    cnbc_quotes: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], float]:
    bond_meta: dict[str, dict[str, Any]] = {
        "US10Y": {"labelZh": "美國 10Y 國債", "baselineYieldPct": DEFAULT_US10Y_YIELD_PCT},
    }
    for rec in indices:
        bs = rec.get("bondSpec") or {}
        sym = bs.get("cnbcYieldSym")
        if not isinstance(sym, str) or not sym.strip() or sym.strip() in SKIP_CNBC_BOND_SYMS:
            continue
        sym = sym.strip()
        baseline = _parse_float(bs.get("baselineYieldPct"), allow_non_positive=True)
        if sym not in bond_meta:
            bond_meta[sym] = {
                "labelZh": str(bs.get("labelZh") or sym),
                "baselineYieldPct": baseline if baseline is not None else DEFAULT_US10Y_YIELD_PCT,
            }

    bonds: dict[str, dict[str, Any]] = {}
    for sym, meta in bond_meta.items():
        q = cnbc_quotes.get(sym)
        if q is not None:
            bonds[sym] = {
                "symbol": sym,
                "labelZh": meta["labelZh"],
                "yieldPct": round(float(q["price"]), 4),
                "changePct": round(float(q.get("changePct") or 0.0), 4),
                "baselineYieldPct": meta["baselineYieldPct"],
                "quoteTime": q.get("quoteTime") or "",
                "source": "cnbc_live",
                "isLive": True,
            }
        else:
            bonds[sym] = {
                "symbol": sym,
                "labelZh": meta["labelZh"],
                "yieldPct": round(float(meta["baselineYieldPct"]), 4),
                "changePct": 0.0,
                "baselineYieldPct": meta["baselineYieldPct"],
                "quoteTime": "",
                "source": "baseline",
                "isLive": False,
            }

    us10y = float(bonds["US10Y"]["yieldPct"])
    return bonds, us10y


def _apply_wsj_calibration(
    record: dict[str, Any],
    wsj_update: dict[str, Any],
    live_quote: dict[str, Any] | None,
) -> None:
    cal = record["calibration"]
    cal["refForwardPe"] = wsj_update["refForwardPe"]
    cal["refTrailingPe"] = wsj_update["refTrailingPe"]
    cal["dividendYieldPct"] = wsj_update["dividendYieldPct"]

    if live_quote is not None and _is_finite_num(live_quote.get("price")) and float(live_quote["price"]) > 0:
        cal["refPrice"] = round(float(live_quote["price"]), 4)

    ref_price = float(cal["refPrice"])
    cal["impliedForwardEps"] = round(ref_price / float(cal["refForwardPe"]), 4)
    cal["impliedTrailingEps"] = round(ref_price / float(cal["refTrailingPe"]), 4)
    cal["impliedDps"] = round(ref_price * float(cal["dividendYieldPct"]) / 100.0, 4)

    imp_bvps = _parse_float(cal.get("impliedBvps"), allow_non_positive=False)
    if imp_bvps is not None:
        cal["pb"] = round(ref_price / imp_bvps, 2)

    if wsj_update.get("tradeDate"):
        cal["asOfDate"] = wsj_update["tradeDate"]


def compute_live_metrics(
    record: dict[str, Any],
    live_quote: dict[str, Any] | None,
    bonds: dict[str, Any],
    us10y_yield_pct: float,
) -> dict[str, Any]:
    """Compute full ``live`` metrics block matching ``generate_excel_workbook._ensure_live_metrics``."""
    cal = record.get("calibration") or {}
    hist = record.get("history10Y") or {}
    bond_spec = record.get("bondSpec") or {}

    ref_price = float(cal["refPrice"])
    if live_quote is not None and _is_finite_num(live_quote.get("price")) and float(live_quote["price"]) > 0:
        price = float(live_quote["price"])
        change_pct = float(live_quote.get("changePct") or 0.0)
        quote_source = str(live_quote.get("source") or "live")
        quote_time = str(live_quote.get("quoteTime") or cal.get("asOfDate") or "")
        is_live = True
        high52w = live_quote.get("high52w")
    else:
        price = ref_price
        change_pct = 0.0
        quote_source = "baseline"
        quote_time = str(cal.get("asOfDate") or "")
        is_live = False
        high52w = None

    imp_fwd_eps = _parse_float(cal.get("impliedForwardEps"), allow_non_positive=False) or 0.0
    imp_trail_eps = _parse_float(cal.get("impliedTrailingEps"), allow_non_positive=False) or 0.0
    imp_bvps = _parse_float(cal.get("impliedBvps"), allow_non_positive=False) or 0.0
    imp_dps = _parse_float(cal.get("impliedDps"), allow_non_positive=True) or 0.0

    fwd_pe = (price / imp_fwd_eps) if imp_fwd_eps > 0 else float(cal["refForwardPe"])
    trail_pe = (price / imp_trail_eps) if imp_trail_eps > 0 else float(cal["refTrailingPe"])
    pb = (price / imp_bvps) if imp_bvps > 0 else float(cal.get("pb") or 0.0)
    div_yield = (imp_dps / price * 100.0) if (price > 0 and imp_dps > 0) else float(cal.get("dividendYieldPct") or 0.0)

    ntm_growth = _parse_float(cal.get("ntmEpsGrowthPct"), allow_non_positive=True)
    fwd_peg = (fwd_pe / ntm_growth) if (ntm_growth is not None and ntm_growth > 0 and fwd_pe > 0) else None

    mean_10y = float(hist.get("meanForwardPe") or fwd_pe)
    sd_10y = float(hist.get("sdForwardPe") or 1.0)
    z_score = ((fwd_pe - mean_10y) / sd_10y) if sd_10y > 0 else 0.0
    percentile_10y = normal_cdf(z_score) * 100.0
    fwd_ey = (100.0 / fwd_pe) if fwd_pe > 0 else 0.0

    bond_sym = bond_spec.get("cnbcYieldSym")
    local_10y: float | None = None
    if isinstance(bond_sym, str) and bond_sym and bond_sym not in SKIP_CNBC_BOND_SYMS and bond_sym in bonds:
        local_10y = _parse_float((bonds.get(bond_sym) or {}).get("yieldPct"), allow_non_positive=True)
    if local_10y is None:
        local_10y = _parse_float(bond_spec.get("baselineYieldPct"), allow_non_positive=True)
    if local_10y is None:
        local_10y = us10y_yield_pct

    erp_local = fwd_ey - local_10y
    erp_us = fwd_ey - us10y_yield_pct

    def _band_price(pe_level: float) -> float | None:
        if imp_fwd_eps > 0 and pe_level > 0:
            return pe_level * imp_fwd_eps
        if fwd_pe > 0 and price > 0 and pe_level > 0:
            return price * (pe_level / fwd_pe)
        return None

    def _band_upside(target: float | None) -> float | None:
        if target is not None and price > 0:
            return ((target / price) - 1.0) * 100.0
        return None

    t_m2 = _band_price(max(0.5, mean_10y - 2.0 * sd_10y))
    t_m1 = _band_price(max(0.5, mean_10y - 1.0 * sd_10y))
    t_mean = _band_price(mean_10y)
    t_p1 = _band_price(mean_10y + 1.0 * sd_10y)
    t_p2 = _band_price(mean_10y + 2.0 * sd_10y)

    def _r4(v: float | None) -> float | None:
        return round(v, 4) if v is not None else None

    live: dict[str, Any] = {
        "price": round(price, 4),
        "changePct": round(change_pct, 4),
        "quoteSource": quote_source,
        "quoteTime": quote_time,
        "isLive": is_live,
        "forwardPe": round(fwd_pe, 4),
        "trailingPe": round(trail_pe, 4),
        "pb": round(pb, 4),
        "dividendYieldPct": round(div_yield, 4),
        "forwardPeg": _r4(fwd_peg),
        "forwardEarningsYieldPct": round(fwd_ey, 4),
        "zScore": round(z_score, 4),
        "percentile10Y": round(percentile_10y, 4),
        "local10YYieldPct": round(local_10y, 4),
        "us10YYieldPct": round(us10y_yield_pct, 4),
        "erpLocalPct": round(erp_local, 4),
        "erpUsPct": round(erp_us, 4),
        "targetMinus2SdPrice": _r4(t_m2),
        "upsideMinus2SdPct": _r4(_band_upside(t_m2)),
        "targetMinus1SdPrice": _r4(t_m1),
        "upsideMinus1SdPct": _r4(_band_upside(t_m1)),
        "targetMeanPrice": _r4(t_mean),
        "meanReversionUpsidePct": _r4(_band_upside(t_mean)),
        "targetPlus1SdPrice": _r4(t_p1),
        "upsidePlus1SdPct": _r4(_band_upside(t_p1)),
        "targetPlus2SdPrice": _r4(t_p2),
        "upsidePlus2SdPct": _r4(_band_upside(t_p2)),
        "regime": classify_regime(z_score),
    }
    if _is_finite_num(high52w) and float(high52w) > 0:
        live["high52w"] = round(float(high52w), 4)
    return live


def _update_latest_history_point(record: dict[str, Any], live_fwd_pe: float) -> None:
    hist = record.get("history10Y") or {}
    series = hist.get("series")
    if not isinstance(series, list):
        return
    rounded_pe = round(live_fwd_pe, 2)
    for pt in series:
        if isinstance(pt, dict) and str(pt.get("date") or "") == "2026-12":
            pt["fwdPe"] = rounded_pe
            return
    series.append({"date": "2026-12", "fwdPe": rounded_pe})


def build_snapshot_payload(
    indices: list[dict[str, Any]],
    *,
    skip_live: bool = False,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Fetch live quotes & WSJ valuations, compute metrics, and build snapshot dict."""
    cnbc_syms: list[str] = ["US10Y"]
    qt_syms: list[str] = []

    for rec in indices:
        qs = rec.get("quoteSpec") or {}
        bs = rec.get("bondSpec") or {}
        if isinstance(qs.get("cnbc"), str) and qs["cnbc"].strip():
            cnbc_syms.append(qs["cnbc"].strip())
        if isinstance(qs.get("qt"), str) and qs["qt"].strip():
            qt_syms.append(qs["qt"].strip())
        bond_sym = bs.get("cnbcYieldSym")
        if isinstance(bond_sym, str) and bond_sym.strip() and bond_sym.strip() not in SKIP_CNBC_BOND_SYMS:
            cnbc_syms.append(bond_sym.strip())

    cnbc_quotes: dict[str, dict[str, Any]]
    qt_quotes: dict[str, dict[str, Any]]
    wsj_updates: dict[str, dict[str, Any]]
    if skip_live:
        cnbc_quotes = {}
        qt_quotes = {}
        wsj_updates = {}
    else:
        cnbc_quotes = fetch_cnbc_quotes(cnbc_syms)
        qt_quotes = fetch_qt_quotes(qt_syms)
        wsj_updates = fetch_wsj_pe_yields()

    bonds, us10y_yield_pct = _build_bonds_map(indices, cnbc_quotes)

    source_counts = {"cnbc_live": 0, "qt_live": 0, "yahoo_live": 0, "baseline": 0, "wsj_updated": 0}
    for rec in indices:
        live_q = _select_index_quote(rec, cnbc_quotes, qt_quotes, skip_live=skip_live)
        rec_id = str(rec.get("id") or "")
        if rec_id in wsj_updates:
            _apply_wsj_calibration(rec, wsj_updates[rec_id], live_q)
            source_counts["wsj_updated"] += 1

        live_block = compute_live_metrics(rec, live_q, bonds, us10y_yield_pct)
        rec["live"] = live_block
        _update_latest_history_point(rec, float(live_block["forwardPe"]))

        src = str(live_block["quoteSource"])
        source_counts[src] = source_counts.get(src, 0) + 1

    now_utc = datetime.now(timezone.utc)
    now_hkt = now_utc.astimezone(timezone(timedelta(hours=8)))
    payload = {
        "updatedAtUtc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updatedAtHkt": now_hkt.strftime("%Y-%m-%d %H:%M:%S HKT"),
        "us10YYieldPct": round(us10y_yield_pct, 4),
        "bonds": bonds,
        "indices": indices,
    }
    return payload, source_counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Update global market valuation snapshot JSON and Excel/CSV artifacts."
    )
    parser.add_argument(
        "--shards-dir",
        type=Path,
        default=DEFAULT_SHARDS_DIR,
        help="Directory containing data/shards/*.json",
    )
    parser.add_argument(
        "--out-snapshot",
        type=Path,
        default=DEFAULT_OUT_SNAPSHOT,
        help="Output path for valuation-snapshot.json",
    )
    parser.add_argument(
        "--out-models-dir",
        type=Path,
        default=DEFAULT_OUT_MODELS_DIR,
        help="Output directory for CSV and Excel (.xlsx) artifacts",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate shards and run pipeline in memory without writing output files",
    )
    parser.add_argument(
        "--skip-live",
        action="store_true",
        help="Skip live network fetches (CNBC/QT/Yahoo/WSJ) and use shard baselines",
    )
    args = parser.parse_args(argv)

    try:
        indices = load_and_merge_shards(args.shards_dir)
    except EmptyShardsError as exc:
        if args.dry_run:
            print(f"[dry-run] {exc}; skipping pipeline execution gracefully.")
            return 0
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except ShardLoadError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    payload, stats = build_snapshot_payload(indices, skip_live=args.skip_live)

    if args.dry_run:
        print(
            f"[dry-run] Validated {len(payload['indices'])} indices | "
            f"US10Y={payload['us10YYieldPct']:.3f}% | sources={stats}"
        )
        return 0

    args.out_snapshot.parent.mkdir(parents=True, exist_ok=True)
    args.out_snapshot.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    csv_path, xlsx_path = generate_excel_workbook.generate_artifacts(payload, args.out_models_dir)
    print(
        f"[ok] Wrote {args.out_snapshot} ({len(payload['indices'])} indices, "
        f"US10Y={payload['us10YYieldPct']:.3f}%, sources={stats})"
    )
    print(f"[ok] Generated {csv_path} and {xlsx_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
