#!/usr/bin/env python3
"""CNN 分類器 —— 資料 (b)：處理後資料。

輸入：analysis/processed/ 的 0.25 秒窗格（50% overlap）特徵：
gFx/gFy/gFz/gFTotal 各自的平均值與總和，共 8 個特徵。
每 5 秒一個片段（39 個連續窗格）→ 形狀 (8, 39)。
訓練 70% / 測試 30%（以日期為單位切分，與 cnn_a_raw.py 完全相同）。

用法：
  python analysis/cnn_b_processed.py                    # 三類（走路/腳踏車/大眾運輸）
  python analysis/cnn_b_processed.py --binary 大眾運輸   # 大眾運輸 vs 其他
"""
from cnn_common import run

if __name__ == '__main__':
    run('proc')
