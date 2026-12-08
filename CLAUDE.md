# CLAUDE.md — sensor_dataset

人工智慧課期末作業的資料收集工具。學生：洪瑋甯（U11316022），台北市立大學資工系。
截止：2026/12/22 09:20。

## 專案在做什麼

Discord bot（SensorBot）監看 `#sensor-upload` 頻道。手機（iPhone + Physics Toolbox Sensor Suite，G-Force Meter）
錄完的 CSV 上傳到頻道後，bot 會：

1. 解析動作標記：`label=走路;placement=口袋`（iOS 捷徑）、`1`/`2`/`3`，或回覆舊訊息補標記
2. 給流水號 `S001`、`S002`…（取 mapping 中最大號 +1，刪除過的號碼不重複使用）
3. 原始檔原樣存成 `raw/S00N.csv`
4. 在 `mapping.csv` 新增一列
5. 從 `raw/` + `mapping.csv` 重建 `all.csv`

動作類別：`走路`、`腳踏車`、`大眾運輸`。

作業後續會用這份資料：LLM agent 做 0.25 秒窗格（50% overlap）的平均值與總和處理，
再用 CNN 比較原始資料 (a) 與處理後資料 (b) 的分類結果（70% 訓練 / 30% 測試）。

## 檔案結構

| 路徑 | 說明 | git |
|---|---|---|
| `bot.py` | Discord 層：收訊息、補處理離線期間的訊息、斜線指令 | ✅ |
| `ingest.py` | 核心邏輯（不依賴 Discord，可單獨測試） | ✅ |
| `requirements.txt` | `discord.py>=2.3` | ✅ |
| `使用說明.md` | 使用者操作說明 | ✅ |
| `CLAUDE.md` | 本檔 | ✅ |
| `prompt.md` | 我對 LLM agent 下過的指令紀錄（作業要附） | ✅ |
| `mapping.csv` | 編號 ↔ 動作對照表（bot 自動維護） | ✅ |
| `raw/` | 原始 CSV（bot 自動寫入） | ✅ |
| `all.csv` | 合併資料，可重建 | ❌ |
| `state.json` | bot 最後處理到的訊息 ID | ❌ |
| `.env` | `DISCORD_TOKEN`、`CHANNEL_ID`（機密） | ❌ |
| `.venv/` | Python 虛擬環境 | ❌ |

## 資料格式

原始 CSV（Physics Toolbox）：前 2 行是 `#` 開頭的說明，欄位 `time,gFx,gFy,gFz,gFTotal`，約 99 Hz，
檔名帶有開始時間，例如 `gForce_2026-11-25_15-03-05.csv`。

`mapping.csv` 欄位：
`id, label, placement, record_start, record_date, duration_s, n_rows, sample_rate_hz, max_gap_s, dup_timestamps, original_name, discord_msg_id, attachment_id, uploaded_at, status, note, warn_ignored`
（`status` 為 `ok` 或 `removed`；`note` 記錄品質提醒；`warn_ignored` 為 `yes` 表示已用 `/warning ignore` 確認過）

`all.csv` 欄位：`id, label, time, gFx, gFy, gFz, gFTotal`（只包含 `status=ok` 的資料）

## 常用指令

```bash
source .venv/bin/activate
caffeinate -i python bot.py          # 啟動 bot（執行期間 Mac 不休眠）
python -c "from ingest import Dataset; print(Dataset('.').rebuild_all())"   # 手動重建 all.csv
```

## 規則（重要）

### 絕對不要
- **不要讀取、印出、commit `.env`**，也不要把 Token 或 Webhook 網址（`discord.com/api/webhooks/...`）寫進任何檔案或輸出
- **不要執行 `git push`**，也不要建立新的 GitHub repo 或更改 remote。repo 已連到 GitHub（`origin`），push 由我自己執行
- **不要修改或刪除 `raw/` 裡的檔案**，它是唯一的原始資料
- **不要手動編輯 `mapping.csv` 或重新編號**。要改動作請用 Discord 指令 `/relabel`、`/remove`、`/restore`、`/warning ignore`
- 不要停止正在執行的 bot，除非我要求
- 不要手動建立 `state.json`（空檔案曾造成 bot 當掉）

### 修改程式時
- 編號、mapping、合併這類固定規則的工作必須用程式處理，不要交給 LLM 判斷
- 改 `ingest.py` 後，先用 `raw/` 裡的檔案在**暫存資料夾**測試（`Dataset('/tmp/test_ds')`），不要直接在真實資料上試
- 保持 Python 3.9+ 相容
- 修改後告訴我要不要重啟 bot

### Prompt 紀錄（作業要求）
- 老師要求用 LLM agent 處理資料，本專案的 agent 就是 Claude Code
- 2026-12-04～12-08 曾用 Hermes Agent，紀錄保留在 `prompt.md`（標「Hermes」的段落）與 `analysis/`，不要刪除。之後只用 Claude Code，新紀錄不再加 Hermes 段落
- 每次對話都要把我的指令**原文**加到 `prompt.md`：依日期分段，格式 `- HH:MM　原文`（台灣時間），包含「好」這類確認
- 重要的處理（例如跑了哪個程式、處理了哪些編號）在該指令下方用一行縮排簡短註記
- 不要改寫或刪除已記錄的內容

### Git
- commit 訊息用中文、簡短
- 每次 commit 前先執行 `git status`，確認沒有 `.env`、`state.json`、`all.csv`
- 日常資料 commit：`git add raw mapping.csv && git commit -m "新增資料 YYYY-MM-DD"`

## 資料品質標準

- 每段錄製至少 5 分鐘（`/status` 的日期數只計入滿 5 分鐘的錄製）
- 每個動作需要 9 個不同日期
- 斷點：相鄰兩筆間隔 > 0.5 秒會被標記；之後做窗格處理時，跨越斷點的窗格應丟棄
- 切分訓練/測試集時要以檔案（`id`）或日期為單位，不要以窗格為單位，避免 50% overlap 造成資料洩漏

## 回答方式

- 使用繁體中文
- 我不熟終端機操作，指令請一行一行給，並說明每一行在做什麼
