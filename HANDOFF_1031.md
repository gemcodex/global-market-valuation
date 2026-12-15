# HANDOFF_1031 — 全球股市 27 大核心指數即時估值網站 (`global-market-valuation`)

**STATUS**: COMPLETED (Local Build, Browser Verification & Cross-Links Ready; Pending GitHub Plugin Connect to Push)
**Repository**: `gemcodex/global-market-valuation` (`/home/antigravity/gemcodex/global-market-valuation`)
**Cross-link target**: `/home/antigravity/gemcodex/stock-research-models`

---

## 1. 已完成並通過驗證的檔案（切勿重寫）
- **PWA 與 Vercel 密碼鎖基礎架構**：
  - `manifest.json`, `icon.svg`, `middleware.js`, `vercel.json`, `package.json`, `.nojekyll`, `.gitignore`
- **Python 3.12 純標準庫數據管線與 GitHub Actions**：
  - `scripts/generate_excel_workbook.py`（無 `openpyxl` 依賴，純 OpenXML `.xlsx` 4 分頁 + UTF-8 BOM `.csv`）
  - `scripts/update_valuation_snapshot.py`（CNBC JSON + 騰訊 `qt.gtimg.cn` + Yahoo Chart + WSJ `window.__STATE__` 即時美股 Forward P/E 爬蟲）
  - `.github/workflows/update-valuation-snapshot.yml`
  - `.github/workflows/deploy-pages.yml`
- **指數估值數據分片與全市場產出 (27/27 完成)**：
  - `data/shards/us_global.json`（9 隻）、`data/shards/hk_cn.json`（6 隻）、`data/shards/apac.json`（7 隻）、`data/shards/eu_latam.json`（5 隻）
  - `data/valuation-snapshot.json`（已實測產出 27 隻指數即時估值快照）
  - `models/全球股市27大指數估值總表_ForwardPE_ERP.xlsx`（4 分頁 OpenXML 實測生成，HTTP 200 下載實測通過）與 `models/global_market_valuation_latest.csv`（28 列 UTF-8 BOM）
- **前端介面與即時引擎**：
  - `assets/valuation-ui.css`、`assets/live-valuation-engine.js`、`index.html`、`assets/dashboard-app.js`
- **文件與跨庫雙向導流**：
  - `README.md`、`VALUATION_METHODOLOGY_REPORT.md`
  - `stock-research-models/index.html`、`stock-research-models/README.md`（已本地提交，待 GitHub 授權後推送）

---

## 2. 待完成項目清單（依序檢核）
- [x] **Stage 2 — 補齊剩餘 12 隻指數分片與快照生成**（已完成 27/27 並通過實測）
- [x] **Stage 3 — 前端完整互動介面**（四大模組、淺深主題切換、即時刷價與 CSV 匯出已完成）
- [x] **Stage 4 — 文件與雙向導流**（已完成）
- [x] **Stage 5 — 瀏覽器測試與本地預覽**：
  - 桌面 `1440x900` 與手機 `390x844` 全量驗證通過（零控制台錯誤、零橫滾、CNBC + 騰訊即時報價直連成功、27 列矩陣表、27 個散點與 ERP 長條圖、雙基準切換、深淺模式切換、`HSI` 單一指數 `<dialog>` 與雙滑桿試算、Excel & CSV 下載全部實測通過）
- [ ] **GitHub 遠端建立與推送**（待使用者連接 GitHub 外掛後執行 `create_github_repository` 及 `git push` 兩個儲存庫並開啟 GitHub Pages）

---

## 3. 關鍵技術規範與避坑紀錄
1. **CNBC 10Y 國債殖利率陷阱**：`SG10Y-SG` 回傳 `0.57`（價格指數，非利率）、`TW10Y-TW` 回傳 `None`。因此 `TAIEX` 與 `STI` 的 `bondSpec.cnbcYieldSym` **必須保持 `null`** 並採用核實基準利率；其餘 11 國債使用 CNBC 即時殖利率（`US10Y`, `DE10Y-DE`, `JP10Y-JP`, `GB10Y-GB`, `FR10Y-FR`, `CN10Y-CN`, `HK10Y-HK`, `IN10Y-IN`, `AU10Y-AU`, `KR10Y-KR`, `BR10Y-BR`）。
2. **無 `openpyxl`**：維持純標準庫 OpenXML 生成器。
3. **TOPIX 報價**：使用 CNBC `.TOPX` 為主（Yahoo `^TOPX` 可能缺值）。
4. **常態分佈分位數對齊**：`percentile10Y = 0.5 * (1 + erf(zScore / sqrt(2))) * 100`，確保 `-1SD = 15.9%`、`Mean = 50.0%`、`+1SD = 84.1%` 與通道圖嚴格一致。
