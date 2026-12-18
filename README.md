# 用手機加速度計辨識移動方式（G-Sensor × CNN）

> 人工智慧概論 期末作業｜台北市立大學 資訊科學系｜洪瑋甯（U11316022）

用 iPhone 的三軸加速度計收集 **走路／腳踏車／大眾運輸** 三種移動方式的資料，交由 LLM agent（Claude Code）撰寫程式完成資料清理與 0.25 秒窗格處理，再用 1D CNN 比較 **原始資料 (a)** 與 **處理後資料 (b)** 的分類效果。

![三類動作的 gFTotal 波形](analysis/figures/waveform.png)

## 重點結果

| 設定（20 組隨機測試日期平均） | (a) 原始資料 | (b) 處理後資料 |
|---|---|---|
| 不處理手機方向 | 91.70% | 91.95% |
| 去除手機方向 | 95.74% | 96.84% |
| 旋轉增強 ±30° | 95.86% | 96.45% |
| 旋轉增強 ±180° | 96.20% | 94.98% |

- **手機擺放方向**是影響準確率最大的因素：Dropout、L1/L2、Early Stopping 都沒有改善，只有去除方向或旋轉增強有效。
- **(a) 與 (b) 準確率相近**，但 (b) 每個片段只有 (a) 約 1/6 的數值量。

## 流程

```
iPhone 錄製 → iOS 捷徑 → Discord → SensorBot 自動編號 → raw/ + mapping.csv
      → clean_gaps.py（資料清理，產生 (a)）
      → process.py（0.25 秒窗格、50% overlap，產生 (b)）
      → CNN 實驗（依日期切 70% 訓練／30% 測試）
```

## 資料

| 動作 | 合格錄製 | 不同日期 |
|---|---|---|
| 走路 | 9 段 | 9 天 |
| 腳踏車 | 11 段 | 10 天 |
| 大眾運輸 | 13 段 | 9 天 |

每段至少 5 分鐘，取樣率約 99 Hz，欄位為 `time, gFx, gFy, gFz, gFTotal`。

## 實驗

| # | 實驗 | 結果資料夾 |
|---|---|---|
| 1 | 初次完整執行 | [`2026-12-09_01_全部資料`](analysis/experiments/2026-12-09_01_全部資料) |
| 2 | 主要實驗：一天一筆 | [`2026-12-11_02_主要實驗_一天一筆`](analysis/experiments/2026-12-11_02_主要實驗_一天一筆) |
| 3 | 帶偏實驗：全部資料 | [`2026-12-11_03_帶偏實驗_全部資料`](analysis/experiments/2026-12-11_03_帶偏實驗_全部資料) |
| 4 | 去除手機方向 | [`2026-12-12_04_去除手機方向`](analysis/experiments/2026-12-12_04_去除手機方向) |
| 5 | 逐檔答錯分析 | [`2026-12-14_05_逐檔答錯`](analysis/experiments/2026-12-14_05_逐檔答錯) |
| 6 | Overfitting 檢查 | [`2026-12-15_06_overfitting`](analysis/experiments/2026-12-15_06_overfitting) |
| 7 | 旋轉增強，20 組測試日期 | [`2026-12-16_07_旋轉增強_多組日期`](analysis/experiments/2026-12-16_07_旋轉增強_多組日期) |

<table>
<tr>
<td><img src="analysis/figures/slide_學習曲線_dropout0.5.png" alt="Dropout 0.5 學習曲線"></td>
<td><img src="analysis/figures/slide_學習曲線_dropout0.3_旋轉30.png" alt="旋轉增強 ±30° 學習曲線"></td>
</tr>
<tr>
<td align="center">Dropout 0.5：測試仍約 87%</td>
<td align="center">旋轉增強 ±30°：測試升到約 96%</td>
</tr>
</table>

## 資料夾結構

```
sensor_dataset/
├── bot.py, ingest.py        # Discord bot：接收上傳、編號、寫入 mapping.csv
├── raw/                     # 原始 CSV（S001～S048）
├── mapping.csv              # 編號 ↔ 動作、日期、品質資訊
├── prompt.md                # 對 LLM agent 下過的所有指令
└── analysis/
    ├── clean_gaps.py        # 資料清理 → (a)
    ├── process.py           # 0.25 秒窗格 → (b)
    ├── cnn_common.py        # 片段切分、1D CNN、訓練與評估
    ├── run_experiments.py   # 實驗二～四
    ├── per_file_errors.py   # 實驗五
    ├── learning_curves.py   # 實驗六
    ├── rotation_splits.py   # 實驗七
    ├── figures/             # 圖
    └── experiments/         # 各實驗結果
```

## 如何執行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install numpy torch matplotlib

python analysis/clean_gaps.py               # 產生 analysis/cleaned/
python analysis/process.py --all            # 產生 analysis/processed/
python analysis/run_experiments.py --tag <日期>                        # 實驗二、三
python analysis/run_experiments.py --tag <日期> --remove-orientation   # 實驗四
python analysis/learning_curves.py                 # 實驗六（原本設定）
python analysis/learning_curves.py --dropout 0.5   #   其他設定：--weight-decay、--l1、--channels、--early-stop、--rotate 30
python analysis/rotation_splits.py          # 實驗七
```

> `analysis/cleaned/`、`analysis/processed/` 可由 `raw/` 與 `mapping.csv` 重建，因此沒有放進 repo。

## LLM agent 的使用

所有分析程式都由 Claude Code 依照我寫的規則撰寫與執行，完整指令紀錄見 [`prompt.md`](prompt.md)。
