"""簡報用：三類動作的 gFTotal 波形對照圖。

每類取一筆代表性檔案（頭尾剪 10 秒後，晃動標準差最接近類別中位數、無斷點），
讀 raw/ 原始 CSV，頭尾各剪 10 秒，取剩餘部分正中間連續 10 秒的 gFTotal。
三張子圖左右並排、Y 軸統一，存成 analysis/figures/waveform.png（300 dpi、白底）。

用法：
  python analysis/plot_waveform.py               # (a) 原始資料 -> waveform.png
  python analysis/plot_waveform.py --processed   # (b) 處理後資料 -> waveform_processed.png
(b) 讀 analysis/processed/ 的 gFTotal_mean（0.25 秒窗格、50% overlap 的平均值），
時間取窗格中心；檔案、時段、Y 軸範圍都和 (a) 相同，方便對照。
只讀取 raw/、processed/ 與 mapping.csv，不修改任何資料。
"""
import argparse
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "analysis" / "figures" / "waveform.png"
OUT_B = ROOT / "analysis" / "figures" / "waveform_processed.png"

# 參數
TRIM_S = 10.0      # 頭尾各剪掉的秒數
WINDOW_S = 10.0    # 要畫的中段長度（秒）
MAX_GAP_S = 0.5    # 中段內相鄰兩筆間隔超過此值就視為有斷點，停止

# (編號, 動作, 顏色)：顏色經色盲辨識度檢查，藍／橘／綠
PICKS = [
    ("S046", "走路", "#1f6fd1"),
    ("S047", "腳踏車", "#f5862e"),
    ("S027", "大眾運輸", "#0a6b1c"),
]

TEXT = "#333333"
GRID = "#d9d9d9"


def set_chinese_font():
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in ["PingFang TC", "Heiti TC", "STHeiti", "Arial Unicode MS"]:
        if name in available:
            plt.rcParams["font.family"] = name
            plt.rcParams["axes.unicode_minus"] = False
            return name
    sys.exit("找不到中文字型（PingFang TC / Heiti TC），中文會變方塊，停止。")


def load_mapping():
    with open(ROOT / "mapping.csv", encoding="utf-8-sig", newline="") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def read_raw(file_id):
    """讀原始 CSV，略過 # 開頭的說明行與欄位名稱行，回傳 (time, gFTotal)。"""
    times, totals = [], []
    with open(ROOT / "raw" / f"{file_id}.csv", encoding="utf-8-sig") as f:
        for line in f:
            if line.startswith("#"):
                continue
            parts = line.strip().split(",")
            try:
                times.append(float(parts[0]))
                totals.append(float(parts[4]))
            except (ValueError, IndexError):
                continue  # 欄位名稱行或空行
    return times, totals


def middle_window(times, totals):
    """頭尾各剪 TRIM_S 秒，取剩餘部分正中間 WINDOW_S 秒；時間改成從 0 開始。"""
    start, end = times[0] + TRIM_S, times[-1] - TRIM_S
    if end - start < WINDOW_S:
        raise ValueError("剪掉頭尾後不足 %.0f 秒" % WINDOW_S)
    w0 = (start + end) / 2 - WINDOW_S / 2
    w1 = w0 + WINDOW_S
    pts = [(t - w0, g) for t, g in zip(times, totals) if w0 <= t < w1]
    xs = [p[0] for p in pts]
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    if max(gaps) > MAX_GAP_S:
        raise ValueError("中段 10 秒內有 %.2f 秒的斷點" % max(gaps))
    return xs, [p[1] for p in pts], w0 - times[0]


def read_processed(file_id, t0, t1):
    """讀 (b) 的 gFTotal_mean，只取完整落在 t0～t1 秒內的窗格；x 為窗格中心（從 0 開始）。"""
    xs, ys = [], []
    with open(ROOT / "analysis" / "processed" / f"{file_id}.csv",
              encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            a, b = float(r["window_start"]), float(r["window_end"])
            if t0 <= a and b <= t1:
                xs.append((a + b) / 2 - t0)
                ys.append(float(r["gFTotal_mean"]))
    if not xs:
        raise ValueError(f"{file_id} 在 processed/ 沒有對應時段的窗格")
    return xs, ys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--processed", action="store_true", help="畫處理後資料 (b)")
    args = parser.parse_args()
    font = set_chinese_font()
    mapping = load_mapping()

    series = []
    for file_id, label, color in PICKS:
        row = mapping.get(file_id)
        if row is None or row["status"] != "ok":
            sys.exit(f"{file_id} 不在 mapping.csv 或 status 不是 ok，停止。")
        if row["label"] != label:
            sys.exit(f"{file_id} 在 mapping.csv 的動作是 {row['label']}，不是 {label}，停止。")
        times, totals = read_raw(file_id)
        xs, ys, offset = middle_window(times, totals)
        series.append((file_id, label, color, xs, ys, row["record_date"], times[0] + offset))
        print(f"{file_id} {label}：取錄製第 {offset:.1f}～{offset + WINDOW_S:.1f} 秒，"
              f"{len(xs)} 筆，gFTotal {min(ys):.3f}～{max(ys):.3f}")

    # 統一 Y 軸範圍
    lo = min(min(s[4]) for s in series)
    hi = max(max(s[4]) for s in series)
    if args.processed:  # Y 軸範圍沿用 (a)，只換掉要畫的資料
        for i, (file_id, label, color, xs, ys, date, t0) in enumerate(series):
            xs, ys = read_processed(file_id, t0, t0 + WINDOW_S)
            series[i] = (file_id, label, color, xs, ys, date, t0)
            print(f"{file_id} (b)：{len(xs)} 個窗格，gFTotal 平均 {min(ys):.3f}～{max(ys):.3f}")
    pad = (hi - lo) * 0.05
    ylim = (lo - pad, hi + pad)

    plt.rcParams.update({"font.size": 16, "text.color": TEXT,
                         "axes.labelcolor": TEXT, "xtick.color": TEXT, "ytick.color": TEXT})
    fig, axes = plt.subplots(1, 3, figsize=(16, 5), sharey=True)
    for ax, (file_id, label, color, xs, ys, date, _) in zip(axes, series):
        ax.plot(xs, ys, color=color, linewidth=2 if args.processed else 1.2)
        ax.set_title(f"{label}（{file_id}）", fontsize=22, pad=14)
        ax.set_xlim(0, WINDOW_S)
        ax.set_ylim(*ylim)
        ax.set_xlabel("時間（秒）")
        ax.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.set_facecolor("white")
        for side in ("right", "bottom", "left"):
            ax.spines[side].set_color(GRID)
        ax.spines["top"].set_visible(False)
        # 子圖上緣的色條，和波形同色，方便對應動作
        ax.axhline(ylim[1], color=color, linewidth=6, clip_on=False)
    axes[0].set_ylabel("gFTotal 平均（g）" if args.processed else "gFTotal（g）")
    title = ("處理後資料 (b)：gFTotal 的 0.25 秒窗格平均（50% overlap）" if args.processed
             else "三類動作的 gFTotal 波形（各取中段連續 10 秒）")
    fig.suptitle(title, fontsize=24, y=1.0)
    fig.tight_layout()

    out = OUT_B if args.processed else OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, facecolor="white", bbox_inches="tight")
    print(f"字型：{font}")
    print(f"已存檔：{out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
