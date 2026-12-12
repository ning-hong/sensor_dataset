#!/usr/bin/env python3
"""實驗一（主要：一天一筆）與實驗二（帶偏：全部合法資料）。

模型、片段、標準化、類別加權、訓練參數全部沿用 cnn_common.py，這裡只決定「用哪些檔案」和「怎麼切」。
所有資料都來自 analysis/cleaned/（a）與 analysis/processed/（b），不直接讀 raw/。

資料組：
  one_per_day  每個動作取 9 天，每天只取裁切後最長的一筆；超過 9 天時，捨棄「當天最長那筆」最短的日期
  all          全部合格檔案
  plus_day     one_per_day + 大眾運輸多筆日的其餘檔案（對照組：只多了「單日多筆」這一個因素）

切分（以日期為單位，每個動作各自切，約 70/30）：
  - 測試檔案只從 one_per_day 挑，三個資料組共用同一組測試檔案，才能直接比較
  - 大眾運輸的多筆日固定放在訓練集，才看得出它有沒有帶偏模型
  - 主切分：測試片段比例最接近 30% 的日期組合
  - 補充：隨機抽 N 組不同的測試日期（每動作 3 天），確認結論不是剛好碰到某幾天

去除手機方向（--remove-orientation，實驗三）：
  每個片段的每個通道各自減掉該片段的平均值。手機怎麼擺會改變重力落在 gFx/gFy/gFz 的比例，
  這是片段內幾乎不變的「平均值」；減掉它之後，模型只能看晃動本身。(a)、(b) 都做同樣處理。
  測試檔案和實驗一相同（--same-test-as 指定實驗一的資料夾來核對）。

用法：
  python analysis/run_experiments.py --tag 2026-12-11      （實驗一、二）
  python analysis/run_experiments.py --tag 2026-12-12 --remove-orientation \
      --same-test-as analysis/experiments/2026-12-11_02_主要實驗_一天一筆      （實驗三）
輸出資料夾已存在時拒絕執行。
"""
import argparse
import csv
import itertools
import json
import random
from collections import Counter, defaultdict

import numpy as np

from cnn_common import (BASE, BATCH, CLEAN, CLIP_SECONDS, EPOCHS, LABELS_ALL, LR, RAW_LEN,
                        TEST_RATIO, build_clips, train_eval)

DAYS = 9
BIAS_LABEL = '大眾運輸'
KINDS = {'raw': ('a_raw', '(a) 原始資料'), 'proc': ('b_processed', '(b) 處理後資料')}


def read_files():
    """合格檔案：{id: (label, date, 裁切後秒數)}"""
    with open(CLEAN / 'gap_report.csv', encoding='utf-8-sig', newline='') as f:
        return {r['id']: (r['label'], r['date'], float(r['裁切後剩餘秒數']))
                for r in csv.DictReader(f) if r['status'] == '合格'}


def pick_one_per_day(files):
    chosen = set()
    for lb in LABELS_ALL:
        best = {}
        for sid, (label, date, sec) in sorted(files.items()):
            if label == lb and (date not in best or sec > files[best[date]][2]):
                best[date] = sid
        if len(best) < DAYS:
            raise SystemExit(f'「{lb}」只有 {len(best)} 天，不足 {DAYS} 天')
        chosen |= set(sorted(best.values(), key=lambda s: -files[s][2])[:DAYS])
    return chosen


def main_split(files, one, clips_n, locked):
    """各動作挑測試檔案，使測試片段比例最接近 30%。"""
    test = set()
    for lb in LABELS_ALL:
        ids = sorted(s for s in one if files[s][0] == lb)
        total = sum(clips_n[s] for s in ids)
        free = [s for s in ids if s not in locked]
        combos = (c for r in range(1, len(ids)) for c in itertools.combinations(free, r))
        test |= set(min(combos, key=lambda c: abs(sum(clips_n[s] for s in c) / total - TEST_RATIO)))
    return test


def random_split(files, one, locked, rng):
    test = set()
    for lb in LABELS_ALL:
        test |= set(rng.sample(sorted(s for s in one if files[s][0] == lb and s not in locked), 3))
    return test


def evaluate(clips, train_ids, test_ids, kind, seeds):
    tr = [c for c in clips if c['id'] in train_ids]
    te = [c for c in clips if c['id'] in test_ids]
    # 防洩漏：同一動作的同一天不可同時出現在訓練與測試
    assert not {(c['label'], c['date']) for c in tr} & {(c['label'], c['date']) for c in te}
    X = lambda cs: np.stack([c[kind] for c in cs]).astype(np.float32)
    y = lambda cs: np.array([LABELS_ALL.index(c['label']) for c in cs], dtype=np.int64)
    Xtr, ytr, Xte, yte = X(tr), y(tr), X(te), y(te)
    runs = []
    for seed in seeds:
        pred = train_eval(Xtr, ytr, Xte, yte, len(LABELS_ALL), seed)
        cm = np.zeros((3, 3), dtype=int)
        votes = defaultdict(Counter)
        for c, t, q in zip(te, yte, pred):
            cm[t, q] += 1
            votes[c['id']][LABELS_ALL[q]] += 1
        label = {c['id']: c['label'] for c in te}
        runs.append({'seed': seed, 'acc': float((pred == yte).mean()), 'cm': cm.tolist(),
                     'file_acc': float(np.mean([v.most_common(1)[0][0] == label[i] for i, v in votes.items()])),
                     'per_file': {i: dict(v) for i, v in sorted(votes.items())}})
    return runs, len(tr), len(te)


def summarize(runs):
    cm = np.sum([r['cm'] for r in runs], axis=0)
    acc = [r['acc'] for r in runs]
    i = LABELS_ALL.index(BIAS_LABEL)
    others = np.delete(cm, i, axis=0)
    return {'acc_mean': float(np.mean(acc)), 'acc_std': float(np.std(acc)),
            'file_acc_mean': float(np.mean([r['file_acc'] for r in runs])),
            'recall': {lb: float(cm[k, k] / cm[k].sum()) for k, lb in enumerate(LABELS_ALL)},
            # 帶偏指標：走路、腳踏車被誤判成大眾運輸的比例
            'others_as_transit': float(others[:, i].sum() / others.sum()),
            'confusion_sum': cm.tolist()}


def report(title, files, train, test, kind, runs, ntr, nte, clips_n):
    s = summarize(runs)
    L = [f'===== {title}｜{KINDS[kind][1]} =====',
         f'片段 {CLIP_SECONDS:g} 秒不重疊；訓練 {ntr}、測試 {nte}（測試佔 {nte / (ntr + nte):.0%}）', '']
    for lb in LABELS_ALL:
        for name, ids in (('訓練', train), ('測試', test)):
            sub = sorted((files[i][1], i) for i in ids if files[i][0] == lb)
            L.append(f'{lb} {name}（{sum(clips_n[i] for _, i in sub)} 片段）：'
                     + ', '.join(f'{d[5:]} {i}' for d, i in sub))
    L.append('')
    for r in runs:
        L.append(f'seed={r["seed"]}：片段準確率 {r["acc"]:.2%}，檔案多數決 {r["file_acc"]:.2%}')
    L += ['', f'片段準確率：平均 {s["acc_mean"]:.2%}（標準差 {s["acc_std"]:.2%}）',
          f'檔案多數決準確率：平均 {s["file_acc_mean"]:.2%}',
          f'走路、腳踏車被誤判成大眾運輸：{s["others_as_transit"]:.2%}', '',
          f'混淆矩陣（{len(runs)} 次加總；列 = 真實，欄 = 預測：{" / ".join(LABELS_ALL)}）']
    for k, lb in enumerate(LABELS_ALL):
        L.append(f'  {lb}：{s["confusion_sum"][k]}  recall {s["recall"][lb]:.2%}')
    L += ['', '各測試檔案的預測（全部 seed 加總）：']
    for i in sorted(test):
        tot = Counter()
        for r in runs:
            tot.update(r['per_file'][i])
        L.append(f'  {i} {files[i][0]} {files[i][1]}：{dict(tot)}')
    return '\n'.join(L) + '\n', s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tag', required=True, help='輸出資料夾的日期，例如 2026-12-11')
    ap.add_argument('--repeats', type=int, default=5)
    ap.add_argument('--splits', type=int, default=20, help='補充檢查：隨機切分幾組')
    ap.add_argument('--remove-orientation', action='store_true', help='實驗三：每個片段減掉自己的平均值')
    ap.add_argument('--same-test-as', help='核對測試檔案與這個實驗資料夾相同')
    args = ap.parse_args()

    root = BASE / 'experiments'
    if args.remove_orientation:
        d = root / f'{args.tag}_04_去除手機方向'
        out = {'one_per_day': d / '一天一筆', 'all': d / '全部資料'}
    else:
        out = {'one_per_day': root / f'{args.tag}_02_主要實驗_一天一筆',
               'all': root / f'{args.tag}_03_帶偏實驗_全部資料'}
    for d in out.values():
        if d.exists():
            raise SystemExit(f'已存在，拒絕覆寫：{d}')

    files = read_files()
    clips, skipped = build_clips()
    clips_n = Counter(c['id'] for c in clips)
    if args.remove_orientation:
        for c in clips:
            for k in KINDS:
                c[k] = c[k] - c[k].mean(axis=1, keepdims=True)
    assert set(clips_n) == set(files)
    one = pick_one_per_day(files)
    per_day = Counter(v[:2] for v in files.values())
    multi = {s for s, v in files.items() if v[0] == BIAS_LABEL and per_day[v[:2]] > 1}
    locked = multi & one
    groups = {'one_per_day': one, 'all': set(files), 'plus_day': one | multi}
    titles = {'one_per_day': '實驗一 主要實驗（一天一筆）', 'all': '實驗二 帶偏實驗（全部合法資料）',
              'plus_day': '對照組（一天一筆 + 大眾運輸單日多筆）'}
    if args.remove_orientation:
        titles = {g: '實驗三 去除手機方向｜' + t for g, t in titles.items()}
    print('略過片段：', dict(skipped))
    print('一天一筆：', sorted(one), '\n全部比它多：', sorted(set(files) - one), '\n單日多筆：', sorted(multi))

    test = main_split(files, one, clips_n, locked)
    if args.same_test_as:
        with open(f'{args.same_test_as}/a_raw.json', encoding='utf-8') as f:
            ref = json.load(f)
        if set(ref['test_ids']) != test or set(ref['train_ids']) != one - test:
            raise SystemExit(f'測試或訓練檔案與 {args.same_test_as} 不同，停止')
        print('已核對：訓練與測試檔案與', args.same_test_as, '相同')
    params = {'remove_orientation': args.remove_orientation, 'CLIP_SECONDS': CLIP_SECONDS, 'RAW_LEN': RAW_LEN, 'EPOCHS': EPOCHS, 'BATCH': BATCH, 'LR': LR,
              'repeats': args.repeats, 'splits': args.splits}
    texts, summary = {}, {}
    for g, ids in groups.items():
        for kind in KINDS:
            runs, ntr, nte = evaluate(clips, ids - test, test, kind, range(args.repeats))
            text, s = report(titles[g], files, ids - test, test, kind, runs, ntr, nte, clips_n)
            texts[g, kind] = (text, {'group': g, 'train_ids': sorted(ids - test), 'test_ids': sorted(test),
                                     'n_train': ntr, 'n_test': nte, 'params': params, 'summary': s, 'runs': runs})
            summary[g, kind] = s
            print(text, flush=True)

    # 補充檢查：換不同測試日期，三組資料在同一切分、同一 seed 下成對比較
    rng = random.Random(0)
    rob = []
    for n in range(args.splits):
        t = random_split(files, one, locked, rng)
        for kind in KINDS:
            for g, ids in groups.items():
                runs, _, _ = evaluate(clips, ids - t, t, kind, [n])
                s = summarize(runs)
                rob.append({'split': n, 'kind': KINDS[kind][0], 'group': g, 'acc': s['acc_mean'],
                            **{f'recall_{lb}': s['recall'][lb] for lb in LABELS_ALL},
                            'others_as_transit': s['others_as_transit'], 'test_ids': ' '.join(sorted(t))})
        print(f'隨機切分 {n + 1}/{args.splits}', flush=True)
    L = [f'===== 補充檢查：{args.splits} 組隨機測試日期（每動作 3 天），平均（標準差） =====']
    metrics = ['acc'] + [f'recall_{lb}' for lb in LABELS_ALL] + ['others_as_transit']
    get = lambda k, g, m: np.array([r[m] for r in rob if r['kind'] == KINDS[k][0] and r['group'] == g])
    for kind in KINDS:
        L += ['', KINDS[kind][1]]
        for g in groups:
            L.append(f'  {titles[g]}')
            for m in metrics:
                v = get(kind, g, m)
                line = f'    {m}: {v.mean():.2%}（{v.std():.2%}）'
                if g != 'one_per_day':
                    d = v - get(kind, 'one_per_day', m)
                    line += (f'；比一天一筆 {d.mean() * 100:+.2f} 個百分點'
                             f'（標準誤 {d.std(ddof=1) / len(d) ** .5 * 100:.2f}；上升 {(d > 0).sum()}、下降 {(d < 0).sum()} 組）')
                L.append(line)
    d = get('proc', 'one_per_day', 'acc') - get('raw', 'one_per_day', 'acc')
    L += ['', f'一天一筆 (b)-(a) 準確率差：{d.mean() * 100:+.2f} 個百分點（標準誤 {d.std(ddof=1) / len(d) ** .5 * 100:.2f}；'
              f'(b) 較高 {(d > 0).sum()}、較低 {(d < 0).sum()} 組）']
    robust = '\n'.join(L) + '\n'
    print(robust)

    for d in out.values():
        d.mkdir(parents=True)
    for (g, kind), (text, data) in texts.items():
        folder = out['all'] if g == 'plus_day' else out[g]
        name = ('對照組_' if g == 'plus_day' else '') + KINDS[kind][0]
        (folder / f'{name}.txt').write_text(text, encoding='utf-8')
        (folder / f'{name}.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    (out['all'] / '補充檢查_隨機切分.txt').write_text(robust, encoding='utf-8')
    with open(out['all'] / '補充檢查_隨機切分.csv', 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rob[0]))
        w.writeheader()
        w.writerows(rob)
    print('結果已存到：', *out.values(), sep='\n  ')


if __name__ == '__main__':
    main()
