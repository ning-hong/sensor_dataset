#!/usr/bin/env python3
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MAPPING_PATH = BASE_DIR / "mapping.csv"
EXPECTED_LABELS = ["走路", "腳踏車", "大眾運輸"]


def parse_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def main():
    groups = defaultdict(lambda: {"count": 0, "dates": set(), "minutes": 0.0})
    problems = []

    with MAPPING_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            label = row.get("label", "").strip()
            if not label:
                continue

            record_start = row.get("record_start", "").strip()
            try:
                record_date = datetime.fromisoformat(record_start).date().isoformat()
            except ValueError:
                record_date = record_start[:10]

            duration_s = parse_float(row.get("duration_s"))
            max_gap_s = parse_float(row.get("max_gap_s"))
            reasons = []
            if duration_s is not None and duration_s < 300:
                reasons.append(f"duration_s={duration_s:g} < 300")
            if max_gap_s is not None and max_gap_s > 5:
                reasons.append(f"max_gap_s={max_gap_s:g} > 5")
            if reasons:
                problems.append({
                    "label": label,
                    "file": row.get("original_name", ""),
                    "reasons": "; ".join(reasons),
                })
                continue

            stats = groups[label]
            stats["count"] += 1
            stats["dates"].add(record_date)
            stats["minutes"] += (duration_s or 0.0) / 60

    print("\n各 label 統計")
    print("| label | 資料筆數 | 不同日期 | 總錄製時間（分鐘） | 距 9 日期還差 |")
    print("|---|---:|---:|---:|---:|")
    for label in EXPECTED_LABELS:
        stats = groups[label]
        date_count = len(stats["dates"])
        missing = max(0, 9 - date_count)
        print(f"| {label} | {stats['count']} | {date_count} | {stats['minutes']:.2f} | {missing} |")

    print("\n有問題的檔案")
    if problems:
        print("| label | 檔案 | 問題 |")
        print("|---|---|---|")
        for item in problems:
            print(f"| {item['label']} | {item['file']} | {item['reasons']} |")
    else:
        print("無")

    if groups:
        most_needed = max(
            EXPECTED_LABELS,
            key=lambda label: (max(0, 9 - len(groups[label]["dates"])), -groups[label]["minutes"]),
        )
        print(f"\n補錄建議：{most_needed} 最需要補錄，距離 9 個不同日期還差 {max(0, 9 - len(groups[most_needed]['dates']))} 天。")


if __name__ == "__main__":
    main()
