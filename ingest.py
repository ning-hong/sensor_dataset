"""
SensorBot 資料處理核心（不依賴 Discord，可單獨測試）

- 解析動作標記（label）
- 解析 Physics Toolbox Sensor Suite 的 G-Force CSV 並計算品質指標
- 給流水號、存原始檔、寫 mapping.csv、重建 all.csv
"""
import csv
import io
import os
import re
import tempfile
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

# ---------------------------------------------------------------- 設定
LABELS = ["走路", "腳踏車", "大眾運輸"]

# 可接受的寫法 → 正式名稱（全部轉小寫比對）
LABEL_ALIASES = {
    "1": "走路", "走路": "走路", "步行": "走路", "walk": "走路", "walking": "走路",
    "2": "腳踏車", "腳踏車": "腳踏車", "自行車": "腳踏車", "單車": "腳踏車",
    "bike": "腳踏車", "bicycle": "腳踏車", "cycling": "腳踏車",
    "3": "大眾運輸", "大眾運輸": "大眾運輸", "公車": "大眾運輸", "捷運": "大眾運輸",
    "火車": "大眾運輸", "bus": "大眾運輸", "mrt": "大眾運輸", "transit": "大眾運輸",
}

MIN_DURATION_S = 300      # 老師要求每段至少 5 分鐘
MAX_GAP_WARN_S = 0.5      # 超過這個間隔視為斷點
SAMPLE_RATE_RANGE = (50, 200)
TARGET_DAYS = 9           # 每個動作需要 9 個不同日期

MAPPING_FIELDS = [
    "id", "label", "placement", "record_start", "record_date",
    "duration_s", "n_rows", "sample_rate_hz", "max_gap_s", "dup_timestamps",
    "original_name", "discord_msg_id", "attachment_id", "uploaded_at",
    "status", "note", "warn_ignored",
]
ALL_FIELDS = ["id", "label", "time", "gFx", "gFy", "gFz", "gFTotal"]
REQUIRED_COLS = ["time", "gFx", "gFy", "gFz"]


# ---------------------------------------------------------------- 標記解析
def normalize_label(text: str) -> Optional[str]:
    t = (text or "").strip().lower()
    return LABEL_ALIASES.get(t)


def parse_label_message(content: str) -> Tuple[Optional[str], str]:
    """
    支援：
      label=走路;placement=口袋   （iOS 捷徑）
      1 / 2 / 3                   （直接在 Discord 打數字）
      走路 / 腳踏車 / 大眾運輸      （直接打動作名稱）
      1 口袋                      （數字 + 位置）
    回傳 (label 或 None, placement)
    """
    content = (content or "").strip()
    if not content:
        return None, ""

    # key=value 形式
    if "=" in content:
        kv = {}
        for part in re.split(r"[;；,，\n]", content):
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k.strip().lower()] = v.strip()
        label = normalize_label(kv.get("label", "") or kv.get("lable", ""))
        return label, kv.get("placement", "")

    # 空白分隔：第一個字是動作，第二個是位置
    parts = content.split()
    label = normalize_label(parts[0])
    placement = parts[1] if len(parts) > 1 else ""
    return label, placement


# ---------------------------------------------------------------- CSV 解析
class ParseError(Exception):
    pass


MAX_IDS_PER_COMMAND = 100   # 防止 S001-S999 這類打錯的範圍


def parse_ids(text: str) -> List[str]:
    """解析一或多個編號，回傳去重後、依輸入順序的清單。
    接受：'S007'、's7'、'7'；用逗號分隔（空白、頓號也可）；範圍 'S003-S007' 或 'S003~S007'"""
    tokens = [t for t in re.split(r"[\s,，、]+", (text or "").strip()) if t]
    if not tokens:
        raise ParseError("請輸入編號，例如 S007 或 S003,S005,S010-S012")
    num = r"[sS]?(\d+)"
    out: List[str] = []
    for t in tokens:
        m = re.fullmatch(num, t)
        if m:
            nums = [int(m.group(1))]
        else:
            m = re.fullmatch(num + r"[-~～]" + num, t)
            if not m:
                raise ParseError(f"看不懂編號「{t}」，請用 S007 或 S003,S005,S010-S012 的寫法")
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                raise ParseError(f"範圍「{t}」前面的號碼要比後面小")
            if b - a + 1 > MAX_IDS_PER_COMMAND:
                raise ParseError(f"範圍「{t}」太大（一次最多 {MAX_IDS_PER_COMMAND} 筆）")
            nums = list(range(a, b + 1))
        for n in nums:
            sid = f"S{n:03d}"
            if sid not in out:
                out.append(sid)
    if len(out) > MAX_IDS_PER_COMMAND:
        raise ParseError(f"一次最多 {MAX_IDS_PER_COMMAND} 筆")
    return out


def parse_sensor_csv(raw: bytes) -> Tuple[List[List[str]], Dict]:
    """解析原始 CSV，回傳 (rows, stats)。rows 每列為 [time, gFx, gFy, gFz, gFTotal]"""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")

    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise ParseError("檔案是空的")

    reader = csv.reader(lines)
    header = [h.strip() for h in next(reader)]
    idx = {name: i for i, name in enumerate(header)}
    missing = [c for c in REQUIRED_COLS if c not in idx]
    if missing:
        raise ParseError(f"缺少欄位 {missing}，目前欄位是 {header}。請確認使用 G-Force Meter 錄製")

    cols = REQUIRED_COLS + ["gFTotal"]
    rows: List[List[str]] = []
    times: List[float] = []
    bad = 0
    for r in reader:
        try:
            vals = [r[idx[c]].strip() for c in REQUIRED_COLS]
            for v in vals:
                float(v)
            total = r[idx["gFTotal"]].strip() if "gFTotal" in idx and idx["gFTotal"] < len(r) else ""
        except (IndexError, ValueError):
            bad += 1
            continue
        rows.append(vals + [total])
        times.append(float(vals[0]))

    if len(rows) < 2:
        raise ParseError("有效資料不到 2 列")

    duration = times[-1] - times[0]
    gaps = [b - a for a, b in zip(times, times[1:])]
    stats = {
        "n_rows": len(rows),
        "duration_s": round(duration, 2),
        "sample_rate_hz": round((len(rows) - 1) / duration, 1) if duration > 0 else 0,
        "max_gap_s": round(max(gaps), 3),
        "dup_timestamps": sum(1 for g in gaps if g <= 0),
        "bad_rows": bad,
    }
    return rows, stats


def quality_warnings(stats: Dict) -> List[str]:
    w = []
    if stats["duration_s"] < MIN_DURATION_S:
        w.append(f"長度只有 {fmt_duration(stats['duration_s'])}，不足 5 分鐘")
    if stats["max_gap_s"] > MAX_GAP_WARN_S:
        w.append(f"有 {stats['max_gap_s']:.1f} 秒的斷點")
    lo, hi = SAMPLE_RATE_RANGE
    if not lo <= stats["sample_rate_hz"] <= hi:
        w.append(f"取樣率 {stats['sample_rate_hz']} Hz 異常")
    if stats.get("bad_rows"):
        w.append(f"略過 {stats['bad_rows']} 列格式錯誤的資料")
    return w


def fmt_duration(sec: float) -> str:
    sec = int(round(float(sec)))
    return f"{sec // 60}分{sec % 60:02d}秒"


def record_start_from_name(filename: str) -> Optional[datetime]:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})", filename or "")
    if not m:
        return None
    return datetime(*map(int, m.groups()))


# ---------------------------------------------------------------- 資料集
class Dataset:
    def __init__(self, root: str):
        self.root = root
        self.raw_dir = os.path.join(root, "raw")
        self.mapping_path = os.path.join(root, "mapping.csv")
        self.all_path = os.path.join(root, "all.csv")
        os.makedirs(self.raw_dir, exist_ok=True)

    # ---- mapping 讀寫
    def load_mapping(self) -> List[Dict[str, str]]:
        if not os.path.exists(self.mapping_path):
            return []
        with open(self.mapping_path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def save_mapping(self, rows: List[Dict[str, str]]) -> None:
        self._atomic_write_csv(self.mapping_path, MAPPING_FIELDS, rows)

    def _atomic_write_csv(self, path, fields, rows) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        # utf-8-sig：讓 Excel 開啟時中文不會亂碼
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
        os.replace(tmp, path)

    # ---- 查詢
    def known_attachment_ids(self) -> set:
        return {r["attachment_id"] for r in self.load_mapping() if r.get("attachment_id")}

    def next_id(self, mapping: List[Dict[str, str]]) -> str:
        nums = [int(r["id"][1:]) for r in mapping if re.fullmatch(r"S\d+", r.get("id", ""))]
        return f"S{(max(nums) + 1 if nums else 1):03d}"

    # ---- 收錄一個檔案
    def ingest(self, raw: bytes, *, label: str, placement: str, original_name: str,
               msg_id: str, attachment_id: str, uploaded_at: datetime) -> Tuple[Dict[str, str], List[str]]:
        if label not in LABELS:
            raise ParseError(f"未知的動作：{label}")
        if attachment_id and attachment_id in self.known_attachment_ids():
            raise ParseError("這個檔案已經收錄過了")

        _, stats = parse_sensor_csv(raw)      # 先驗證，失敗就不給編號
        mapping = self.load_mapping()
        sid = self.next_id(mapping)

        with open(os.path.join(self.raw_dir, f"{sid}.csv"), "wb") as f:
            f.write(raw)                       # 原始檔原樣保存

        start = record_start_from_name(original_name) or uploaded_at.replace(tzinfo=None)
        warns = quality_warnings(stats)
        row = {
            "id": sid, "label": label, "placement": placement,
            "record_start": start.strftime("%Y-%m-%d %H:%M:%S"),
            "record_date": start.strftime("%Y-%m-%d"),
            "duration_s": stats["duration_s"], "n_rows": stats["n_rows"],
            "sample_rate_hz": stats["sample_rate_hz"], "max_gap_s": stats["max_gap_s"],
            "dup_timestamps": stats["dup_timestamps"],
            "original_name": original_name, "discord_msg_id": msg_id,
            "attachment_id": attachment_id,
            "uploaded_at": uploaded_at.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "ok", "note": "；".join(warns), "warn_ignored": "",
        }
        mapping.append(row)
        self.save_mapping(mapping)
        self.rebuild_all()
        return row, warns

    # ---- 修改（全部都可多筆：'S003,S005,S010-S012'）
    # 規則：只要有一個編號找不到，整批都不改（避免打錯字改到一半）。
    # 回傳 {'changed': [...], 'skipped': {原因: [...]}}
    def relabel(self, sids: str, label: str) -> Dict:
        return self._update_many(
            sids, "label", label,
            skip=lambda r: f"原本就是{label}" if r.get("label") == label else None)

    def remove(self, sids: str) -> Dict:
        return self._update_many(
            sids, "status", "removed",
            skip=lambda r: "原本就已移出" if r.get("status") == "removed" else None)

    def restore(self, sids: str) -> Dict:
        return self._update_many(
            sids, "status", "ok",
            skip=lambda r: "原本就在資料集裡" if r.get("status") == "ok" else None)

    # ---- 品質提醒
    def warnings(self, include_ignored: bool = False) -> List[Dict[str, str]]:
        """列出 status=ok 且有提醒的資料；預設不含已忽略的"""
        return [r for r in self.load_mapping()
                if r.get("status") == "ok" and r.get("note")
                and (include_ignored or not r.get("warn_ignored"))]

    def ignore_warning(self, sids: str) -> Dict:
        def skip(r):
            if not r.get("note"):
                return "沒有品質提醒"
            if r.get("warn_ignored"):
                return "原本就已忽略"
            return None
        # 忽略提醒不影響 all.csv，不需要重建
        return self._update_many(sids, "warn_ignored", "yes", skip=skip, rebuild=False)

    def unignore_warning(self, sids: str) -> Dict:
        return self._update_many(
            sids, "warn_ignored", "",
            skip=lambda r: "提醒沒有被忽略" if not r.get("warn_ignored") else None,
            rebuild=False)

    def _update_many(self, sids: str, field: str, value: str,
                     skip: Callable[[Dict[str, str]], Optional[str]],
                     rebuild: bool = True) -> Dict:
        ids = parse_ids(sids)
        mapping = self.load_mapping()
        by_id = {r["id"]: r for r in mapping}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise ParseError(f"找不到 {'、'.join(missing)}，這次沒有做任何修改")
        changed: List[str] = []
        skipped: Dict[str, List[str]] = {}
        for i in ids:
            reason = skip(by_id[i])
            if reason:
                skipped.setdefault(reason, []).append(i)
            else:
                by_id[i][field] = value
                changed.append(i)
        if changed:
            self.save_mapping(mapping)
            if rebuild:
                self.rebuild_all()
        return {"changed": changed, "skipped": skipped}

    # ---- 重建 all.csv（每次都從 raw/ + mapping 重新產生）
    def rebuild_all(self) -> int:
        mapping = [r for r in self.load_mapping() if r.get("status") == "ok"]
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        n = 0
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(ALL_FIELDS)
            for r in mapping:
                path = os.path.join(self.raw_dir, f"{r['id']}.csv")
                if not os.path.exists(path):
                    continue
                with open(path, "rb") as rf:
                    rows, _ = parse_sensor_csv(rf.read())
                for row in rows:
                    w.writerow([r["id"], r["label"]] + row)
                    n += 1
        os.replace(tmp, self.all_path)
        return n

    # ---- 進度統計
    def list_records(self, label: Optional[str] = None,
                     include_removed: bool = False) -> Dict[str, List[Dict[str, str]]]:
        """依動作分組列出資料（依編號排序）。只讀，不會修改任何檔案"""
        groups: Dict[str, List[Dict[str, str]]] = {lb: [] for lb in LABELS}
        for r in self.load_mapping():
            if r.get("status") != "ok" and not include_removed:
                continue
            if label and r.get("label") != label:
                continue
            groups.setdefault(r.get("label") or "（無動作）", []).append(r)
        for rows in groups.values():
            rows.sort(key=lambda r: int(r["id"][1:]) if r["id"][1:].isdigit() else 0)
        if label:
            groups = {label: groups.get(label, [])}
        return groups

    def status(self) -> Dict[str, Dict]:
        out = {lb: {"files": 0, "seconds": 0.0, "dates": set(), "warn": 0} for lb in LABELS}
        for r in self.load_mapping():
            if r.get("status") != "ok" or r["label"] not in out:
                continue
            s = out[r["label"]]
            s["files"] += 1
            s["seconds"] += float(r["duration_s"] or 0)
            if float(r["duration_s"] or 0) >= MIN_DURATION_S:
                s["dates"].add(r["record_date"])   # 只計入滿 5 分鐘的日期
            if r.get("note") and not r.get("warn_ignored"):
                s["warn"] += 1   # 只計入尚未忽略的提醒
        return out
