#!/usr/bin/env python3
"""每個合格檔案的「手機方向、方向變動、晃動大小」與逐檔答錯率對照。

用來檢查答錯的檔案有什麼共同點（例如晃動大小落在相鄰動作的範圍、手機擺法不同）。
mapping.csv 的 placement 欄位是空的，所以手機擺法改從資料本身推：
  方向     整個檔案 gFx、gFy、gFz 的平均值（重力落在手機三個軸的比例，可看出手機怎麼擺）
  方向變動 每 500 筆（約 5 秒）一段，各段平均值的標準差，三軸平均（越大表示途中手機方向有變）
  晃動     每 500 筆一段，段內各軸標準差，三軸平均、再對各段平均（越大表示晃得越厲害）
答錯率取自 per_file_errors.py 的 20 組隨機切分（一天一筆）；沒當過測試資料的檔案留空。

只讀 analysis/cleaned/ 與 逐檔答錯.csv，不讀 raw/、不修改任何資料。

用法：
  python analysis/file_traits.py
輸出：analysis/experiments/2026-12-14_05_逐檔答錯/檔案特徵對照.txt、.csv（已存在時拒絕執行）
"""
import csv

import numpy as np

from cnn_common import BASE, CLEAN, LABELS_ALL

OUT = BASE / 'experiments' / '2026-12-14_05_逐檔答錯'
CHUNK = 500


def load(sid):
    with open(CLEAN / f'{sid}.csv', encoding='utf-8') as f:
        rd = csv.DictReader(line for line in f if not line.startswith('#'))
        return np.array([[float(r['gFx']), float(r['gFy']), float(r['gFz'])] for r in rd])


def main():
    out_txt, out_csv = OUT / '檔案特徵對照.txt', OUT / '檔案特徵對照.csv'
    for p in (out_txt, out_csv):
        if p.exists():
            raise SystemExit(f'已存在，拒絕覆寫：{p}')
    with open(CLEAN / 'gap_report.csv', encoding='utf-8-sig') as f:
        files = {r['id']: r for r in csv.DictReader(f) if r['status'] == '合格'}
    err = {}
    with open(OUT / '逐檔答錯.csv', encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            if r['part'] == '隨機切分':
                err.setdefault(r['id'], {})[r['kind']] = float(r['wrong_rate'])

    rows = []
    for sid, r in files.items():
        a = load(sid)
        chunks = [a[k:k + CHUNK] for k in range(0, len(a) - CHUNK, CHUNK)]
        m = a.mean(axis=0)
        e = err.get(sid, {})
        rows.append({'id': sid, 'label': r['label'], 'date': r['date'],
                     'mean_gFx': round(m[0], 3), 'mean_gFy': round(m[1], 3), 'mean_gFz': round(m[2], 3),
                     'orientation_change': round(float(np.array([c.mean(0) for c in chunks]).std(0).mean()), 3),
                     'shake': round(float(np.mean([c.std(0).mean() for c in chunks])), 3),
                     'wrong_rate_a': e.get('a_raw', ''), 'wrong_rate_b': e.get('b_processed', '')})
    rows.sort(key=lambda x: (LABELS_ALL.index(x['label']), x['date'], x['id']))

    pct = lambda v: '—' if v == '' else f'{v:.0%}'
    L = ['===== 檔案特徵對照（方向、方向變動、晃動 vs 答錯率） =====',
         f'每 {CHUNK} 筆（約 5 秒）一段計算；答錯率為 20 組隨機切分（一天一筆），— 表示沒當過測試資料。']
    for lb in LABELS_ALL:
        sub = [x for x in rows if x['label'] == lb]
        sh = [x['shake'] for x in sub]
        L += ['', f'{lb}（晃動範圍 {min(sh):.3f}～{max(sh):.3f}，中位數 {np.median(sh):.3f}）']
        for x in sub:
            L.append(f'  {x["date"][5:]} {x["id"]}  方向 x={x["mean_gFx"]:+.2f} y={x["mean_gFy"]:+.2f} '
                     f'z={x["mean_gFz"]:+.2f}  方向變動 {x["orientation_change"]:.2f}  晃動 {x["shake"]:.3f}  '
                     f'答錯 (a) {pct(x["wrong_rate_a"])} (b) {pct(x["wrong_rate_b"])}')
    text = '\n'.join(L) + '\n'
    print(text)
    out_txt.write_text(text, encoding='utf-8')
    with open(out_csv, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print('結果已存到：', out_txt, out_csv, sep='\n  ')


if __name__ == '__main__':
    main()
