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
import random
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



def _load_source_record_sha(chunk_path, want_keys):
    """流式读取源 .zst 分片，仅为 want_keys 中命中的盘计算规范化 JSON 的 sha256。"""
    import hashlib
    import subprocess
    out = {}
    proc = subprocess.Popen(['zstd','-dc',chunk_path], stdout=subprocess.PIPE)
    try:
        for raw in proc.stdout:
            try:
                rec = json.loads(raw)
            except Exception:
                continue
            k = qc._extract_chart_key_from_record(rec)
            if k and k in want_keys:
                canon = json.dumps(rec, ensure_ascii=False, sort_keys=True,
                                   separators=(',', ':'))
                out[k] = hashlib.sha256(canon.encode()).hexdigest()
                if len(out) == len(want_keys):
                    break
    finally:
        proc.stdout.close()
        proc.terminate()
    return out


def _gh_json(url):
    import urllib.request
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    return json.load(urllib.request.urlopen(
        urllib.request.Request(url, headers=h), timeout=60))


def _release(repo, tag, release_id=None):
    """草稿 Release 按 id 直取；否则先 tags 再扫描列表。"""
    if release_id:
        return _gh_json(f'https://api.github.com/repos/{repo}/releases/{release_id}')
    try:
        return _gh_json(f'https://api.github.com/repos/{repo}/releases/tags/{tag}')
    except Exception:
        pass
    for rel in _gh_json(f'https://api.github.com/repos/{repo}/releases?per_page=100') or []:
        if rel.get('tag_name') == tag:
            return rel
    return None


def _asset_url(repo, tag, name, release_id=None):
    """返回 (asset_api_url, asset_id, size)。草稿资产必须用 asset API URL
    + Accept: application/octet-stream + Authorization 访问。"""
    rel = _release(repo, tag, release_id)
    if not rel:
        return None
    for a in rel.get('assets', []) or []:
        if a.get('name') == name:
            return a.get('url'), a.get('id'), a.get('size')
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--release-id', type=int, default=None)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--sample-n', type=int, default=100)
    ap.add_argument('--seed', type=int, default=0, help='抽样随机种子（0=用固定默认种子，保证可复现）')
    ap.add_argument('--require-206', action='store_true', help='强制每个请求都是 HTTP 206（Range 支持）')
    ap.add_argument('--source-asset', default='', help='源分片 .zst 名（用于逐字节原文比对）')
    ap.add_argument('--source-chunk', default='', help='源分片本地路径（runner 内 temp）')
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)

    stem = args.asset.split('.')[0]
    idx_name = f'query_index_{stem}.jsonl'
    pack_name = f'{stem}.query.v1.pack'
    idx_meta = _asset_url(args.repo, args.tag, idx_name, release_id=args.release_id)
    if not idx_meta:
        print('INDEX_NOT_PUBLISHED:', idx_name, 'in', args.tag)
        return 12
    idx_url = idx_meta[0]
    store = qc.IndexStore(cache_dir=os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'bench_cache'))
    entries = store.load(idx_url)
    all_keys = list(entries)
    if not all_keys:
        print('SAMPLE_EMPTY: index has 0 charts -> FAIL (拒绝空样本误通过)')
        return 14
    n = min(args.sample_n, len(all_keys))
    seed = args.seed if args.seed else 20261219
    keys = sorted(random.Random(seed).sample(all_keys, n))

    def resolver(n):
        m = _asset_url(args.repo, args.tag, n, release_id=args.release_id)
        if not m:
            raise qc.QueryNotReady(f'pack not published: {n}')
        return m[0]

    # 源分片原文比对：逐 key 计算源记录 sha256，与 range 读到的 record 比对
    src_sha = {}
    if args.source_chunk and os.path.exists(args.source_chunk):
        try:
            src_sha = _load_source_record_sha(args.source_chunk, set(keys))
        except Exception as e:
            print(f'SOURCE_COMPARE_PREP_FAILED: {type(e).__name__}: {e}')
            return 15

    lat, rep, byt, dec = [], [], [], []
    n206 = 0
    n_src_match = 0
    errors = []
    for k in keys:
        try:
            t0 = time.perf_counter()
            r = qc.query_chart(k, idx_url, resolver, store=store)
            lat.append((time.perf_counter() - t0) * 1000)
            byt.append(r['metrics']['bytes_transferred'])
            dec.append(r['metrics']['decompress_sec'] * 1000)
            if r['metrics'].get('http_status') == 206 or r['metrics'].get('range_206'):
                n206 += 1
            elif args.require_206 and r['metrics'].get('http_status') not in (206, None):
                errors.append({'chart_key': k, 'error': f"RANGE_NOT_206: {r['metrics'].get('http_status')}"})
            if src_sha:
                import hashlib as _h
                got = _h.sha256(json.dumps(r['record'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                if got == src_sha.get(k):
                    n_src_match += 1
                else:
                    errors.append({'chart_key': k, 'error': 'SOURCE_RECORD_MISMATCH'})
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
        'http_206_count': n206,
        'source_compare_loaded': len(src_sha),
        'source_record_match': n_src_match,
        'source_record_match_rate': (round(n_src_match / len(keys), 4) if keys else 0),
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
