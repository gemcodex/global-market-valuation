#!/usr/bin/env python3
"""Pure Python 3.12 stdlib exporter for global market valuation CSV & Excel (.xlsx).

Produces two artifacts inside ``out_dir`` (default: ``models/``):
1. ``global_market_valuation_latest.csv`` (UTF-8 with BOM ``utf-8-sig``)
2. ``全球股市27大指數估值總表_ForwardPE_ERP.xlsx`` (4-sheet ECMA-376 OpenXML workbook)

Can be imported as a module (``generate_artifacts(snapshot_data, out_dir)``) or
executed standalone (``python3 scripts/generate_excel_workbook.py``).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT_PATH = ROOT / "data" / "valuation-snapshot.json"
DEFAULT_OUT_DIR = ROOT / "models"

CSV_FILENAME = "global_market_valuation_latest.csv"
XLSX_FILENAME = "全球股市27大指數估值總表_ForwardPE_ERP.xlsx"

_INVALID_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SKIP_CNBC_BOND_SYMS = {"SG10Y-SG", "TW10Y-TW"}


def _clean_xml_text(value: Any) -> str:
    text = "" if value is None else str(value)
    text = _INVALID_XML_CTRL_RE.sub("", text)
    return escape(text, {'"': "&quot;", "'": "&apos;"})


def _col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letters (1 -> A, 27 -> AA)."""
    n = col_idx
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def _is_finite_num(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def normal_cdf(x: float) -> float:
    """Standard normal cumulative distribution function via math.erf."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def classify_regime(z_score: float) -> dict[str, str]:
    """Classify 10-year Forward P/E valuation regime from Z-score."""
    if z_score <= -1.0:
        return {
            "code": "DEEP_CHEAP",
            "label": "極度低估 (< -1SD)",
            "cls": "regime-deep-cheap",
        }
    if z_score <= -0.35:
        return {
            "code": "CHEAP",
            "label": "偏低估值",
            "cls": "regime-cheap",
        }
    if z_score < 0.35:
        return {
            "code": "FAIR",
            "label": "合理區間",
            "cls": "regime-fair",
        }
    if z_score < 1.0:
        return {
            "code": "WARM",
            "label": "偏高估值",
            "cls": "regime-warm",
        }
    return {
        "code": "EXPENSIVE",
        "label": "高估警戒 (> +1SD)",
        "cls": "regime-expensive",
    }


def _safe_float(val: Any, default: float | None = None) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return float(val)
    return default


def _ensure_live_metrics(
    record: dict[str, Any],
    bonds: dict[str, Any],
    us10y_yield_pct: float,
) -> dict[str, Any]:
    """Return complete ``live`` metrics block, computing any missing values."""
    cal = record.get("calibration") or {}
    hist = record.get("history10Y") or {}
    bond_spec = record.get("bondSpec") or {}
    existing = dict(record.get("live") or {})

    ref_price = _safe_float(cal.get("refPrice"), 0.0) or 0.0
    price = _safe_float(existing.get("price"), ref_price) or ref_price

    imp_fwd_eps = _safe_float(cal.get("impliedForwardEps"), 0.0) or 0.0
    imp_trail_eps = _safe_float(cal.get("impliedTrailingEps"), 0.0) or 0.0
    imp_bvps = _safe_float(cal.get("impliedBvps"), 0.0) or 0.0
    imp_dps = _safe_float(cal.get("impliedDps"), 0.0) or 0.0

    fwd_pe = _safe_float(existing.get("forwardPe"))
    if fwd_pe is None:
        fwd_pe = (price / imp_fwd_eps) if imp_fwd_eps > 0 else (_safe_float(cal.get("refForwardPe"), 0.0) or 0.0)

    trail_pe = _safe_float(existing.get("trailingPe"))
    if trail_pe is None:
        trail_pe = (price / imp_trail_eps) if imp_trail_eps > 0 else (_safe_float(cal.get("refTrailingPe"), 0.0) or 0.0)

    pb = _safe_float(existing.get("pb"))
    if pb is None:
        pb = (price / imp_bvps) if imp_bvps > 0 else (_safe_float(cal.get("pb"), 0.0) or 0.0)

    div_yield = _safe_float(existing.get("dividendYieldPct"))
    if div_yield is None:
        div_yield = (imp_dps / price * 100.0) if (price > 0 and imp_dps > 0) else (_safe_float(cal.get("dividendYieldPct"), 0.0) or 0.0)

    ntm_growth = _safe_float(cal.get("ntmEpsGrowthPct"))
    fwd_peg = _safe_float(existing.get("forwardPeg"))
    if fwd_peg is None and ntm_growth is not None and ntm_growth > 0 and fwd_pe > 0:
        fwd_peg = fwd_pe / ntm_growth

    mean_10y = _safe_float(hist.get("meanForwardPe"), fwd_pe) or fwd_pe
    sd_10y = _safe_float(hist.get("sdForwardPe"), 1.0) or 1.0

    z_score = _safe_float(existing.get("zScore"))
    if z_score is None:
        z_score = (fwd_pe - mean_10y) / sd_10y if sd_10y > 0 else 0.0

    percentile_10y = _safe_float(existing.get("percentile10Y"))
    if percentile_10y is None:
        percentile_10y = normal_cdf(z_score) * 100.0

    fwd_ey = (100.0 / fwd_pe) if fwd_pe > 0 else 0.0

    bond_sym = bond_spec.get("cnbcYieldSym")
    local_10y = _safe_float(existing.get("local10YYieldPct"))
    if local_10y is None:
        if bond_sym and bond_sym not in _SKIP_CNBC_BOND_SYMS and bond_sym in bonds:
            local_10y = _safe_float((bonds.get(bond_sym) or {}).get("yieldPct"))
        if local_10y is None:
            local_10y = _safe_float(bond_spec.get("baselineYieldPct"), us10y_yield_pct) or us10y_yield_pct

    us_10y = _safe_float(existing.get("us10YYieldPct"), us10y_yield_pct) or us10y_yield_pct

    erp_local = _safe_float(existing.get("erpLocalPct"))
    if erp_local is None:
        erp_local = fwd_ey - local_10y

    erp_us = _safe_float(existing.get("erpUsPct"))
    if erp_us is None:
        erp_us = fwd_ey - us_10y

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

    t_m2 = _safe_float(existing.get("targetMinus2SdPrice")) or _band_price(max(0.5, mean_10y - 2.0 * sd_10y))
    t_m1 = _safe_float(existing.get("targetMinus1SdPrice")) or _band_price(max(0.5, mean_10y - 1.0 * sd_10y))
    t_mean = _safe_float(existing.get("targetMeanPrice")) or _band_price(mean_10y)
    t_p1 = _safe_float(existing.get("targetPlus1SdPrice")) or _band_price(mean_10y + 1.0 * sd_10y)
    t_p2 = _safe_float(existing.get("targetPlus2SdPrice")) or _band_price(mean_10y + 2.0 * sd_10y)

    regime = existing.get("regime")
    if not isinstance(regime, dict) or "label" not in regime:
        regime = classify_regime(z_score)

    return {
        "price": price,
        "changePct": _safe_float(existing.get("changePct"), 0.0) or 0.0,
        "quoteSource": existing.get("quoteSource") or "baseline",
        "quoteTime": existing.get("quoteTime") or cal.get("asOfDate") or "",
        "isLive": bool(existing.get("isLive", False)),
        "forwardPe": fwd_pe,
        "trailingPe": trail_pe,
        "pb": pb,
        "dividendYieldPct": div_yield,
        "forwardPeg": fwd_peg,
        "forwardEarningsYieldPct": fwd_ey,
        "zScore": z_score,
        "percentile10Y": percentile_10y,
        "local10YYieldPct": local_10y,
        "us10YYieldPct": us_10y,
        "erpLocalPct": erp_local,
        "erpUsPct": erp_us,
        "targetMinus2SdPrice": t_m2,
        "upsideMinus2SdPct": _safe_float(existing.get("upsideMinus2SdPct")) if _safe_float(existing.get("upsideMinus2SdPct")) is not None else _band_upside(t_m2),
        "targetMinus1SdPrice": t_m1,
        "upsideMinus1SdPct": _safe_float(existing.get("upsideMinus1SdPct")) if _safe_float(existing.get("upsideMinus1SdPct")) is not None else _band_upside(t_m1),
        "targetMeanPrice": t_mean,
        "meanReversionUpsidePct": _safe_float(existing.get("meanReversionUpsidePct")) if _safe_float(existing.get("meanReversionUpsidePct")) is not None else _band_upside(t_mean),
        "targetPlus1SdPrice": t_p1,
        "upsidePlus1SdPct": _safe_float(existing.get("upsidePlus1SdPct")) if _safe_float(existing.get("upsidePlus1SdPct")) is not None else _band_upside(t_p1),
        "targetPlus2SdPrice": t_p2,
        "upsidePlus2SdPct": _safe_float(existing.get("upsidePlus2SdPct")) if _safe_float(existing.get("upsidePlus2SdPct")) is not None else _band_upside(t_p2),
        "regime": regime,
    }


def _fmt_csv_num(val: Any, decimals: int = 2) -> str:
    if not _is_finite_num(val):
        return ""
    return f"{float(val):.{decimals}f}"


def write_csv_artifact(snapshot_data: dict[str, Any], out_path: Path) -> Path:
    """Write ``global_market_valuation_latest.csv`` in UTF-8 with BOM."""
    bonds = snapshot_data.get("bonds") or {}
    us10y = _safe_float(snapshot_data.get("us10YYieldPct"))
    if us10y is None:
        us10y = _safe_float((bonds.get("US10Y") or {}).get("yieldPct"), 4.867) or 4.867

    indices = sorted(snapshot_data.get("indices") or [], key=lambda r: int(r.get("order", 999)))

    headers = [
        "序號",
        "指數代碼",
        "市場板塊",
        "指數名稱(繁中)",
        "指數名稱(英文)",
        "幣種",
        "最新點位/價格",
        "日漲跌幅(%)",
        "年初至今(%)",
        "遠期市盈率 Forward P/E",
        "滾動市盈率 Trailing P/E",
        "市淨率 P/B",
        "股息率 Div Yield(%)",
        "NTM EPS增長(%)",
        "Forward PEG",
        "10年均值 Forward P/E",
        "10年標準差 SD",
        "10年歷史分位數(%)",
        "Z-Score",
        "估值區間定位",
        "當地10Y國債利率(%)",
        "當地股權風險溢價 ERP(%)",
        "美債10Y基準 ERP(%)",
        "均值回歸目標價",
        "均值回歸空間(%)",
        "口徑基準日期",
        "主要數據來源",
        "即時報價來源",
    ]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for rec in indices:
            cal = rec.get("calibration") or {}
            hist = rec.get("history10Y") or {}
            live = _ensure_live_metrics(rec, bonds, us10y)
            writer.writerow([
                rec.get("order", ""),
                rec.get("id", ""),
                rec.get("regionLabel", ""),
                rec.get("nameZh", ""),
                rec.get("nameEn", ""),
                rec.get("currency", ""),
                _fmt_csv_num(live["price"], 2),
                _fmt_csv_num(live["changePct"], 2),
                _fmt_csv_num(cal.get("ytdChangePct"), 1),
                _fmt_csv_num(live["forwardPe"], 2),
                _fmt_csv_num(live["trailingPe"], 2),
                _fmt_csv_num(live["pb"], 2),
                _fmt_csv_num(live["dividendYieldPct"], 2),
                _fmt_csv_num(cal.get("ntmEpsGrowthPct"), 1),
                _fmt_csv_num(live["forwardPeg"], 2),
                _fmt_csv_num(hist.get("meanForwardPe"), 2),
                _fmt_csv_num(hist.get("sdForwardPe"), 2),
                _fmt_csv_num(live["percentile10Y"], 1),
                _fmt_csv_num(live["zScore"], 2),
                (live.get("regime") or {}).get("label", ""),
                _fmt_csv_num(live["local10YYieldPct"], 3),
                _fmt_csv_num(live["erpLocalPct"], 2),
                _fmt_csv_num(live["erpUsPct"], 2),
                _fmt_csv_num(live["targetMeanPrice"], 2),
                _fmt_csv_num(live["meanReversionUpsidePct"], 1),
                cal.get("asOfDate", ""),
                cal.get("primarySource", ""),
                live.get("quoteSource", ""),
            ])
    return out_path


# ---------------------------------------------------------------------------
# Pure Stdlib ECMA-376 OpenXML (.xlsx) Builder
# ---------------------------------------------------------------------------

# Style index constants matching _build_styles_xml()
XF_DEFAULT = 0
XF_HEADER = 1
XF_TEXT_LEFT_EVEN = 2
XF_TEXT_LEFT_ODD = 3
XF_TEXT_CENTER_EVEN = 4
XF_TEXT_CENTER_ODD = 5
XF_TEXT_WRAP_EVEN = 6
XF_TEXT_WRAP_ODD = 7
XF_INT_EVEN = 8
XF_INT_ODD = 9
XF_DEC2_EVEN = 10
XF_DEC2_ODD = 11
XF_PRICE_EVEN = 12
XF_PRICE_ODD = 13
XF_PCT1_EVEN = 14
XF_PCT1_ODD = 15
XF_SIGNED_PCT1_EVEN = 16
XF_SIGNED_PCT1_ODD = 17
XF_PCT2_EVEN = 18
XF_PCT2_ODD = 19
XF_SIGNED_PCT2_EVEN = 20
XF_SIGNED_PCT2_ODD = 21
XF_SIGNED_DEC2_EVEN = 22
XF_SIGNED_DEC2_ODD = 23
XF_BOLD_LEFT_EVEN = 24
XF_BOLD_LEFT_ODD = 25
XF_SUBHEADER = 26


def _style_for(base_kind: str, is_odd_row: bool) -> int:
    pairs = {
        "text_left": (XF_TEXT_LEFT_EVEN, XF_TEXT_LEFT_ODD),
        "text_center": (XF_TEXT_CENTER_EVEN, XF_TEXT_CENTER_ODD),
        "text_wrap": (XF_TEXT_WRAP_EVEN, XF_TEXT_WRAP_ODD),
        "bold_left": (XF_BOLD_LEFT_EVEN, XF_BOLD_LEFT_ODD),
        "int": (XF_INT_EVEN, XF_INT_ODD),
        "dec2": (XF_DEC2_EVEN, XF_DEC2_ODD),
        "price": (XF_PRICE_EVEN, XF_PRICE_ODD),
        "pct1": (XF_PCT1_EVEN, XF_PCT1_ODD),
        "signed_pct1": (XF_SIGNED_PCT1_EVEN, XF_SIGNED_PCT1_ODD),
        "pct2": (XF_PCT2_EVEN, XF_PCT2_ODD),
        "signed_pct2": (XF_SIGNED_PCT2_EVEN, XF_SIGNED_PCT2_ODD),
        "signed_dec2": (XF_SIGNED_DEC2_EVEN, XF_SIGNED_DEC2_ODD),
    }
    even_xf, odd_xf = pairs[base_kind]
    return odd_xf if is_odd_row else even_xf


def _str_cell(ref: str, text: Any, style_idx: int) -> str:
    cleaned = _clean_xml_text(text)
    return f'<c r="{ref}" s="{style_idx}" t="inlineStr"><is><t xml:space="preserve">{cleaned}</t></is></c>'


def _num_cell(ref: str, value: Any, style_idx: int) -> str:
    if not _is_finite_num(value):
        return f'<c r="{ref}" s="{style_idx}"/>'
    num = float(value)
    if num == 0.0:
        num = 0.0  # avoid -0.0
    if num.is_integer() and abs(num) < 1e15:
        formatted = str(int(num))
    else:
        formatted = f"{num:.8f}".rstrip("0").rstrip(".")
        if formatted in ("", "-0"):
            formatted = "0"
    return f'<c r="{ref}" s="{style_idx}"><v>{formatted}</v></c>'


def _build_sheet_xml(
    col_widths: list[float],
    headers: list[str],
    rows: list[list[tuple[str, Any, str]]],
    header_height: float = 34.0,
    row_height: float = 21.0,
) -> str:
    """Build a single worksheet XML with frozen row 1, navy header, and zebra styling.

    Each cell tuple in ``rows`` is ``(cell_type, value, style_kind)`` where:
    - ``cell_type`` is ``"s"`` (inline string) or ``"n"`` (number)
    - ``style_kind`` is a key in ``_style_for`` (or ``"subheader"``).
    """
    num_cols = len(col_widths)
    total_rows = 1 + len(rows)
    dim_ref = f"A1:{_col_letter(num_cols)}{total_rows}"

    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        f'<dimension ref="{dim_ref}"/>',
        "<sheetViews>",
        '<sheetView workbookViewId="0">',
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>',
        '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>',
        "</sheetView>",
        "</sheetViews>",
        f'<sheetFormatPr defaultRowHeight="{row_height:g}"/>',
        "<cols>",
    ]

    for idx, width in enumerate(col_widths, start=1):
        parts.append(f'<col min="{idx}" max="{idx}" width="{width:g}" customWidth="1"/>')
    parts.append("</cols>")
    parts.append("<sheetData>")

    # Row 1: Frozen Navy Header
    parts.append(f'<row r="1" ht="{header_height:g}" customHeight="1">')
    for c_idx, title in enumerate(headers, start=1):
        ref = f"{_col_letter(c_idx)}1"
        parts.append(_str_cell(ref, title, XF_HEADER))
    parts.append("</row>")

    # Row 2+: Data Rows
    for r_offset, row_cells in enumerate(rows):
        r_num = 2 + r_offset
        is_odd_row = (r_offset % 2 == 1)
        is_wrap_row = any(sk == "text_wrap" for _, _, sk in row_cells)
        ht_attr = ' ht="34" customHeight="1"' if is_wrap_row else ""
        parts.append(f'<row r="{r_num}"{ht_attr}>')
        for c_idx, (ctype, val, skind) in enumerate(row_cells, start=1):
            ref = f"{_col_letter(c_idx)}{r_num}"
            xf = XF_SUBHEADER if skind == "subheader" else _style_for(skind, is_odd_row)
            if ctype == "n":
                parts.append(_num_cell(ref, val, xf))
            else:
                parts.append(_str_cell(ref, val, xf))
        parts.append("</row>")

    parts.append("</sheetData>")
    parts.append('<pageMargins left="0.5" right="0.5" top="0.7" bottom="0.7" header="0.3" footer="0.3"/>')
    parts.append("</worksheet>")
    return "".join(parts)


def _build_content_types_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet4.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )


def _build_root_rels_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )


def _build_workbook_xml(sheet_names: list[str]) -> str:
    sheets_xml = "".join(
        f'<sheet name="{_clean_xml_text(name)}" sheetId="{idx}" r:id="rId{idx}"/>'
        for idx, name in enumerate(sheet_names, start=1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="24000" windowHeight="14000"/></bookViews>'
        f"<sheets>{sheets_xml}</sheets>"
        "</workbook>"
    )


def _build_workbook_rels_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet4.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )


def _build_styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="8">'
        '<numFmt numFmtId="164" formatCode="0.00"/>'
        '<numFmt numFmtId="165" formatCode="0.0&quot;%&quot;"/>'
        '<numFmt numFmtId="166" formatCode="#,##0.00"/>'
        '<numFmt numFmtId="167" formatCode="+0.0&quot;%&quot;;-0.0&quot;%&quot;;0.0&quot;%&quot;"/>'
        '<numFmt numFmtId="168" formatCode="0.00&quot;%&quot;"/>'
        '<numFmt numFmtId="169" formatCode="+0.00&quot;%&quot;;-0.00&quot;%&quot;;0.00&quot;%&quot;"/>'
        '<numFmt numFmtId="170" formatCode="+0.00;-0.00;0.00"/>'
        '<numFmt numFmtId="171" formatCode="#,##0"/>'
        "</numFmts>"
        '<fonts count="3">'
        '<font><sz val="10"/><color rgb="FF0F172A"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF0F2942"/><name val="Arial"/></font>'
        "</fonts>"
        '<fills count="6">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF0F2942"/><bgColor rgb="FF0F2942"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/><bgColor rgb="FFFFFFFF"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/><bgColor rgb="FFF8FAFC"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE2E8F0"/><bgColor rgb="FFE2E8F0"/></patternFill></fill>'
        "</fills>"
        '<borders count="3">'
        "<border><left/><right/><top/><bottom/><diagonal/></border>"
        '<border>'
        '<left style="thin"><color rgb="FFE2E8F0"/></left>'
        '<right style="thin"><color rgb="FFE2E8F0"/></right>'
        '<top style="thin"><color rgb="FFE2E8F0"/></top>'
        '<bottom style="thin"><color rgb="FFE2E8F0"/></bottom>'
        "<diagonal/>"
        "</border>"
        '<border>'
        '<left style="thin"><color rgb="FF0F2942"/></left>'
        '<right style="thin"><color rgb="FF0F2942"/></right>'
        '<top style="thin"><color rgb="FF0F2942"/></top>'
        '<bottom style="thin"><color rgb="FF0F2942"/></bottom>'
        "<diagonal/>"
        "</border>"
        "</borders>"
        '<cellStyleXfs count="1">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        "</cellStyleXfs>"
        '<cellXfs count="27">'
        # 0: XF_DEFAULT
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        # 1: XF_HEADER
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="2" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        # 2-3: XF_TEXT_LEFT_EVEN / ODD
        '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
        # 4-5: XF_TEXT_CENTER_EVEN / ODD
        '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        # 6-7: XF_TEXT_WRAP_EVEN / ODD
        '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        # 8-9: XF_INT_EVEN / ODD
        '<xf numFmtId="171" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="171" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        # 10-11: XF_DEC2_EVEN / ODD (0.00)
        '<xf numFmtId="164" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="164" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 12-13: XF_PRICE_EVEN / ODD (#,##0.00)
        '<xf numFmtId="166" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="166" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 14-15: XF_PCT1_EVEN / ODD (0.0"%")
        '<xf numFmtId="165" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="165" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 16-17: XF_SIGNED_PCT1_EVEN / ODD (+0.0"%";-0.0"%";0.0"%")
        '<xf numFmtId="167" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="167" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 18-19: XF_PCT2_EVEN / ODD (0.00"%")
        '<xf numFmtId="168" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="168" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 20-21: XF_SIGNED_PCT2_EVEN / ODD (+0.00"%";-0.00"%";0.00"%")
        '<xf numFmtId="169" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="169" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 22-23: XF_SIGNED_DEC2_EVEN / ODD (+0.00;-0.00;0.00)
        '<xf numFmtId="170" fontId="0" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="170" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        # 24-25: XF_BOLD_LEFT_EVEN / ODD
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
        # 26: XF_SUBHEADER
        '<xf numFmtId="0" fontId="2" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _build_sheet1_live_overview(
    indices: list[dict[str, Any]],
    bonds: dict[str, Any],
    us10y: float,
) -> str:
    headers = [
        "序號",
        "代碼",
        "市場板塊",
        "指數名稱",
        "英文名稱",
        "幣種",
        "最新點位/價格",
        "日漲跌幅",
        "YTD 漲跌幅",
        "Forward P/E",
        "Trailing P/E",
        "P/B",
        "股息率",
        "NTM EPS增長",
        "Forward PEG",
        "10Y 均值 P/E",
        "10Y 標準差",
        "10Y 分位數",
        "Z-Score",
        "估值區間定位",
        "當地10Y債息",
        "當地基準 ERP",
        "美債10Y基準 ERP",
        "10Y均值目標價",
        "均值回歸空間",
        "口徑基準日",
        "主要數據來源",
    ]
    col_widths = [
        7, 11, 13, 24, 28, 8, 15, 11, 12, 13, 13, 9, 10, 13, 12, 13, 12, 12, 10, 20, 13, 14, 15, 15, 13, 13, 38
    ]
    rows: list[list[tuple[str, Any, str]]] = []
    for rec in indices:
        cal = rec.get("calibration") or {}
        hist = rec.get("history10Y") or {}
        live = _ensure_live_metrics(rec, bonds, us10y)
        rows.append([
            ("n", rec.get("order"), "int"),
            ("s", rec.get("id", ""), "text_center"),
            ("s", rec.get("regionLabel", ""), "text_center"),
            ("s", rec.get("nameZh", ""), "bold_left"),
            ("s", rec.get("nameEn", ""), "text_left"),
            ("s", rec.get("currency", ""), "text_center"),
            ("n", live["price"], "price"),
            ("n", live["changePct"], "signed_pct2"),
            ("n", _safe_float(cal.get("ytdChangePct")), "signed_pct1"),
            ("n", live["forwardPe"], "dec2"),
            ("n", live["trailingPe"], "dec2"),
            ("n", live["pb"], "dec2"),
            ("n", live["dividendYieldPct"], "pct2"),
            ("n", _safe_float(cal.get("ntmEpsGrowthPct")), "signed_pct1"),
            ("n", live["forwardPeg"], "dec2"),
            ("n", _safe_float(hist.get("meanForwardPe")), "dec2"),
            ("n", _safe_float(hist.get("sdForwardPe")), "dec2"),
            ("n", live["percentile10Y"], "pct1"),
            ("n", live["zScore"], "signed_dec2"),
            ("s", (live.get("regime") or {}).get("label", ""), "text_center"),
            ("n", live["local10YYieldPct"], "pct2"),
            ("n", live["erpLocalPct"], "signed_pct2"),
            ("n", live["erpUsPct"], "signed_pct2"),
            ("n", live["targetMeanPrice"], "price"),
            ("n", live["meanReversionUpsidePct"], "signed_pct1"),
            ("s", cal.get("asOfDate", ""), "text_center"),
            ("s", cal.get("primarySource", ""), "text_left"),
        ])
    return _build_sheet_xml(col_widths, headers, rows)


def _build_sheet2_channel_reversion(
    indices: list[dict[str, Any]],
    bonds: dict[str, Any],
    us10y: float,
) -> str:
    headers = [
        "代碼",
        "指數名稱",
        "幣種",
        "最新點位/價格",
        "即時 Fwd P/E",
        "Z-Score",
        "10Y 最低 P/E",
        "10Y 最高 P/E",
        "-2SD P/E",
        "-2SD 目標價",
        "-2SD 空間",
        "-1SD P/E",
        "-1SD 目標價",
        "-1SD 空間",
        "10Y Mean P/E",
        "10Y Mean 目標價",
        "10Y Mean 空間",
        "+1SD P/E",
        "+1SD 目標價",
        "+1SD 空間",
        "+2SD P/E",
        "+2SD 目標價",
        "+2SD 空間",
    ]
    col_widths = [
        11, 24, 8, 15, 13, 10, 12, 12,
        11, 15, 12, 11, 15, 12, 13, 16, 14, 11, 15, 12, 11, 15, 12,
    ]
    rows: list[list[tuple[str, Any, str]]] = []
    for rec in indices:
        hist = rec.get("history10Y") or {}
        live = _ensure_live_metrics(rec, bonds, us10y)
        mean_pe = _safe_float(hist.get("meanForwardPe"), live["forwardPe"]) or live["forwardPe"]
        sd_pe = _safe_float(hist.get("sdForwardPe"), 1.0) or 1.0

        pe_m2 = max(0.5, mean_pe - 2.0 * sd_pe)
        pe_m1 = max(0.5, mean_pe - 1.0 * sd_pe)
        pe_p1 = mean_pe + 1.0 * sd_pe
        pe_p2 = mean_pe + 2.0 * sd_pe

        rows.append([
            ("s", rec.get("id", ""), "text_center"),
            ("s", rec.get("nameZh", ""), "bold_left"),
            ("s", rec.get("currency", ""), "text_center"),
            ("n", live["price"], "price"),
            ("n", live["forwardPe"], "dec2"),
            ("n", live["zScore"], "signed_dec2"),
            ("n", _safe_float(hist.get("minForwardPe")), "dec2"),
            ("n", _safe_float(hist.get("maxForwardPe")), "dec2"),
            ("n", pe_m2, "dec2"),
            ("n", live["targetMinus2SdPrice"], "price"),
            ("n", live["upsideMinus2SdPct"], "signed_pct1"),
            ("n", pe_m1, "dec2"),
            ("n", live["targetMinus1SdPrice"], "price"),
            ("n", live["upsideMinus1SdPct"], "signed_pct1"),
            ("n", mean_pe, "dec2"),
            ("n", live["targetMeanPrice"], "price"),
            ("n", live["meanReversionUpsidePct"], "signed_pct1"),
            ("n", pe_p1, "dec2"),
            ("n", live["targetPlus1SdPrice"], "price"),
            ("n", live["upsidePlus1SdPct"], "signed_pct1"),
            ("n", pe_p2, "dec2"),
            ("n", live["targetPlus2SdPrice"], "price"),
            ("n", live["upsidePlus2SdPct"], "signed_pct1"),
        ])
    return _build_sheet_xml(col_widths, headers, rows)


def _build_sheet3_history_series(
    indices: list[dict[str, Any]],
    bonds: dict[str, Any],
    us10y: float,
) -> str:
    all_dates_set: set[str] = set()
    for rec in indices:
        for pt in (rec.get("history10Y") or {}).get("series") or []:
            d = pt.get("date")
            if d:
                all_dates_set.add(str(d))
    all_dates = sorted(all_dates_set)
    if not all_dates:
        all_dates = ["2016-12", "2026-12"]

    headers = ["代碼", "指數名稱", "市場板塊", "統計區間", "10Y均值", "10Y標準差", "即時Fwd P/E"] + all_dates
    col_widths = [11, 24, 13, 15, 11, 11, 13] + [10.0] * len(all_dates)

    rows: list[list[tuple[str, Any, str]]] = []
    for rec in indices:
        hist = rec.get("history10Y") or {}
        live = _ensure_live_metrics(rec, bonds, us10y)
        series_map = {
            str(pt.get("date")): _safe_float(pt.get("fwdPe"))
            for pt in (hist.get("series") or [])
            if pt.get("date")
        }
        row: list[tuple[str, Any, str]] = [
            ("s", rec.get("id", ""), "text_center"),
            ("s", rec.get("nameZh", ""), "bold_left"),
            ("s", rec.get("regionLabel", ""), "text_center"),
            ("s", hist.get("period", "2016Q4–2026Q4"), "text_center"),
            ("n", _safe_float(hist.get("meanForwardPe")), "dec2"),
            ("n", _safe_float(hist.get("sdForwardPe")), "dec2"),
            ("n", live["forwardPe"], "dec2"),
        ]
        for dt in all_dates:
            row.append(("n", series_map.get(dt), "dec2"))
        rows.append(row)
    return _build_sheet_xml(col_widths, headers, rows)


def _build_sheet4_methodology(
    snapshot_data: dict[str, Any],
    indices: list[dict[str, Any]],
    bonds: dict[str, Any],
    us10y: float,
) -> str:
    headers = [
        "類別 / 代碼",
        "項目 / 指數名稱",
        "報價代碼 (CNBC / QT / Yahoo)",
        "無風險利率基準 & 代碼",
        "基準 / 即時債息",
        "校準日期 & 來源",
        "口徑與方法論說明",
    ]
    col_widths = [14, 24, 34, 26, 16, 30, 68]

    updated_utc = snapshot_data.get("updatedAtUtc") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hkt_tz = timezone(timedelta(hours=8))
    updated_hkt = snapshot_data.get("updatedAtHkt") or datetime.now(hkt_tz).strftime("%Y-%m-%d %H:%M:%S HKT")

    rows: list[list[tuple[str, Any, str]]] = [
        [
            ("s", "META", "text_center"),
            ("s", "快照更新時間 (HKT / UTC)", "bold_left"),
            ("s", updated_hkt, "text_left"),
            ("s", updated_utc, "text_center"),
            ("n", us10y, "pct2"),
            ("s", "美債 10Y (US10Y)", "text_center"),
            ("s", "所有即時指標於 GitHub Actions 定時及前端瀏覽器 CORS 自動重算。", "text_wrap"),
        ],
        [
            ("s", "FORMULA", "text_center"),
            ("s", "即時 Forward P/E & 隱含 EPS", "bold_left"),
            ("s", "Forward P/E = Live Price / Implied Fwd EPS", "text_left"),
            ("s", "Trailing P/E / P/B / Div Yield 同理按隱含每股基礎重算", "text_left"),
            ("s", "—", "text_center"),
            ("s", "WSJ + 機構研究基準", "text_center"),
            ("s", "美股標普500/納指100/道指/羅素2000 每日由 WSJ P/E & Yields 實時自動校準；其餘市場以機構基準隱含 EPS/BVPS/DPS 連動即時指數點位。", "text_wrap"),
        ],
        [
            ("s", "FORMULA", "text_center"),
            ("s", "10年歷史分位與 Z-Score", "bold_left"),
            ("s", "Z = (Fwd P/E - 10Y Mean) / 10Y SD", "text_left"),
            ("s", "Percentile = NormalCDF(Z) × 100%", "text_left"),
            ("s", "±1SD / ±2SD", "text_center"),
            ("s", "2016Q4–2026Q4", "text_center"),
            ("s", "分位數採標準常態分佈函數 math.erf(z / √2) 計算，確保 Z=0→50.0%、Z=-1→15.9%、Z=+1→84.1%、Z=-2→2.3%、Z=+2→97.7%，與通道圖完全對齊。", "text_wrap"),
        ],
        [
            ("s", "FORMULA", "text_center"),
            ("s", "股權風險溢價 (ERP) 雙基準", "bold_left"),
            ("s", "ERP = (100 / Fwd P/E) - 10Y Bond Yield", "text_left"),
            ("s", "當地 10Y 國債 vs 美國 10Y 國債", "text_left"),
            ("n", us10y, "pct2"),
            ("s", "CNBC Sovereign Bonds", "text_center"),
            ("s", "同時計算當地10Y國債 ERP 與美債10Y基準 ERP。注意：台灣10Y公債與新加坡10Y SGS 採核實基準利率（CNBC 無 TW10Y-TW 報價，SG10Y-SG 為債券價格指數而非殖利率，故嚴格跳過）。", "text_wrap"),
        ],
        [
            ("s", "FORMULA", "text_center"),
            ("s", "均值回歸目標價與空間", "bold_left"),
            ("s", "Target(k) = (Mean + k×SD) × Implied Fwd EPS", "text_left"),
            ("s", "Upside = (Target / Live Price - 1) × 100%", "text_left"),
            ("s", "k ∈ {-2,-1,0,1,2}", "text_center"),
            ("s", "均值回歸模型", "text_center"),
            ("s", "假設未來12個月預期每股盈利 (NTM EPS) 維持當前基準，指數估值回歸至10年歷史均值或 ±1SD / ±2SD 倍數時的理論指數點位與潛在回報空間。", "text_wrap"),
        ],
        [
            ("s", "INDEX", "subheader"),
            ("s", "以下為 27 大指數報價代碼、對應國債與來源口徑明細", "subheader"),
            ("s", "CNBC / QT / Yahoo / ETF Proxy", "subheader"),
            ("s", "當地 10Y 國債映射", "subheader"),
            ("s", "即時/基準債息 (%)", "subheader"),
            ("s", "校準日 & 主要機構來源", "subheader"),
            ("s", "個別指數口徑補充說明", "subheader"),
        ],
    ]

    for rec in indices:
        qs = rec.get("quoteSpec") or {}
        bs = rec.get("bondSpec") or {}
        cal = rec.get("calibration") or {}
        live = _ensure_live_metrics(rec, bonds, us10y)

        quote_desc = (
            f"CNBC:{qs.get('cnbc') or '—'} | QT:{qs.get('qt') or '—'} | "
            f"YH:{qs.get('yahoo') or '—'} (Proxy:{qs.get('etfProxy') or '—'})"
        )
        bond_desc = f"{bs.get('labelZh', '')} [{bs.get('cnbcYieldSym') or 'Fixed Baseline'}]"
        cal_desc = f"{cal.get('asOfDate', '')} | {cal.get('primarySource', '')}"
        rows.append([
            ("s", rec.get("id", ""), "text_center"),
            ("s", f"{rec.get('nameZh', '')} ({rec.get('nameEn', '')})", "bold_left"),
            ("s", quote_desc, "text_left"),
            ("s", bond_desc, "text_left"),
            ("n", live["local10YYieldPct"], "pct2"),
            ("s", cal_desc, "text_wrap"),
            ("s", cal.get("methodologyNote", ""), "text_wrap"),
        ])

    return _build_sheet_xml(col_widths, headers, rows)


def write_xlsx_artifact(snapshot_data: dict[str, Any], out_path: Path) -> Path:
    """Write 4-sheet OpenXML workbook ``全球股市27大指數估值總表_ForwardPE_ERP.xlsx``."""
    bonds = snapshot_data.get("bonds") or {}
    us10y = _safe_float(snapshot_data.get("us10YYieldPct"))
    if us10y is None:
        us10y = _safe_float((bonds.get("US10Y") or {}).get("yieldPct"), 4.867) or 4.867

    indices = sorted(snapshot_data.get("indices") or [], key=lambda r: int(r.get("order", 999)))

    sheet_names = [
        "全球27指數即時估值總表",
        "10年歷史估值通道與均值回歸",
        "10年歷史Forward_PE序列",
        "數據來源與口徑說明",
    ]

    files: list[tuple[str, str]] = [
        ("[Content_Types].xml", _build_content_types_xml()),
        ("_rels/.rels", _build_root_rels_xml()),
        ("xl/workbook.xml", _build_workbook_xml(sheet_names)),
        ("xl/_rels/workbook.xml.rels", _build_workbook_rels_xml()),
        ("xl/styles.xml", _build_styles_xml()),
        ("xl/worksheets/sheet1.xml", _build_sheet1_live_overview(indices, bonds, us10y)),
        ("xl/worksheets/sheet2.xml", _build_sheet2_channel_reversion(indices, bonds, us10y)),
        ("xl/worksheets/sheet3.xml", _build_sheet3_history_series(indices, bonds, us10y)),
        ("xl/worksheets/sheet4.xml", _build_sheet4_methodology(snapshot_data, indices, bonds, us10y)),
    ]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    now_tuple = datetime.now(timezone.utc).timetuple()[:6]
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in files:
            info = zipfile.ZipInfo(filename=arcname, date_time=now_tuple)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, content.encode("utf-8"))
    return out_path


def generate_artifacts(
    snapshot_data: dict[str, Any],
    out_dir: Path | str = DEFAULT_OUT_DIR,
) -> tuple[Path, Path]:
    """Generate both CSV and OpenXML Excel artifacts into ``out_dir``."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    csv_path = write_csv_artifact(snapshot_data, target_dir / CSV_FILENAME)
    xlsx_path = write_xlsx_artifact(snapshot_data, target_dir / XLSX_FILENAME)
    return csv_path, xlsx_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate global market valuation CSV & Excel workbook.")
    parser.add_argument("--input", type=Path, default=DEFAULT_SNAPSHOT_PATH, help="Path to valuation-snapshot.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for models")
    args = parser.parse_args()

    if not args.input.exists():
        print(f"[warn] Snapshot file not found: {args.input}; skipping Excel/CSV generation.")
        return

    snapshot_data = json.loads(args.input.read_text(encoding="utf-8"))
    csv_path, xlsx_path = generate_artifacts(snapshot_data, args.out_dir)
    print(f"[ok] Generated {csv_path} and {xlsx_path}")


if __name__ == "__main__":
    main()
