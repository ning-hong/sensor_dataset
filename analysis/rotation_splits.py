#!/usr/bin/env python3
"""實驗七：換多組測試日期，確認旋轉增強的效果不是剛好碰到某幾天。

切分：和實驗二「補充檢查」完全相同的 20 組隨機測試日期（run_experiments.random_split，亂數種子 0，
      每動作 3 天測試、其餘 6 天訓練），資料為「一天一筆」。
訓練：沿用實驗一的設定（cnn_common.py：30 epochs、Dropout 0.3，沒有驗證集，不挑 epoch），
      只差訓練時有沒有旋轉。第 n 組切分用 seed = n，各設定在同一切分、同一 seed 下成對比較。
核對：測試檔案必須與補充檢查的 CSV 相同；「不旋轉」的準確率也會與該 CSV 對照，差異寫進 txt。

每跑完一次就寫進 csv；中斷後用同一個指令重跑，會接著跑沒完成的部分。

用法：
  python analysis/rotation_splits.py                （20 組 × 不旋轉、±30°、±180° × (a)(b)）
  python analysis/rotation_splits.py --splits 1 --out 資料夾    （試跑）
輸出：analysis/experiments/2026-12-16_07_旋轉增強_多組日期/結果.csv、總結.txt
"""
import argparse
import csv
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

from cnn_common import BASE, BATCH, EPOCHS, LABELS_ALL, LR, CNN1D, build_clips
from learning_curves import XYZ, rotate
from run_experiments import BIAS_LABEL, KINDS, pick_one_per_day, random_split, read_files

REF = BASE / 'experiments' / '2026-12-11_03_帶偏實驗_全部資料' / '補充檢查_隨機切分.csv'
OUT = BASE / 'experiments' / '2026-12-16_07_旋轉增強_多組日期'
ANGLES = (0, 30, 180)
NAME = {0: '不旋轉', 30: '旋轉 ±30°', 180: '旋轉 ±180°'}
FIELDS = ['split', 'kind', 'angle', 'train_acc', 'test_acc'] + [f'recall_{lb}' for lb in LABELS_ALL] + ['test_ids']


def train_predict(Xtr, ytr, Xte, groups, angle, seed):
    """和 cnn_common.train_eval 相同，只多了 angle > 0 時的旋轉。回傳（訓練準確率, 測試預測）。"""
    torch.manual_seed(seed)
    np.random.seed(seed)
    mu = Xtr.mean(axis=(0, 2), keepdims=True)
    sd = Xtr.std(axis=(0, 2), keepdims=True) + 1e-6
    Xtr_t, Xte_t = torch.from_numpy((Xtr - mu) / sd), torch.from_numpy((Xte - mu) / sd)
    raw, mu_t, sd_t, ytr_t = map(torch.from_numpy, (Xtr, mu, sd, ytr))
    n_cls = len(LABELS_ALL)
    model = CNN1D(Xtr.shape[1], n_cls)
    counts = np.bincount(ytr, minlength=n_cls).astype(np.float32)
    lossf = nn.CrossEntropyLoss(weight=torch.from_numpy(counts.sum() / (n_cls * np.maximum(counts, 1))))
    opt = torch.optim.Adam(model.parameters(), lr=LR)
    g = torch.Generator().manual_seed(seed)
    for _ in range(EPOCHS):
        model.train()
        for idx in torch.randperm(len(ytr_t), generator=g).split(BATCH):
            xb = (rotate(raw[idx], groups, angle, g) - mu_t) / sd_t if angle else Xtr_t[idx]
            opt.zero_grad()
            lossf(model(xb), ytr_t[idx]).backward()
            opt.step()
    model.eval()
    with torch.no_grad():
        return float((model(Xtr_t).argmax(1) == ytr_t).float().mean()), model(Xte_t).argmax(1).numpy()


def summarize(rows, n_splits, ref):
    get = lambda k, a, m: np.array([float(r[m]) for r in sorted(rows, key=lambda r: int(r['split']))
                                    if r['kind'] == k and int(r['angle']) == a])
    se = lambda d: d.std(ddof=1) / len(d) ** .5 if len(d) > 1 else float('nan')
    L = [f'===== 實驗七 旋轉增強｜{n_splits} 組隨機測試日期（每動作 3 天），平均（標準差） =====',
         '落差 = 訓練 − 測試；差值為同一組切分、同一 seed 成對比較']
    for kind, (_, kname) in KINDS.items():
        L += ['', kname]
        base = get(kind, 0, 'test_acc')
        for a in ANGLES:
            tr, te = get(kind, a, 'train_acc'), get(kind, a, 'test_acc')
            L.append(f'  {NAME[a]}：訓練 {tr.mean():.2%}，測試 {te.mean():.2%}（{te.std():.2%}），最差一組 {te.min():.2%}，'
                     f'落差 {(tr - te).mean() * 100:.1f} 個百分點')
            L.append('    recall：' + '、'.join(
                f'{lb} {get(kind, a, "recall_" + lb).mean():.2%}（{get(kind, a, "recall_" + lb).std():.2%}）' for lb in LABELS_ALL))
            if a:
                d = te - base
                L.append(f'    比不旋轉 {d.mean() * 100:+.2f} 個百分點（標準誤 {se(d) * 100:.2f}；'
                         f'上升 {(d > 0).sum()}、持平 {(d == 0).sum()}、下降 {(d < 0).sum()} 組）')
        d = get(kind, 30, 'test_acc') - get(kind, 180, 'test_acc')
        L.append(f'  ±30° 比 ±180° {d.mean() * 100:+.2f} 個百分點（標準誤 {se(d) * 100:.2f}；'
                 f'較高 {(d > 0).sum()}、較低 {(d < 0).sum()} 組）')
        old = np.array([float(ref[n, KINDS[kind][0]]['acc']) for n in range(n_splits)])
        L.append(f'  核對：不旋轉與 2026-12-11 補充檢查的準確率，最大差 {np.abs(base - old).max() * 100:.2f} 個百分點')
    return '\n'.join(L) + '\n'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--splits', type=int, default=20)
    ap.add_argument('--out', type=Path, default=OUT)
    args = ap.parse_args()
    if (args.out / '總結.txt').exists():
        raise SystemExit(f'已完成，拒絕覆寫：{args.out}')
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / '結果.csv'

    with open(REF, encoding='utf-8-sig', newline='') as f:
        ref = {(int(r['split']), r['kind']): r for r in csv.DictReader(f) if r['group'] == 'one_per_day'}
    files = read_files()
    clips, _ = build_clips()
    one = pick_one_per_day(files)
    per_day = Counter(v[:2] for v in files.values())
    locked = {s for s in one if files[s][0] == BIAS_LABEL and per_day[files[s][:2]] > 1}

    rows = []
    if path.exists():
        with open(path, encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        print(f'接續：已有 {len(rows)} 筆')
    else:
        with open(path, 'w', encoding='utf-8-sig', newline='') as f:
            csv.DictWriter(f, FIELDS).writeheader()
    done = {(int(r['split']), r['kind'], int(r['angle'])) for r in rows}

    rng = random.Random(0)
    for n in range(args.splits):
        test = random_split(files, one, locked, rng)
        ids = ' '.join(sorted(test))
        assert ids == ref[n, 'a_raw']['test_ids'], f'第 {n} 組測試檔案與補充檢查不同'
        tr = [c for c in clips if c['id'] in one - test]
        te = [c for c in clips if c['id'] in test]
        assert not {(c['label'], c['date']) for c in tr} & {(c['label'], c['date']) for c in te}, '日期重疊'
        y = lambda cs: np.array([LABELS_ALL.index(c['label']) for c in cs], dtype=np.int64)
        yte = y(te)
        for kind in KINDS:
            X = lambda cs: np.stack([c[kind] for c in cs]).astype(np.float32)
            for a in ANGLES:
                if (n, kind, a) in done:
                    continue
                t0 = time.time()
                tr_acc, pred = train_predict(X(tr), y(tr), X(te), XYZ[kind], a, n)
                row = {'split': n, 'kind': kind, 'angle': a, 'train_acc': tr_acc, 'test_acc': float((pred == yte).mean()),
                       **{f'recall_{lb}': float((pred[yte == k] == k).mean()) for k, lb in enumerate(LABELS_ALL)},
                       'test_ids': ids}
                rows.append(row)
                with open(path, 'a', encoding='utf-8', newline='') as f:
                    csv.DictWriter(f, FIELDS).writerow(row)
                print(f'切分 {n + 1}/{args.splits} {kind} {NAME[a]}：測試 {row["test_acc"]:.2%}（{time.time() - t0:.0f} 秒）', flush=True)

    text = summarize(rows, args.splits, ref)
    (args.out / '總結.txt').write_text(text, encoding='utf-8')
    print(text)


if __name__ == '__main__':
    main()
