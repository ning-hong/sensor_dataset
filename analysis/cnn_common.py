#!/usr/bin/env python3
"""CNN 分類器共用程式：讀資料、切片段、切訓練/測試、建模、訓練、評估。

cnn_a_raw.py（原始資料 a）和 cnn_b_processed.py（處理後資料 b）都呼叫這裡，
保證兩者使用「完全相同的時間片段」與「完全相同的訓練/測試切分」，差別只在輸入資料。

片段（clip）定義：
  - 每個 segment 從自己的第一筆時間 t_first 開始，每 CLIP_SECONDS 秒切一段，不重疊、不跨 segment。
  - (a) 取該段時間內前 RAW_LEN 筆原始樣本（gFx, gFy, gFz, gFTotal）→ 形狀 (4, RAW_LEN)
  - (b) 取該段時間內的 0.25 秒窗格（步距 0.125 秒）共 WIN_PER_CLIP 個，8 個特徵 → 形狀 (8, WIN_PER_CLIP)
  - 只有 (a)、(b) 都完整的片段才使用，兩邊片段數一致。

訓練/測試切分：
  - 以「日期」為單位，每個動作各自切：選出測試日期，使該動作的測試片段數最接近 30%。
  - 同一天的資料不會同時出現在訓練與測試，避免資料洩漏。
"""
import argparse
import bisect
import csv
import itertools
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

BASE = Path(__file__).resolve().parent
CLEAN = BASE / 'cleaned'
PROCESSED = BASE / 'processed'
MAPPING = BASE.parent / 'mapping.csv'
RESULTS = BASE / 'cnn_results'

LABELS_ALL = ['走路', '腳踏車', '大眾運輸']
RAW_AXES = ['gFx', 'gFy', 'gFz', 'gFTotal']
PROC_FEATS = [a + '_mean' for a in RAW_AXES] + [a + '_sum' for a in RAW_AXES]

# ---- 可調整參數 ----
CLIP_SECONDS = 5.0          # 每個片段長度（秒）
RAW_LEN = 480               # (a) 每片段取幾筆原始樣本（約 100 Hz × 4.8 秒）
WIN_WIDTH = 0.25            # (b) 窗格長度，需與 process.py 一致
WIN_STEP = 0.125            # (b) 窗格步距，需與 process.py 一致
WIN_PER_CLIP = int(round((CLIP_SECONDS - WIN_WIDTH) / WIN_STEP)) + 1   # 39
WIN_STRIDE = int(round(CLIP_SECONDS / WIN_STEP))                       # 40
TEST_RATIO = 0.30
EPOCHS = 30
BATCH = 64
LR = 1e-3


# ---------------------------------------------------------------- 讀資料
def read_mapping():
    """回傳 {id: (label, record_date)}，只含 status=ok。"""
    out = {}
    with open(MAPPING, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if r['status'] == 'ok':
                out[r['id']] = (r['label'], r['record_date'])
    return out


def read_cleaned(path):
    """讀 cleaned/Sxxx.csv（略過 # 開頭說明行），回傳 {segment: (times, values[n,4])}。"""
    segs = defaultdict(lambda: ([], []))
    with open(path, encoding='utf-8-sig', newline='') as f:
        lines = (ln for ln in f if not ln.startswith('#'))
        for r in csv.DictReader(lines):
            t, v = segs[r['segment']]
            t.append(float(r['time']))
            v.append([float(r[a]) for a in RAW_AXES])
    return {s: (t, np.asarray(v, dtype=np.float32)) for s, (t, v) in segs.items()}


def read_processed(path, seg_first):
    """讀 processed/Sxxx.csv，回傳 {segment: {窗格序號 j: 特徵[8]}}。
    j = (window_start - segment 第一筆時間) / 0.125"""
    out = defaultdict(dict)
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            s = r['segment']
            j = int(round((float(r['window_start']) - seg_first[s]) / WIN_STEP))
            out[s][j] = [float(r[k]) for k in PROC_FEATS]
    return out


def build_clips():
    """回傳 list of dict：id, label, date, segment, t0, raw(4,RAW_LEN), proc(8,WIN_PER_CLIP)。"""
    mapping = read_mapping()
    clips = []
    skipped = Counter()
    for path in sorted(CLEAN.glob('S*.csv')):
        sid = path.stem
        if sid not in mapping:
            continue
        ppath = PROCESSED / path.name
        if not ppath.exists():
            skipped['沒有 processed 檔'] += 1
            continue
        label, date = mapping[sid]
        segs = read_cleaned(path)
        seg_first = {s: t[0] for s, (t, _) in segs.items()}
        proc = read_processed(ppath, seg_first)
        for s, (times, vals) in segs.items():
            k = 0
            while seg_first[s] + (k + 1) * CLIP_SECONDS <= times[-1]:
                t0 = seg_first[s] + k * CLIP_SECONDS
                i0 = bisect.bisect_left(times, t0 - 1e-6)
                i1 = bisect.bisect_left(times, t0 + CLIP_SECONDS - 1e-6)
                js = range(k * WIN_STRIDE, k * WIN_STRIDE + WIN_PER_CLIP)
                k += 1
                if i1 - i0 < RAW_LEN:
                    skipped['(a) 樣本數不足'] += 1
                    continue
                if not all(j in proc[s] for j in js):
                    skipped['(b) 窗格不完整'] += 1
                    continue
                clips.append({
                    'id': sid, 'label': label, 'date': date, 'segment': s, 't0': round(t0, 3),
                    'raw': vals[i0:i0 + RAW_LEN].T.copy(),
                    'proc': np.asarray([proc[s][j] for j in js], dtype=np.float32).T.copy(),
                })
    return clips, skipped


# ---------------------------------------------------------------- 切分
def split_by_date(clips, seed=0):
    """每個動作各自挑測試日期，使測試片段比例最接近 TEST_RATIO。回傳 {label: set(測試日期)}。"""
    rng = random.Random(seed)
    test_dates = {}
    for label in sorted({c['label'] for c in clips}):
        cnt = Counter(c['date'] for c in clips if c['label'] == label)
        dates = sorted(cnt)
        rng.shuffle(dates)                       # 比例相同時，以 seed 決定
        total = sum(cnt.values())
        best = None
        for r in range(1, len(dates)):           # 訓練、測試至少各 1 天
            for combo in itertools.combinations(dates, r):
                diff = abs(sum(cnt[d] for d in combo) / total - TEST_RATIO)
                if best is None or diff < best[0] - 1e-9:
                    best = (diff, set(combo))
        if best is None:
            raise SystemExit(f'「{label}」只有 1 個日期，無法切出訓練與測試。')
        test_dates[label] = best[1]
    return test_dates


# ---------------------------------------------------------------- 模型
class CNN1D(nn.Module):
    """1D CNN：3 層卷積 + 全域平均池化 + 全連接。(a)、(b) 用同一個架構，只有輸入通道數不同。"""

    def __init__(self, in_ch, n_cls):
        super().__init__()

        def block(i, o, pool):
            layers = [nn.Conv1d(i, o, kernel_size=5, padding=2), nn.BatchNorm1d(o), nn.ReLU()]
            if pool:
                layers.append(nn.MaxPool1d(2))
            return layers

        self.net = nn.Sequential(
            *block(in_ch, 32, True), *block(32, 64, True), *block(64, 64, False),
            nn.AdaptiveAvgPool1d(1), nn.Flatten(), nn.Dropout(0.3), nn.Linear(64, n_cls))

    def forward(self, x):
        return self.net(x)


def train_eval(Xtr, ytr, Xte, yte, n_cls, seed):
    torch.manual_seed(seed)
    np.random.seed(seed)
    # 標準化：只用訓練集的平均與標準差（每個通道）
    mu = Xtr.mean(axis=(0, 2), keepdims=True)
    sd = Xtr.std(axis=(0, 2), keepdims=True) + 1e-6
    Xtr_t = torch.from_numpy((Xtr - mu) / sd)
    Xte_t = torch.from_numpy((Xte - mu) / sd)
    ytr_t = torch.from_numpy(ytr)

    model = CNN1D(Xtr.shape[1], n_cls)
    # 類別不平衡：依訓練集各類數量反比加權
    counts = np.bincount(ytr, minlength=n_cls).astype(np.float32)
    weight = torch.from_numpy(counts.sum() / (n_cls * np.maximum(counts, 1)))
    lossf = nn.CrossEntropyLoss(weight=weight)
    opt = torch.optim.Adam(model.parameters(), lr=LR)
    g = torch.Generator().manual_seed(seed)
    for _ in range(EPOCHS):
        model.train()
        for idx in torch.randperm(len(ytr_t), generator=g).split(BATCH):
            opt.zero_grad()
            lossf(model(Xtr_t[idx]), ytr_t[idx]).backward()
            opt.step()
    model.eval()
    with torch.no_grad():
        pred = model(Xte_t).argmax(1).numpy()
    return pred


# ---------------------------------------------------------------- 主流程
def run(kind):
    """kind = 'raw'（資料 a）或 'proc'（資料 b）"""
    name = {'raw': 'a_原始資料', 'proc': 'b_處理後資料'}[kind]
    ap = argparse.ArgumentParser(description=f'CNN 分類器（{name}）')
    ap.add_argument('--binary', metavar='動作',
                    help='二分類：指定動作 vs 其他（例如 --binary 大眾運輸）。不指定則三類全分。')
    ap.add_argument('--repeats', type=int, default=5, help='用不同亂數種子重複訓練幾次（預設 5）')
    ap.add_argument('--split-seed', type=int, default=0, help='切分日期時的亂數種子（預設 0）')
    args = ap.parse_args()

    clips, skipped = build_clips()
    test_dates = split_by_date(clips, args.split_seed)

    if args.binary:
        if args.binary not in LABELS_ALL:
            raise SystemExit(f'--binary 只能是 {LABELS_ALL}')
        classes = [args.binary, '其他']
        to_cls = lambda lb: 0 if lb == args.binary else 1
    else:
        classes = [lb for lb in LABELS_ALL if any(c['label'] == lb for c in clips)]
        to_cls = classes.index
    if len(classes) < 2:
        raise SystemExit('分類至少需要 2 種動作。')

    is_test = np.array([c['date'] in test_dates[c['label']] for c in clips])
    X = np.stack([c[kind] for c in clips]).astype(np.float32)
    y = np.array([to_cls(c['label']) for c in clips], dtype=np.int64)
    Xtr, ytr, Xte, yte = X[~is_test], y[~is_test], X[is_test], y[is_test]
    test_clips = [c for c, t in zip(clips, is_test) if t]

    lines = []
    p = lambda s='': (print(s), lines.append(s))
    p(f'===== CNN 分類器：{name} =====')
    p(f'輸入形狀：每個片段 {X.shape[1]} 通道 × {X.shape[2]} 個時間點'
      f'（{"原始樣本 gFx,gFy,gFz,gFTotal" if kind == "raw" else "0.25 秒窗格的 mean×4 + sum×4"}）')
    p(f'片段長度 {CLIP_SECONDS:g} 秒，不重疊；共 {len(clips)} 個片段。略過：{dict(skipped) or "無"}')
    p(f'分類：{" / ".join(classes)}')
    p()
    p('訓練/測試切分（以日期為單位）：')
    for lb in sorted(test_dates, key=LABELS_ALL.index):
        sub = [c for c in clips if c['label'] == lb]
        nte = sum(c['date'] in test_dates[lb] for c in sub)
        te_ids = sorted({c['id'] for c in sub if c['date'] in test_dates[lb]})
        p(f'  {lb}：訓練 {len(sub) - nte}、測試 {nte}（{nte / len(sub):.0%}）'
          f'；測試日期 {", ".join(sorted(test_dates[lb]))}（{", ".join(te_ids)}）')
    p(f'  合計：訓練 {len(ytr)}、測試 {len(yte)}（{len(yte) / len(y):.0%}）')
    p()

    accs, cm_sum, file_accs = [], np.zeros((len(classes),) * 2, dtype=int), []
    for rep in range(args.repeats):
        pred = train_eval(Xtr, ytr, Xte, yte, len(classes), seed=rep)
        acc = float((pred == yte).mean())
        accs.append(acc)
        cm = np.zeros_like(cm_sum)
        for t, q in zip(yte, pred):
            cm[t, q] += 1
        cm_sum += cm
        # 以檔案為單位：該檔案所有片段多數決
        votes = defaultdict(list)
        for c, q in zip(test_clips, pred):
            votes[c['id']].append(q)
        fa = np.mean([Counter(v).most_common(1)[0][0] == to_cls(next(c['label'] for c in test_clips if c['id'] == i))
                      for i, v in votes.items()])
        file_accs.append(float(fa))
        p(f'第 {rep + 1} 次（seed={rep}）：片段準確率 {acc:.2%}，檔案多數決準確率 {fa:.2%}')

    p()
    p(f'片段準確率：平均 {np.mean(accs):.2%}（標準差 {np.std(accs):.2%}）')
    p(f'檔案多數決準確率：平均 {np.mean(file_accs):.2%}')
    p()
    p(f'混淆矩陣（{args.repeats} 次加總；列 = 真實，欄 = 預測）：')
    w = max(len(c) for c in classes) * 2 + 2
    p(' ' * w + ''.join(f'{c:>10}' for c in classes) + '    recall')
    for i, c in enumerate(classes):
        rec = cm_sum[i, i] / max(cm_sum[i].sum(), 1)
        p(f'{c:<{w - len(c)}}' + ''.join(f'{v:>12}' for v in cm_sum[i]) + f'    {rec:.2%}')

    RESULTS.mkdir(exist_ok=True)
    tag = f'{"a_raw" if kind == "raw" else "b_processed"}' + (f'_binary_{args.binary}' if args.binary else '')
    (RESULTS / f'{tag}.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (RESULTS / f'{tag}.json').write_text(json.dumps({
        'data': name, 'classes': classes, 'n_clips': len(clips), 'n_train': int(len(ytr)),
        'n_test': int(len(yte)), 'test_dates': {k: sorted(v) for k, v in test_dates.items()},
        'clip_acc': accs, 'file_vote_acc': file_accs, 'confusion_sum': cm_sum.tolist(),
        'params': {'CLIP_SECONDS': CLIP_SECONDS, 'RAW_LEN': RAW_LEN, 'EPOCHS': EPOCHS,
                   'BATCH': BATCH, 'LR': LR, 'repeats': args.repeats, 'split_seed': args.split_seed},
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\n結果已存到 analysis/cnn_results/{tag}.txt')
