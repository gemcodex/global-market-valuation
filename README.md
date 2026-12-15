# 全球股市 27 大指數即時估值總控台 (Global Market Valuation)

- **線上互動總控台（GitHub Pages）**：<https://gemcodex.github.io/global-market-valuation/>
- **跨板塊股票模型與即時估值總庫**：<https://gemcodex.github.io/stock-research-models/>
- **石油與天然氣研究模型**：<https://gemcodex.github.io/oil-research/>
- **港股回購監察 App & PWA**：<https://gemcodex.github.io/hkex-buyback-monitor/>
- **方法論與 27 指數全口徑報告**：[`VALUATION_METHODOLOGY_REPORT.md`](./VALUATION_METHODOLOGY_REPORT.md)
- **即時 4 分頁 Excel 底稿**：[`全球股市27大指數估值總表_ForwardPE_ERP.xlsx`](./models/%E5%85%A8%E7%90%83%E8%82%A1%E5%B8%8227%E5%A4%A7%E6%8C%87%E6%95%B8%E4%BC%B0%E5%80%BC%E7%B8%BD%E8%A1%A8_ForwardPE_ERP.xlsx) ｜ **CSV**：[`global_market_valuation_latest.csv`](./models/global_market_valuation_latest.csv)

---

## 一、核心覆蓋範圍：5 大板塊 × 27 大全球主要股市指數

| 市場板塊 | 指數數量 | 涵蓋指數與追蹤代碼 |
| :--- | :---: | :--- |
| **全球綜合 (`GLOBAL`)** | 3 | `ACWI` (MSCI ACWI)、`WORLD` (MSCI World)、`EM` (MSCI 新興市場) |
| **美股市場 (`US`)** | 6 | `SPX` (S&P 500)、`SPXEW` (標普 500 等權重)、`NDX` (Nasdaq 100)、`DJI` (道瓊斯)、`RUT` (Russell 2000)、`SOX` (費城半導體) |
| **中港市場 (`HK_CN`)** | 6 | `HSI` (恒生指數)、`HSTECH` (恒生科技)、`HSCEI` (恒生國企)、`CSI300` (滬深 300)、`SSE` (上證綜指)、`MSCICN` (MSCI 中國) |
| **亞太市場 (`APAC`)** | 7 | `N225` (日經 225)、`TOPIX` (東證)、`TAIEX` (台灣加權)、`KOSPI` (韓國綜合)、`NIFTY50` (印度 Nifty 50)、`ASX200` (澳洲 ASX 200)、`STI` (新加坡海峽時報) |
| **歐洲與拉美 (`EU_LATAM`)** | 5 | `STOXX600` (歐洲 STOXX 600)、`DAX` (德國 DAX 40)、`FTSE100` (英國富時 100)、`CAC40` (法國 CAC 40)、`IBOV` (巴西 Bovespa) |

---

## 二、四大互動估值模組與雙層零密鑰即時架構

1. **① 10 年歷史估值通道溫度計總覽**：於 `-2SD` 至 `+2SD` 色帶上標註 `10Y Mean` 與實時動態點位，一眼識別極度低估 (`< -1SD`) 與高估警戒 (`> +1SD`) 市場。
2. **② 全指標篩選排序矩陣表**：整合即時 Forward P/E (NTM)、Trailing P/E、P/B、股息率、NTM EPS 增長率、Forward PEG、10 年常態分位 (%)、Z-Score 與均值回歸空間；手機 (`≤ 820px`) 自動切換零橫滾卡片視圖。
3. **③ 跨市場估值象限與 ERP 排行圖**：
   - `Forward P/E vs NTM EPS 預期增長率` 散點象限圖（內嵌 `PEG = 1.0x / 1.5x` 參考射線）。
   - `股權風險溢價 ERP (1/Forward PE − 10Y 國債)` 排行圖，支援一鍵切換 **「當地 10Y 國債基準」** 與 **「美債 10Y 統一基準」**。
4. **④ 單一指數深度試算抽屜 (`<dialog>`)**：點擊任一指數即呈現 10 年歷史 Forward P/E 走勢與 `±1SD / ±2SD` 通道圖、5 檔均值回歸點位表，以及 **「目標 Forward P/E × NTM EPS 盈利修正 (%)」** 雙滑桿實時試算器。
5. **雙層零付費 API Key 數據管線**：
   - **排程快取層**（[`scripts/update_valuation_snapshot.py`](./scripts/update_valuation_snapshot.py)）：透過 GitHub Actions 每 30 分鐘抓取 CNBC、騰訊財經、Yahoo Finance、WSJ P/E & Yields（`window.__STATE__`）與全球 10Y 國債利率，產出 `data/valuation-snapshot.json` 並以純 Python 3.12 標準庫 [`scripts/generate_excel_workbook.py`](./scripts/generate_excel_workbook.py) 生成 4 分頁 OpenXML `.xlsx` 與 `.csv`。
   - **瀏覽器即時層**（[`assets/live-valuation-engine.js`](./assets/live-valuation-engine.js)）：開啟頁面後每 60 秒直連 CNBC (`CORS: *`) 與騰訊財經重算盤中即時 Forward P/E、分位與 ERP。

---

## 三、選配：iPhone 私人密碼鎖部署（Vercel 3 分鐘設定）

本儲存庫內建與 `stock-research-models` 同款的伺服器端密碼鎖（[`middleware.js`](./middleware.js) + [`vercel.json`](./vercel.json)）與 iPhone PWA 圖示設定（[`manifest.json`](./manifest.json) / [`icon.svg`](./icon.svg)）：

1. 登入 [Vercel](https://vercel.com) 匯入 `gemcodex/global-market-valuation`。
2. 於 **Environment Variables** 新增 `ACCESS_PASSWORD`（必填）並按 **Deploy**。
3. 於 **iPhone Safari** 開啟產生的網址並點選 **「分享 → 加入主畫面」**，即可作為全螢幕獨立 App 使用（頁首支援「系統 / 淺色 / 深色」三段終端切換）。
