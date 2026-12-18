"""簡報用：仿老師投影片樣式的學習曲線（左 accuracy、右 loss；上排 (a)、下排 (b)）。

讀實驗六 learning_curves.py 已存的 CSV（5 個 seed 的平均），不重新訓練。
(a)、(b) 同一欄的 Y 軸範圍相同，方便上下比較。

用法：
  python analysis/plot_learning_curve_slide.py                  # 學習曲線_dropout0.5
  python analysis/plot_learning_curve_slide.py --name 學習曲線_dropout0.3_旋轉30 --title "..."
輸出：analysis/figures/slide_{name}.png
"""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from plot_waveform import set_chinese_font

ANALYSIS = Path(__file__).resolve().parent
SRC = ANALYSIS / "experiments" / "2026-12-15_06_overfitting"
TRAIN, VAL = "#1f4fd8", "#d62728"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="學習曲線_dropout0.5", help="CSV 檔名（不含 .csv）")
    ap.add_argument("--title", default="Dropout 0.5")
    args = ap.parse_args()

    with open(SRC / f"{args.name}.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    set_chinese_font()
    plt.rcParams.update({"font.size": 14})
    fig, axes = plt.subplots(2, 2, figsize=(14, 10), sharey="col", facecolor="white")
    for r, (kind, kname) in enumerate((("raw", "(a) 原始資料"), ("proc", "(b) 處理後資料"))):
        part = [x for x in rows if x["data"] == kind]
        epochs = [int(x["epoch"]) for x in part]
        for c, (key, word) in enumerate((("acc", "accuracy"), ("loss", "loss"))):
            ax = axes[r, c]
            for col, name, color in ((f"train_{key}_mean", "train", TRAIN),
                                     (f"val_{key}_mean", "validation", VAL)):
                ax.plot(epochs, [float(x[col]) for x in part], color=color, lw=2, label=name)
            ax.set_title(f"{kname}  Training and validation {word}", fontsize=16)
            ax.set_xlabel("epoch")
            ax.set_ylabel(word)
            ax.tick_params(labelleft=True)
            ax.grid(color="#d0d0d0", lw=0.8)
            ax.set_axisbelow(True)
            ax.legend(loc="lower right" if key == "acc" else "upper right")
    for ax in axes[:, 1]:
        ax.set_ylim(bottom=0)
    fig.suptitle(args.title, fontsize=24)
    fig.tight_layout()

    out = ANALYSIS / "figures" / f"slide_{args.name}.png"
    fig.savefig(out, dpi=200, facecolor="white")
    print("已存檔：", out)


if __name__ == "__main__":
    main()
