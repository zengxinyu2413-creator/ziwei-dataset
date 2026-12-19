#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_local_pack.py — 在 runner 内对本地 pack 跑抽样查询基准。

对 index 前 N 个 chart_key 走 query_chart（file://），记录：
  - 首次 / 重复查询耗时（P50 / P95）
  - 单盘传输字节数
  - 解压耗时
  - 索引大小 / pack 大小
输出 JSON。
"""
import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import query_chart as qc


def _pct(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, int(len(sorted_vals) * p))
    return sorted_vals[i]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--asset', required=True)
    ap.add_argument('--pack-dir', required=True)
    ap.add_argument('--sample-n', type=int, default=100)
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)

    stem = args.asset.split('.')[0]
    idx_path = os.path.join(args.pack_dir, f'query_index_{stem}.jsonl')
    pack_name = f'{stem}.query.v1.pack'
    pack_path = os.path.join(args.pack_dir, pack_name)

    store = qc.IndexStore(cache_dir=os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'bench_cache'))
    entries = store.load('file://' + idx_path)
    keys = list(entries)[:min(args.sample_n, len(entries))]

    lat_ms = []
    bytes_list = []
    decomp_ms = []
    net_ms = []
    repeat_lat_ms = []
    errors = []

    def resolver(_name):
        return 'file://' + pack_path

    # first pass（首次）
    for k in keys:
        try:
            t0 = time.perf_counter()
            r = qc.query_chart(k, 'file://' + idx_path, resolver, store=store)
            lat_ms.append((time.perf_counter() - t0) * 1000)
            m = r['metrics']
            bytes_list.append(m['bytes_transferred'])
            decomp_ms.append(m['decompress_sec'] * 1000)
            net_ms.append(m['net_sec'] * 1000)
        except Exception as e:
            errors.append({'chart_key': k, 'error': f'{type(e).__name__}: {e}'})

    # second pass（重复查询，测稳态）
    for k in keys:
        try:
            t0 = time.perf_counter()
            qc.query_chart(k, 'file://' + idx_path, resolver, store=store)
            repeat_lat_ms.append((time.perf_counter() - t0) * 1000)
        except Exception as e:
            errors.append({'chart_key': k, 'error': f'{type(e).__name__}: {e}'})

    lat_s = sorted(lat_ms)
    rep_s = sorted(repeat_lat_ms)
    out = {
        'asset': args.asset,
        'scope': 'local-pack-bench (runner 内 file:// 模拟，无网络)',
        'sample_n': len(keys),
        'first_pass': {
            'p50_ms': round(_pct(lat_s, 0.5), 2),
            'p95_ms': round(_pct(lat_s, 0.95), 2),
            'mean_ms': round(statistics.mean(lat_ms), 2) if lat_ms else 0,
        },
        'repeat_pass': {
            'p50_ms': round(_pct(rep_s, 0.5), 2),
            'p95_ms': round(_pct(rep_s, 0.95), 2),
            'mean_ms': round(statistics.mean(repeat_lat_ms), 2) if repeat_lat_ms else 0,
        },
        'bytes_per_chart': int(statistics.mean(bytes_list)) if bytes_list else 0,
        'decompress_ms_mean': round(statistics.mean(decomp_ms), 3) if decomp_ms else 0,
        'net_ms_mean': round(statistics.mean(net_ms), 3) if net_ms else 0,
        'index_bytes': os.path.getsize(idx_path) if os.path.exists(idx_path) else 0,
        'pack_bytes': os.path.getsize(pack_path) if os.path.exists(pack_path) else 0,
        'errors': errors[:20],
        'error_count': len(errors),
    }
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    print(text)
    return 0 if not errors else 1


if __name__ == '__main__':
    sys.exit(main())
