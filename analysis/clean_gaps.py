#!/usr/bin/env python3
"""Read-only sources; exclusive-create outputs. Standard library only.
Segment duration = last time - first time. Gaps are never compressed.
Deleted data seconds = sum of discarded (<2s) segment durations, not gaps.
All raw CSVs are assessed and listed in gap_report.csv, but only mapping status=ok
files can qualify; removed files are reported as 已移除（mapping） and never written
to cleaned/. Counts are per file.
Edge trim: after qualification, the first and last TRIM_S seconds of each recording
(phone handling noise) are dropped from the output; segments shorter than 2 s after
trimming are dropped too. The 300 s rule is judged on the untrimmed recording.
"""
import bisect
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / 'analysis' / 'cleaned'
ZERO = D('0')
# Seconds removed from the start and the end of every recording (phone handling noise).
TRIM_S = D('10')
MIN_SEGMENT_S = D('2')


def read_csv(path):
    comments = []
    with path.open(encoding='utf-8-sig', newline='') as f:
        for line in f:
            if line.startswith('#'):
                comments.append(line)
            else:
                reader = csv.reader(io.StringIO(line + f.read()))
                header = next(reader)
                rows = [row for row in reader if row]
                break
        else:
            raise ValueError(f'{path}: no header')
    if 'time' not in header or 'segment' in header:
        raise ValueError(f'{path}: missing time or existing segment')
    if any(len(row) != len(header) for row in rows):
        raise ValueError(f'{path}: malformed row')
    return comments, header, rows


def split_segments(times):
    if not times:
        return [], []
    gaps, starts = [], [0]
    for i, t in enumerate(times):
        if not t.is_finite():
            raise ValueError('Nonfinite time')
        if not i:
            continue
        delta = t - times[i-1]
        if delta < 0:
            raise ValueError(f'Time decreases at data row {i+1}; refusing to reorder')
        if delta > D('0.5'):
            gaps.append({'before_data_row': i, 'after_data_row': i+1,
                         'before_time': str(times[i-1]), 'after_time': str(t),
                         'gap_s': str(delta)})
            starts.append(i)
    ends = starts[1:] + [len(times)]
    segments = [(sid, a, b, times[b-1]-times[a])
                for sid, (a,b) in enumerate(zip(starts, ends), 1)]
    return segments, gaps


def trim_segments(times, segments, trim=None):
    """Restrict segments to [first time + trim, last time - trim].
    Returns (sid, a, b, duration) for segments still >= MIN_SEGMENT_S long."""
    trim = TRIM_S if trim is None else trim
    if not times:
        return []
    lo, hi = times[0] + trim, times[-1] - trim
    out = []
    for sid, a, b, _ in segments:
        a2 = bisect.bisect_left(times, lo, a, b)
        b2 = bisect.bisect_right(times, hi, a, b)
        if b2 - a2 < 1:
            continue
        duration = times[b2-1] - times[a2]
        if duration >= MIN_SEGMENT_S:
            out.append((sid, a2, b2, duration))
    return out


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


REMOVED_STATUS = '已移除（mapping）'


def classify(mapping_status, remaining):
    """Return (qualified, status text) for gap_report.csv."""
    if mapping_status != 'ok':
        return False, REMOVED_STATUS
    if remaining >= D('300'):
        return True, '合格'
    return False, f'不合格（剩餘 {remaining} 秒）'


def self_test():
    assert classify('ok', D('300')) == (True, '合格')
    assert classify('ok', D('299.9'))[0] is False
    assert classify('removed', D('500')) == (False, REMOVED_STATUS)
    assert classify('', D('500')) == (False, REMOVED_STATUS)
    segments, gaps = split_segments(list(map(D, ['0','0.5','1','1.5','2','2.501','3.001','3.501','4.001','4.501','5.002'])))
    assert len(gaps) == 2
    assert [s[3] for s in segments] == [D('2'), D('2'), D('0')]
    assert [s[0] for s in segments if s[3] >= 2] == [1,2]
    assert split_segments([]) == ([], [])
    assert split_segments([D('1')])[0][0][3] == 0
    assert sum((s[3] for s in split_segments(list(map(D,['0','0.1','0.1','0.2'])))[0]), ZERO) == D('0.2')
    # Trim: 0..40 s at 0.1 s steps, gap 15.0->15.6 splits it into [0,15] and [15.6,40].
    tt = [D(i)/10 for i in range(151)] + [D('15.6') + D(i)/10 for i in range(245)]
    segs, _ = split_segments(tt)
    assert len(segs) == 2
    trimmed = trim_segments(tt, segs, D('10'))
    assert [(s[0], tt[s[1]], tt[s[2]-1]) for s in trimmed] == [(1, D(10), D(15)), (2, D('15.6'), D(30))]
    assert trim_segments(tt, segs, D('14')) == [(2, 151, 256, D('10.4'))]   # segment 1 left with 1 s -> dropped
    assert trim_segments(tt, segs, D('0')) == segs
    try:
        split_segments([D('1'), D('0')])
    except ValueError:
        pass
    else:
        raise AssertionError('decreasing timestamps not rejected')


def main():
    self_test()
    files = sorted((BASE / 'raw').glob('*.csv'))
    if not files:
        raise ValueError('No raw CSV files')
    targets = [OUT / p.name for p in files] + [OUT / 'gap_report.csv', OUT / 'label_summary.csv']
    existing = [str(p) for p in targets if p.exists()]
    if existing:
        raise FileExistsError('Refusing to overwrite: ' + ', '.join(existing))
    source_paths = files + [BASE / 'mapping.csv']
    before = {p: digest(p) for p in source_paths}
    with (BASE / 'mapping.csv').open(encoding='utf-8-sig', newline='') as f:
        mapping_rows = list(csv.DictReader(f))
    mapping = {r['id']: r for r in mapping_rows}
    assert len(mapping) == len(mapping_rows), 'Duplicate mapping IDs'
    results = []
    # Validate every input before creating any output.
    for path in files:
        meta = mapping[path.stem]
        date = datetime.fromisoformat(meta['record_start']).date().isoformat()
        comments, header, rows = read_csv(path)
        times = [D(row[header.index('time')]) for row in rows]
        segments, gaps = split_segments(times)
        keep = [s for s in segments if s[3] >= D('2')]
        removed = sum((s[3] for s in segments if s[3] < D('2')), ZERO)
        remaining = sum((s[3] for s in keep), ZERO)
        gap_seconds = sum((D(g['gap_s']) for g in gaps), ZERO)
        span = times[-1]-times[0] if times else ZERO
        assert span == remaining + removed + gap_seconds
        good, status = classify(meta['status'].strip(), remaining)
        keep = trim_segments(times, keep)
        trimmed_remaining = sum((s[3] for s in keep), ZERO)
        report = {'id': path.stem, 'label': meta['label'], 'date': date,
                  'gap 數量': len(gaps), '每個 gap 的位置與長度': json.dumps(gaps, ensure_ascii=False),
                  '刪除的資料秒數': str(removed), '剩餘總秒數': str(remaining),
                  'status': status,
                  'gap 總秒數': str(gap_seconds), '原始跨度秒數': str(span),
                  '保留 segment 數': len(keep), '刪除 segment 數': len(segments)-len(keep),
                  '刪除列數': sum(b-a for _,a,b,d in segments if d < D('2')),
                  '頭尾各裁切秒數': str(TRIM_S), '裁切後剩餘秒數': str(trimmed_remaining),
                  '輸出列數': sum(b-a for _,a,b,_ in keep) if good else 0}
        results.append((path, comments, header, rows, keep, good, report))
    OUT.mkdir(parents=True, exist_ok=True)
    for path, comments, header, rows, keep, good, report in results:
        if not good:
            continue
        with (OUT / path.name).open('x', encoding='utf-8', newline='') as f:
            f.writelines(comments)
            writer = csv.writer(f)
            writer.writerow(header + ['segment'])
            for sid,a,b,_ in keep:
                writer.writerows(row + [sid] for row in rows[a:b])
        # Verify every output field against its original source row.
        _, out_header, out_rows = read_output(OUT / path.name)
        assert out_header == header + ['segment']
        expected = (row + [str(sid)] for sid,a,b,_ in keep for row in rows[a:b])
        assert len(out_rows) == report['輸出列數']
        assert all(actual == original for actual, original in zip(out_rows, expected))
    reports = [r[-1] for r in results]
    write_table(OUT / 'gap_report.csv', reports)
    groups = {label: {'count': 0, 'dates': set()} for label in ['走路','腳踏車','大眾運輸']}
    for r in reports:
        if r['status'] == '合格':
            g = groups.setdefault(r['label'], {'count': 0, 'dates': set()})
            g['count'] += 1
            g['dates'].add(r['date'])
    summary = [{'label': label, '合格檔案數': g['count'], '合格的不同日期數': len(g['dates']),
                '距離9日期還差': max(0,9-len(g['dates'])), '日期': ';'.join(sorted(g['dates']))}
               for label,g in groups.items()]
    write_table(OUT / 'label_summary.csv', summary)
    assert all(digest(p) == h for p,h in before.items()), 'Source changed'
    assert len(reports) == len(files)
    assert {p.name for p in OUT.glob('S*.csv')} == {p.name for p,_,_,_,_,good,_ in results if good}
    not_ok = {i for i, r in mapping.items() if r['status'].strip() != 'ok'}
    assert not ({p.stem for p in OUT.glob('S*.csv')} & not_ok), 'Removed file written to cleaned/'
    for filename, expected in [('gap_report.csv',reports), ('label_summary.csv',summary)]:
        with (OUT / filename).open(encoding='utf-8-sig',newline='') as f:
            assert list(csv.DictReader(f)) == [{k:str(v) for k,v in r.items()} for r in expected]
    hashes = defaultdict(list)
    for p in files:
        hashes[before[p]].append(p.stem)
    print(json.dumps({'files': reports, 'summary': summary,
                      'identical_source_files': [v for v in hashes.values() if len(v)>1],
                      'verification': {'input_files':len(files), 'qualified_files':sum(r['status']=='合格' for r in reports),
                                       'source_hashes_unchanged':True, 'output_rows_verified':True, 'self_tests_passed':True}},
                     ensure_ascii=False, indent=2))


def read_output(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        lines = [line for line in f if not line.startswith('#')]
    reader = csv.reader(lines)
    return [], next(reader), list(reader)


def write_table(path, records):
    with path.open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


if __name__ == '__main__':
    main()
