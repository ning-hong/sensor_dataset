#!/usr/bin/env python3
"""Time windows [start,end), anchored to each segment's first timestamp.
Only full 0.25s windows ending <= last segment timestamp are retained.
Run --file S017.csv for a single-file preview; --all also writes processed_all.csv.
Existing identical outputs are read/reused; differing outputs are never overwritten.
Standard library only; source files are read-only.
"""
import argparse
import bisect
import csv
import hashlib
import io
import json
import math
from collections import OrderedDict
from decimal import Decimal as D
from pathlib import Path

BASE = Path(__file__).resolve().parent
CLEAN = BASE / 'cleaned'
OUT = BASE / 'processed'
MAPPING = BASE.parent / 'mapping.csv'
AXES = ['gFx', 'gFy', 'gFz', 'gFTotal']
FIELDS = ['id','label','segment','window_start','window_end','n_samples'] + [a+'_mean' for a in AXES] + [a+'_sum' for a in AXES]
# User-adjustable window parameters (seconds).
WIDTH = D('0.25')
STEP = D('0.125')
MIN_SAMPLES = 20


def bounds(times, width=None, step=None):
    width = WIDTH if width is None else width
    step = STEP if step is None else step
    if not times:
        return
    start = times[0]
    k = 0
    while start + k*step + width <= times[-1]:
        left = start + k*step
        right = left + width
        yield left, right, bisect.bisect_left(times, left), bisect.bisect_left(times, right)
        k += 1


def tests():
    assert WIDTH > 0 and STEP > 0 and isinstance(MIN_SAMPLES, int) and MIN_SAMPLES > 0
    def test_bounds(times):
        return bounds(times, D('0.25'), D('0.125'))
    t = list(map(D,['0','0.125','0.25','0.375','0.5']))
    assert [(a,b) for _,_,a,b in test_bounds(t)] == [(0,2),(1,3),(2,4)]
    assert list(test_bounds([D('0'),D('0.249')])) == []
    assert len(list(test_bounds([D('2'),D('2.25')]))) == 1
    irregular = list(map(D,['0','0.01','0.02','0.14','0.249','0.25','0.26','0.4']))
    assert [b-a for _,_,a,b in test_bounds(irregular)] == [5,4]
    assert not keep_window(0) and not keep_window(MIN_SAMPLES-1)
    assert keep_window(MIN_SAMPLES)
    assert math.fsum([1.,2.,3.])/3 == 2.


def load(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(line for line in f if not line.startswith('#'))
        if not set(['time','segment']+AXES).issubset(reader.fieldnames or []):
            raise ValueError(f'Missing columns: {path}')
        groups = OrderedDict()
        for row in reader:
            sid = row['segment']
            time = D(row['time'])
            values = [float(row[a]) for a in AXES]
            if not time.is_finite() or not all(math.isfinite(v) for v in values):
                raise ValueError(f'Nonfinite input: {path}')
            groups.setdefault(sid, []).append((time, values))
    for items in groups.values():
        if any(b[0] < a[0] for a,b in zip(items,items[1:])):
            raise ValueError(f'Decreasing time: {path}')
    return groups


def keep_window(n):
    return n >= MIN_SAMPLES


def scan_medium_gaps(paths):
    details = []
    for path in paths:
        groups = load(path)
        times = [t for items in groups.values() for t,_ in items]
        gaps = [{'before_time':str(a), 'after_time':str(b), 'gap_s':str(b-a)}
                for a,b in zip(times,times[1:]) if D('0.25') <= b-a <= D('0.5')]
        if gaps:
            details.append({'file':path.name, 'count':len(gaps), 'gaps':gaps})
    return {'range':'0.25 <= gap <= 0.5 seconds', 'files_scanned':len(paths),
            'total_gaps':sum(d['count'] for d in details), 'files':details}


def process(path, label):
    groups = load(path)
    rows, segment_counts = [], {}
    total = skipped = empty = 0
    for sid, items in groups.items():
        times = [t for t,_ in items]
        count = 0
        for start,end,a,b in bounds(times):
            n = b-a
            total += 1
            if not keep_window(n):
                skipped += 1
                empty += (n == 0)
                continue
            sums = [math.fsum(items[i][1][j] for i in range(a,b)) for j in range(4)]
            row = dict(zip(FIELDS, [path.stem,label,sid,str(start),str(end),n] + [v/n for v in sums] + sums))
            # Verify inclusion and exclusion at both window boundaries.
            assert times[a] >= start and times[b-1] < end <= times[-1]
            assert a == 0 or times[a-1] < start
            assert b == len(times) or times[b] >= end
            rows.append(row)
            count += 1
        segment_counts[sid] = count
    effective = len(rows)*STEP
    assert total == len(rows)+skipped
    stats = {'candidate_windows':total, 'skipped_windows':skipped, 'empty_windows':empty,
             'skipped_fraction':skipped/total if total else 0,
             'effective_seconds':str(effective), 'below_300_seconds':effective < D('300')}
    return rows, groups, segment_counts, stats


def serialize(rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8-sig')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--file')
    mode.add_argument('--all', action='store_true')
    args = parser.parse_args()
    tests()
    report_path = CLEAN / 'gap_report.csv'
    with report_path.open(encoding='utf-8-sig',newline='') as f:
        qualified = {r['id']:r for r in csv.DictReader(f) if r['status']=='合格'}
    # Second guard: every qualified file must still be status=ok in mapping.csv.
    with MAPPING.open(encoding='utf-8-sig',newline='') as f:
        mapping_ok = {r['id'] for r in csv.DictReader(f) if r['status'].strip()=='ok'}
    not_ok = sorted(set(qualified) - mapping_ok)
    if not_ok:
        raise ValueError(f'gap_report.csv lists non-ok files as 合格 (rerun clean_gaps.py): {not_ok}')
    if args.all:
        paths = [CLEAN / (sid+'.csv') for sid in sorted(qualified)]
    else:
        if Path(args.file).name != args.file or Path(args.file).suffix != '.csv':
            raise ValueError('Specify a CSV basename only')
        if Path(args.file).stem not in qualified:
            raise ValueError('File is not qualified')
        paths = [CLEAN / args.file]
    scan_paths = sorted(p for p in CLEAN.glob('*.csv') if p.stem in qualified)
    assert {p.stem for p in scan_paths} == set(qualified)
    originals = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in scan_paths+[report_path]}
    medium_gaps = scan_medium_gaps(scan_paths)
    payloads, all_rows, summaries = {}, [], []
    for path in paths:
        rows, groups, counts, stats = process(path, qualified[path.stem]['label'])
        payloads[OUT/path.name] = serialize(rows)
        all_rows.extend(rows)
        ns = [r['n_samples'] for r in rows]
        summaries.append({'file':path.name, 'windows':len(rows), 'windows_by_segment':counts, **stats,
                          'n_samples_min':min(ns) if ns else None,
                          'n_samples_max':max(ns) if ns else None,
                          'n_samples_mean':math.fsum(ns)/len(ns) if ns else None})
        # Independently validate every feature in the first ten windows.
        for row in rows[:10]:
            selected = [v for t,v in groups[row['segment']] if D(row['window_start']) <= t < D(row['window_end'])]
            assert len(selected) == row['n_samples']
            for j,axis in enumerate(AXES):
                expected = float(sum((D(str(v[j])) for v in selected), D(0)))
                assert math.isclose(row[axis+'_sum'],expected,rel_tol=1e-12,abs_tol=1e-12)
                assert math.isclose(row[axis+'_mean'],expected/len(selected),rel_tol=1e-12,abs_tol=1e-12)
    if args.all:
        payloads[OUT/'processed_all.csv'] = serialize(all_rows)
    # Preflight every target before any writing; never overwrite a different file.
    for path,data in payloads.items():
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f'Refusing overwrite; permission required: {path}')
    OUT.mkdir(parents=True,exist_ok=True)
    for path,data in payloads.items():
        if not path.exists():
            with path.open('xb') as f:
                f.write(data)
        assert path.read_bytes() == data
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == FIELDS
            expected_rows = all_rows if path.name=='processed_all.csv' else [r for r in all_rows if r['id']==path.stem]
            assert list(reader) == [{k:str(v) for k,v in r.items()} for r in expected_rows]
    assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in originals.items())
    print('FIRST 10 ROWS (CSV):')
    print(serialize(all_rows[:10]).decode('utf-8-sig'))
    print(json.dumps({'summary':summaries, 'medium_gap_scan':medium_gaps, 'source_hashes_unchanged':True,
                      'self_tests_passed':True, 'output_readback_verified':True,
                      'combined_created':args.all},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
