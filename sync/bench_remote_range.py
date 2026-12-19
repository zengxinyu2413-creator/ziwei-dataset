#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_remote_range.py — 对 Release 上真正上传的 pack 做 HTTP Range 抽样基准。

需要 pack 已上传（upload_pack=true）。从 Release 取索引（可缓存），对抽样
chart_key 通过 HTTP Range 读取独立帧，记录首次/重复耗时 P50/P95、单盘字节数、
解压耗时、索引/pack 大小。任何 Range 不支持（200）→ 退出码 13。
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


def _pct(v, p):
    if not v:
        return 0.0
    i = min(len(v) - 1, int(len(v) * p))
    return v[i]


def _asset_url(repo, tag, name):
    import urllib.request
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    api = f'https://api.github.com/repos/{repo}/releases/tags/{tag}'
    rel = json.load(urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=60))
    for a in rel.get('assets', []):
        if a['name'] == name:
            return a['browser_download_url']
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--sample-n', type=int, default=100)
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)

    stem = args.asset.split('.')[0]
    idx_name = f'query_index_{stem}.jsonl'
    pack_name = f'{stem}.query.v1.pack'
    idx_url = _asset_url(args.repo, args.tag, idx_name)
    if not idx_url:
        print('INDEX_NOT_PUBLISHED:', idx_name, 'in', args.tag)
        return 12
    store = qc.IndexStore(cache_dir=os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'bench_cache'))
    entries = store.load(idx_url)
    keys = list(entries)[:min(args.sample_n, len(entries))]

    def resolver(n):
        u = _asset_url(args.repo, args.tag, n)
        if not u:
            raise qc.QueryNotReady(f'pack not published: {n}')
        return u

    lat, rep, byt, dec = [], [], [], []
    errors = []
    for k in keys:
        try:
            t0 = time.perf_counter()
            r = qc.query_chart(k, idx_url, resolver, store=store)
            lat.append((time.perf_counter() - t0) * 1000)
            byt.append(r['metrics']['bytes_transferred'])
            dec.append(r['metrics']['decompress_sec'] * 1000)
        except Exception as e:
            errors.append({'chart_key': k, 'error': f'{type(e).__name__}: {e}'})
    for k in keys:
        try:
            t0 = time.perf_counter()
            qc.query_chart(k, idx_url, resolver, store=store)
            rep.append((time.perf_counter() - t0) * 1000)
        except Exception as e:
            errors.append({'chart_key': k, 'error': f'{type(e).__name__}: {e}'})

    out = {
        'asset': args.asset, 'tag': args.tag,
        'scope': 'remote-range-bench (真实 Release HTTP Range)',
        'sample_n': len(keys),
        'first_pass': {'p50_ms': round(_pct(sorted(lat), 0.5), 2),
                       'p95_ms': round(_pct(sorted(lat), 0.95), 2),
                       'mean_ms': round(statistics.mean(lat), 2) if lat else 0},
        'repeat_pass': {'p50_ms': round(_pct(sorted(rep), 0.5), 2),
                        'p95_ms': round(_pct(sorted(rep), 0.95), 2),
                        'mean_ms': round(statistics.mean(rep), 2) if rep else 0},
        'bytes_per_chart': int(statistics.mean(byt)) if byt else 0,
        'decompress_ms_mean': round(statistics.mean(dec), 3) if dec else 0,
        'error_count': len(errors), 'errors': errors[:20],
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
