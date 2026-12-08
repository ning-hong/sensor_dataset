#!/usr/bin/env python3
"""CNN 分類器 —— 資料 (a)：原始資料。

輸入：analysis/cleaned/ 的原始加速度（gFx, gFy, gFz, gFTotal，約 100 Hz），
每 5 秒一個片段，取 480 筆樣本 → 形狀 (4, 480)。
訓練 70% / 測試 30%（以日期為單位切分，與 cnn_b_processed.py 完全相同）。

用法：
  python analysis/cnn_a_raw.py                    # 三類（走路/腳踏車/大眾運輸）
  python analysis/cnn_a_raw.py --binary 大眾運輸   # 大眾運輸 vs 其他
"""
from cnn_common import run

if __name__ == '__main__':
    run('raw')
