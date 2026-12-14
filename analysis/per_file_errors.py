#!/usr/bin/env python3
"""整理實驗三（去除手機方向）每個檔案答錯的情況。

兩部分：
  1. 主切分：直接讀實驗三已存的 JSON（不重新訓練），列出各資料組、(a)/(b) 每個測試檔案的答錯數。
  2. 補充檢查的 20 組隨機切分：原本只存了每組平均，沒存逐檔結果。
     這裡用同一個亂數種子重現同樣的切分、同樣的 seed，只重新訓練「一天一筆」(a)、(b)，
     並核對測試檔案與準確率和原本的 補充檢查_隨機切分.csv 完全相同，不同就停止。

用法：
  python analysis/per_file_errors.py
輸出：analysis/experiments/2026-12-14_05_逐檔答錯/（已存在時拒絕執行）
"""
import csv
import json
import random
import time
from collections import Counter, defaultdict

from cnn_common import BASE, LABELS_ALL, build_clips
from run_experiments import KINDS, evaluate, pick_one_per_day, random_split, read_files

EXP = BASE / 'experiments' / '2026-12-12_04_去除手機方向'
OUT = BASE / 'experiments' / '2026-12-14_05_逐檔答錯'
SPLITS = 20
GROUP_FILES = {'一天一筆': EXP / '一天一筆', '全部資料': EXP / '全部資料', '對照組': EXP / '全部資料'}


def fmt_wrong(c, label):
    w = {k: v for k, v in c.items() if k != label}
    return '、'.join(f'{k} {v}' for k, v in sorted(w.items(), key=lambda x: -x[1])) or '—'


def main():
    if OUT.exists():
        raise SystemExit(f'已存在，拒絕覆寫：{OUT}')
    files = read_files()
    rows, L = [], ['===== 實驗三（去除手機方向）逐檔答錯 =====', '',
                   '答錯率 = 答錯片段 ÷ 測試片段；「誤判成」為答錯片段被判成的動作與數量。', '']

    # ---- 1. 主切分（讀已存 JSON）
    L.append('一、主切分（5 個 seed 加總）')
    for g, d in GROUP_FILES.items():
        for kind, (name, title) in KINDS.items():
            p = d / (('對照組_' if g == '對照組' else '') + f'{name}.json')
            data = json.loads(p.read_text(encoding='utf-8'))
            tot = defaultdict(Counter)
            for r in data['runs']:
                for i, c in r['per_file'].items():
                    tot[i].update(c)
            L.append(f'\n  {g}｜{title}')
            for i in sorted(tot, key=lambda i: (files[i][0], i)):
                lb, n = files[i][0], sum(tot[i].values())
                wrong = n - tot[i][lb]
                L.append(f'    {i} {lb} {files[i][1]}：答錯 {wrong}/{n}（{wrong / n:.1%}）誤判成 {fmt_wrong(tot[i], lb)}')
                rows.append({'part': '主切分', 'group': g, 'kind': name, 'id': i, 'label': lb, 'date': files[i][1],
                             'times_in_test': len(data['runs']), 'n_test_clips': n, 'n_wrong': wrong,
                             'wrong_rate': round(wrong / n, 4),
                             **{f'pred_{x}': tot[i][x] for x in LABELS_ALL}})

    # ---- 2. 補充檢查：重現 20 組隨機切分（只跑一天一筆）
    with open(EXP / '全部資料' / '補充檢查_隨機切分.csv', encoding='utf-8-sig') as f:
        ref = {(int(r['split']), r['kind']): r for r in csv.DictReader(f) if r['group'] == 'one_per_day'}
    clips, _ = build_clips()
    for c in clips:                      # 實驗三：每個片段的每個通道減掉自己的平均值
        for k in KINDS:
            c[k] = c[k] - c[k].mean(axis=1, keepdims=True)
    one = pick_one_per_day(files)
    per_day = Counter(v[:2] for v in files.values())
    locked = {s for s, v in files.items() if v[0] == '大眾運輸' and per_day[v[:2]] > 1} & one
    rng = random.Random(0)
    agg = {k: defaultdict(Counter) for k in KINDS}
    times = Counter()
    split_acc = {k: defaultdict(list) for k in KINDS}    # 檔案在測試集時，那一組的整體準確率
    t0 = time.time()
    for n in range(SPLITS):
        t = random_split(files, one, locked, rng)
        for kind, (name, _) in KINDS.items():
            r0 = ref[n, name]
            if r0['test_ids'] != ' '.join(sorted(t)):
                raise SystemExit(f'第 {n} 組測試檔案與原本不同，停止')
            runs, _, _ = evaluate(clips, one - t, t, kind, [n])
            if abs(runs[0]['acc'] - float(r0['acc'])) > 1e-9:
                raise SystemExit(f'第 {n} 組 {name} 準確率 {runs[0]["acc"]} 與原本 {r0["acc"]} 不同，停止')
            for i, c in runs[0]['per_file'].items():
                agg[kind][i].update(c)
                split_acc[kind][i].append(runs[0]['acc'])
        times.update(t)
        print(f'隨機切分 {n + 1}/{SPLITS} 完成並核對一致（{time.time() - t0:.0f} 秒）', flush=True)

    L += ['', '', f'二、補充檢查：{SPLITS} 組隨機切分（一天一筆；已核對測試檔案與準確率和原本完全相同）',
          '「被抽到 k 次」= 該檔案在幾組中當測試資料；「所在組平均準確率」= 那幾組的整體片段準確率平均。']
    for kind, (name, title) in KINDS.items():
        L.append(f'\n  {title}（依答錯率由高到低）')
        tot = agg[kind]
        for i in sorted(tot, key=lambda i: -(1 - tot[i][files[i][0]] / sum(tot[i].values()))):
            lb, nclip = files[i][0], sum(tot[i].values())
            wrong = nclip - tot[i][lb]
            sa = sum(split_acc[kind][i]) / len(split_acc[kind][i])
            L.append(f'    {i} {lb} {files[i][1]}：被抽到 {times[i]} 次，答錯 {wrong}/{nclip}（{wrong / nclip:.1%}）'
                     f'誤判成 {fmt_wrong(tot[i], lb)}；所在組平均準確率 {sa:.1%}')
            rows.append({'part': '隨機切分', 'group': '一天一筆', 'kind': name, 'id': i, 'label': lb,
                         'date': files[i][1], 'times_in_test': times[i], 'n_test_clips': nclip, 'n_wrong': wrong,
                         'wrong_rate': round(wrong / nclip, 4), **{f'pred_{x}': tot[i][x] for x in LABELS_ALL}})
    never = sorted(one - set(times))
    if never:
        L.append(f'\n  20 組中從未當過測試資料：{" ".join(never)}（大眾運輸單日多筆，固定放訓練集）')

    text = '\n'.join(L) + '\n'
    print(text)
    OUT.mkdir(parents=True)
    (OUT / '逐檔答錯.txt').write_text(text, encoding='utf-8')
    with open(OUT / '逐檔答錯.csv', 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print('結果已存到：', OUT)


if __name__ == '__main__':
    main()
