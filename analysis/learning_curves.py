#!/usr/bin/env python3
"""實驗六之一：學習曲線（每個 epoch 的訓練／驗證 accuracy 與 loss），用來檢查 overfitting。

資料與切分：
  - 沿用實驗一「一天一筆」的訓練／測試檔案（從實驗一資料夾的 a_raw.json 讀，不重新挑）
  - 從實驗一的訓練檔案中，每個動作再抽 1 個檔案（= 1 天）當驗證集 → 訓練 5 天、驗證 1 天、測試 3 天
  - 驗證、測試都以日期為單位，同一天不會同時出現在兩邊
模型、標準化、類別加權、batch、學習率都沿用 cnn_common.py，只改 Dropout 比例與 epoch 數。

曲線上的數值：
  - 每個 epoch 結束後，用 eval 模式（關閉 Dropout）對「整個訓練集」與「整個驗證集」計算
  - loss 為一般 cross entropy（不加類別權重），兩條線可直接比較
  - 線 = 5 個 seed 的平均，淡色帶 = 5 個 seed 的最小～最大
測試集只在最後一個 epoch 算一次，寫在 txt 裡參考，不畫在圖上。

旋轉增強（--rotate 角度，Data Augmentation）：
  只在訓練時、每個 batch 對每個片段的 (gFx, gFy, gFz) 乘上一個隨機 3D 旋轉矩陣，模擬手機擺法不同。
  旋轉軸隨機、角度在 ±角度 之間均勻抽（180 = 任意角度）。gFTotal 是向量長度，旋轉後不變，所以不動。
  (b) 的 mean、sum 都是線性運算：先轉原始資料再算 mean/sum，等於直接轉 mean/sum 的 xyz，所以結果完全一致。
  驗證、測試資料不旋轉。旋轉在標準化之前做。

其他避免 overfitting 的方法（一次只改一個，其餘與原本相同）：
  --weight-decay W   L2 regularization：Adam 的 weight_decay（把 W·w 加進梯度，等於 loss 加上 W/2·Σw²）
  --l1 λ             L1 regularization：loss 加上 λ·Σ|w|（只算卷積與全連接層的權重，不含 bias、BatchNorm）
  --channels 8,16,16 較簡單的模型：各卷積層的通道數（預設 32,64,64 = 原本的 CNN1D；32 = 只剩一層）
                     結構和 CNN1D 相同：kernel 5 + BatchNorm + ReLU，除了最後一層外都接 MaxPool(2)
  --early-stop P     Early Stopping：驗證 loss 連續 P 個 epoch 沒有創新低就停，並換回驗證 loss 最低那個 epoch 的權重
                     各 seed 停的時間不同，圖上後段的平均線只由還在跑的 seed 計算
txt 裡的「訓練／測試準確率」都是用「最後拿來預測的那個模型」算的（有 Early Stopping 時就是換回去的最佳權重）。

用法：
  python analysis/learning_curves.py --dropout 0.3          （原本的模型）
  python analysis/learning_curves.py --dropout 0.5
  python analysis/learning_curves.py --rotate 180           （旋轉增強：任意角度）
  python analysis/learning_curves.py --rotate 30            （旋轉增強：±30°）
輸出：analysis/experiments/2026-12-15_06_overfitting/學習曲線_dropout{p}[_旋轉{角度}].png / .csv / .txt
輸出檔已存在時拒絕執行。
"""
import argparse
import warnings
import csv
import json
import random

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
from matplotlib import font_manager

from cnn_common import BASE, BATCH, LABELS_ALL, LR, CNN1D, build_clips

EXP1 = BASE / 'experiments' / '2026-12-11_02_主要實驗_一天一筆' / 'a_raw.json'
OUT = BASE / 'experiments' / '2026-12-15_06_overfitting'
KINDS = {'raw': '(a) 原始資料', 'proc': '(b) 處理後資料'}


def set_chinese_font():
    names = {f.name for f in font_manager.fontManager.ttflist}
    for name in ('PingFang TC', 'Heiti TC', 'Arial Unicode MS'):
        if name in names:
            plt.rcParams['font.family'] = name
            plt.rcParams['axes.unicode_minus'] = False
            return name
    return None


XYZ = {'raw': [[0, 1, 2]], 'proc': [[0, 1, 2], [4, 5, 6]]}   # 需要一起旋轉的通道（(b)：mean 的 xyz、sum 的 xyz）


def random_rotation(n, max_deg, g):
    """n 個隨機旋轉矩陣 [n,3,3]：隨機單位旋轉軸 + 角度 ∈ [-max_deg, max_deg]（Rodrigues 公式）。"""
    axis = torch.randn(n, 3, generator=g)
    axis = axis / axis.norm(dim=1, keepdim=True)
    ang = (torch.rand(n, generator=g) * 2 - 1) * np.deg2rad(max_deg)
    K = torch.zeros(n, 3, 3)
    K[:, 0, 1], K[:, 0, 2], K[:, 1, 2] = -axis[:, 2], axis[:, 1], -axis[:, 0]
    K = K - K.transpose(1, 2)
    s, c = torch.sin(ang)[:, None, None], torch.cos(ang)[:, None, None]
    return torch.eye(3) + s * K + (1 - c) * (K @ K)


def rotate(X, groups, max_deg, g):
    """X: [n, 通道, 時間]（未標準化）。同一片段的各組 xyz 用同一個旋轉矩陣。"""
    R = random_rotation(len(X), max_deg, g)
    X = X.clone()
    for ch in groups:
        X[:, ch, :] = R @ X[:, ch, :]
    return X


class SimpleCNN(nn.Module):
    """和 CNN1D 同樣結構，但通道數／層數可調。"""

    def __init__(self, in_ch, n_cls, channels, dropout):
        super().__init__()
        layers, prev = [], in_ch
        for k, ch in enumerate(channels):
            layers += [nn.Conv1d(prev, ch, kernel_size=5, padding=2), nn.BatchNorm1d(ch), nn.ReLU()]
            if k < len(channels) - 1:
                layers.append(nn.MaxPool1d(2))
            prev = ch
        self.net = nn.Sequential(*layers, nn.AdaptiveAvgPool1d(1), nn.Flatten(),
                                 nn.Dropout(dropout), nn.Linear(prev, n_cls))

    def forward(self, x):
        return self.net(x)


DEFAULT_CHANNELS = (32, 64, 64)


def build_model(in_ch, channels, dropout):
    if tuple(channels) == DEFAULT_CHANNELS:
        model = CNN1D(in_ch, len(LABELS_ALL))      # 原本的模型，保證與之前的實驗完全相同
        for m in model.modules():
            if isinstance(m, nn.Dropout):
                m.p = dropout
        return model
    return SimpleCNN(in_ch, len(LABELS_ALL), channels, dropout)


def evaluate(model, X, y):
    model.eval()
    with torch.no_grad():
        out = model(X)
        return float(nn.functional.cross_entropy(out, y)), float((out.argmax(1) == y).float().mean())


def train_curve(Xtr, ytr, Xva, yva, Xte, yte, dropout, epochs, seed, rot_deg=0, rot_groups=(),
                channels=DEFAULT_CHANNELS, weight_decay=0.0, l1=0.0, patience=0):
    torch.manual_seed(seed)
    np.random.seed(seed)
    mu = Xtr.mean(axis=(0, 2), keepdims=True)
    sd = Xtr.std(axis=(0, 2), keepdims=True) + 1e-6
    T = lambda X: torch.from_numpy((X - mu) / sd)
    Xtr_t, Xva_t, Xte_t = T(Xtr), T(Xva), T(Xte)
    Xtr_raw, mu_t, sd_t = torch.from_numpy(Xtr), torch.from_numpy(mu), torch.from_numpy(sd)
    ytr_t, yva_t, yte_t = map(torch.from_numpy, (ytr, yva, yte))

    model = build_model(Xtr.shape[1], channels, dropout)
    counts = np.bincount(ytr, minlength=len(LABELS_ALL)).astype(np.float32)
    weight = torch.from_numpy(counts.sum() / (len(LABELS_ALL) * np.maximum(counts, 1)))
    lossf = nn.CrossEntropyLoss(weight=weight)
    opt = torch.optim.Adam(model.parameters(), lr=LR, weight_decay=weight_decay)
    l1_params = [p for m in model.modules() if isinstance(m, (nn.Conv1d, nn.Linear)) for p in [m.weight]]
    g = torch.Generator().manual_seed(seed)
    hist = []
    best_loss, best_state, best_ep = float('inf'), None, 0
    for ep in range(epochs):
        model.train()
        for idx in torch.randperm(len(ytr_t), generator=g).split(BATCH):
            opt.zero_grad()
            xb = Xtr_t[idx] if not rot_deg else (rotate(Xtr_raw[idx], rot_groups, rot_deg, g) - mu_t) / sd_t
            loss = lossf(model(xb), ytr_t[idx])
            if l1:
                loss = loss + l1 * sum(p.abs().sum() for p in l1_params)
            loss.backward()
            opt.step()
        hist.append(evaluate(model, Xtr_t, ytr_t) + evaluate(model, Xva_t, yva_t))
        if patience:
            if hist[-1][2] < best_loss:
                best_loss, best_ep = hist[-1][2], ep
                best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
            elif ep - best_ep >= patience:
                break
    if patience:
        model.load_state_dict(best_state)
    stop = len(hist)
    hist += [(np.nan,) * 4] * (epochs - stop)
    model.eval()
    with torch.no_grad():
        pred = model(Xte_t).argmax(1).numpy()
    info = {'stop_epoch': stop, 'best_epoch': best_ep + 1 if patience else stop,
            'train_acc': evaluate(model, Xtr_t, ytr_t)[1],
            'n_params': sum(p.numel() for p in model.parameters())}
    # hist: [epoch, (tr_loss, tr_acc, va_loss, va_acc)]，提早停的部分為 NaN；pred：最後拿來預測的模型的測試預測
    return np.array(hist), pred, info


def main():
    warnings.filterwarnings('ignore', message='(Mean of empty slice|All-NaN slice)')   # Early Stopping 後段全為 NaN 屬正常
    ap = argparse.ArgumentParser()
    ap.add_argument('--dropout', type=float, default=0.3)
    ap.add_argument('--epochs', type=int, default=50)
    ap.add_argument('--repeats', type=int, default=5)
    ap.add_argument('--rotate', type=float, default=0, help='旋轉增強的最大角度（0 = 不旋轉，180 = 任意角度）')
    ap.add_argument('--weight-decay', type=float, default=0, help='L2：Adam weight_decay')
    ap.add_argument('--l1', type=float, default=0, help='L1：loss 加上 λ·Σ|w|')
    ap.add_argument('--channels', default='32,64,64', help='各卷積層通道數，例如 8,16,16 或 32')
    ap.add_argument('--early-stop', type=int, default=0, metavar='P', help='Early Stopping 的 patience（0 = 不使用）')
    ap.add_argument('--val-seed', type=int, default=0, help='抽驗證檔案的亂數種子')
    args = ap.parse_args()

    channels = tuple(int(c) for c in args.channels.split(','))
    extra = [(args.rotate, f'_旋轉{args.rotate:g}', f'旋轉增強 ±{args.rotate:g}°'),
             (args.weight_decay, f'_L2-{args.weight_decay:g}', f'L2 weight decay {args.weight_decay:g}'),
             (args.l1, f'_L1-{args.l1:g}', f'L1 λ={args.l1:g}'),
             (channels != DEFAULT_CHANNELS, '_通道' + '-'.join(map(str, channels)), '通道 ' + '/'.join(map(str, channels))),
             (args.early_stop, f'_早停{args.early_stop}', f'Early Stopping patience {args.early_stop}')]
    stem = f'學習曲線_dropout{args.dropout:g}' + ''.join(s for on, s, _ in extra if on)
    path = lambda ext: OUT / (stem + ext)   # 不用 with_suffix：檔名裡的 0.3 會被當成副檔名
    for ext in ('.png', '.csv', '.txt'):
        if path(ext).exists():
            raise SystemExit(f'已存在，拒絕覆寫：{path(ext)}')

    ref = json.loads(EXP1.read_text(encoding='utf-8'))
    clips, _ = build_clips()
    label_of = {c['id']: c['label'] for c in clips}
    rng = random.Random(args.val_seed)
    val = {rng.choice(sorted(i for i in ref['train_ids'] if label_of[i] == lb)) for lb in LABELS_ALL}
    train = set(ref['train_ids']) - val
    test = set(ref['test_ids'])
    sets = {n: [c for c in clips if c['id'] in ids] for n, ids in (('tr', train), ('va', val), ('te', test))}
    days = {n: {(c['label'], c['date']) for c in cs} for n, cs in sets.items()}
    assert not (days['tr'] & days['va'] or days['tr'] & days['te'] or days['va'] & days['te']), '日期重疊'

    y = lambda cs: np.array([LABELS_ALL.index(c['label']) for c in cs], dtype=np.int64)
    aug = '、'.join(d for on, _, d in extra if on) or '原本設定'
    L = [f'===== 學習曲線｜Dropout {args.dropout:g}｜{aug}｜{args.epochs} epochs × {args.repeats} seeds =====']
    for name, key in (('訓練', 'tr'), ('驗證', 'va'), ('測試', 'te')):
        ids = train if key == 'tr' else val if key == 'va' else test
        L.append(f'{name}（{len(sets[key])} 片段）：' + ', '.join(
            f'{label_of[i]} {i}' for i in sorted(ids, key=lambda i: (LABELS_ALL.index(label_of[i]), i))))
    L.append('')

    font = set_chinese_font()
    plt.rcParams.update({'font.size': 13})
    fig, axes = plt.subplots(2, 2, figsize=(14, 10), facecolor='white')
    rows = []
    for r, (kind, kname) in enumerate(KINDS.items()):
        X = lambda cs: np.stack([c[kind] for c in cs]).astype(np.float32)
        hs, tests, infos = [], [], []
        yte = y(sets['te'])
        cm = np.zeros((3, 3), dtype=int)
        for seed in range(args.repeats):
            h, pred, info = train_curve(X(sets['tr']), y(sets['tr']), X(sets['va']), y(sets['va']),
                                        X(sets['te']), yte, args.dropout, args.epochs, seed,
                                        args.rotate, XYZ[kind], channels, args.weight_decay, args.l1,
                                        args.early_stop)
            hs.append(h)
            infos.append(info)
            tests.append(float((pred == yte).mean()))
            for t, q in zip(yte, pred):
                cm[t, q] += 1
            print(f'{kname} seed={seed} 完成', flush=True)
        H = np.stack(hs)                      # [seed, epoch, 4]
        mean = np.nanmean(H, 0)
        ep = np.arange(1, args.epochs + 1)
        for e in range(args.epochs):
            rows.append({'data': kind, 'epoch': e + 1,
                         **{f'{k}_mean': round(float(mean[e, j]), 5)
                            for j, k in enumerate(('train_loss', 'train_acc', 'val_loss', 'val_acc'))}})
        best = int(np.nanargmin(mean[:, 2]))
        for c, (j_tr, j_va, title, ylab) in enumerate(((1, 3, 'Training and validation accuracy', 'accuracy'),
                                                       (0, 2, 'Training and validation loss', 'loss'))):
            ax = axes[r, c]
            for j, name, color in ((j_tr, 'train', 'tab:blue'), (j_va, 'validation', 'tab:red')):
                ax.plot(ep, mean[:, j], color=color, label=name, lw=2)
                ax.fill_between(ep, np.nanmin(H[:, :, j], 0), np.nanmax(H[:, :, j], 0), color=color, alpha=0.15)
            if args.early_stop:
                for inf in infos:
                    ax.axvline(inf['stop_epoch'], color='black', ls=':', lw=1)
            else:
                ax.axvline(best + 1, color='gray', ls='--', lw=1)
            ax.set_title(f'{kname}｜{title}')
            ax.set_xlabel('epoch')
            ax.set_ylabel(ylab)
            ax.grid(alpha=0.4)
            ax.legend(loc='best')
        last = [int(np.flatnonzero(~np.isnan(h[:, 0]))[-1]) for h in hs]
        L += [f'{kname}（參數量 {infos[0]["n_params"]:,}）',
              f'  拿來預測的模型：訓練準確率 {np.mean([i["train_acc"] for i in infos]):.2%}、'
              f'測試準確率 {np.mean(tests):.2%}（標準差 {np.std(tests):.2%}）；'
              f'落差 {(np.mean([i["train_acc"] for i in infos]) - np.mean(tests)) * 100:.1f} 個百分點',
              (f'  Early Stopping：各 seed 停在第 {[i["stop_epoch"] for i in infos]} 個 epoch，'
               f'換回第 {[i["best_epoch"] for i in infos]} 個 epoch 的權重') if args.early_stop else '',
              f'  訓練結束時（各 seed 最後一個 epoch 平均）：訓練準確率 {np.mean([h[k, 1] for h, k in zip(hs, last)]):.2%}、'
              f'驗證準確率 {np.mean([h[k, 3] for h, k in zip(hs, last)]):.2%}' if args.early_stop else
              f'  最後一個 epoch：訓練準確率 {mean[-1, 1]:.2%}、驗證準確率 {mean[-1, 3]:.2%}；'
              f'訓練 loss {mean[-1, 0]:.3f}、驗證 loss {mean[-1, 2]:.3f}',
              f'  驗證 loss 最低在第 {best + 1} 個 epoch（{mean[best, 2]:.3f}，當時驗證準確率 {mean[best, 3]:.2%}）',
              f'  第 30 個 epoch（目前設定）：訓練 {mean[29, 1]:.2%}、驗證 {mean[29, 3]:.2%}'
              if args.epochs >= 30 and not args.early_stop else '',
              '  測試 recall：' + '、'.join(f'{lb} {cm[k, k] / cm[k].sum():.2%}' for k, lb in enumerate(LABELS_ALL)),
              f'  測試混淆矩陣（{args.repeats} 次加總；列 = 真實，欄 = 預測：{" / ".join(LABELS_ALL)}）：{cm.tolist()}', '']
    fig.suptitle(f'學習曲線（Dropout {args.dropout:g}，{aug}，{args.repeats} 個 seed 平均；淡色帶 = 最小～最大；'
                 f'{"點線 = 各 seed 停止的 epoch" if args.early_stop else "虛線 = 驗證 loss 最低"}）', fontsize=15)
    fig.tight_layout()

    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(path('.png'), dpi=200, facecolor='white')
    with open(path('.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    text = '\n'.join(L) + '\n'
    path('.txt').write_text(text, encoding='utf-8')
    print(text)
    print('字型：', font, '\n已存：', path('.png'))


if __name__ == '__main__':
    main()
