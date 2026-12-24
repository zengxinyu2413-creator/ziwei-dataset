#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_remote_range.py — 对草稿 Release 上真正上传的 pack 做 HTTP Range 实测。

4E.1 修复要点：
  - 两轮 qc.query_chart 都经同一受信认证函数传 auth_headers（草稿必须带令牌）。
  - 抽样不得静默缩减：要求索引恰好 2000 条唯一键、sample_n 恰好 100。
  - 固定种子，按源顺序取首/中/末 + 97 个不重复键。
  - 源记录 SHA-256 用原始 JSONL 字节独立计算（zstd -dc --long=27，不跳过错误）。
  - 每轮必须 100 个不同键，首读与复读键集合相同。
  - verified 只在 HTTP 206 + 区间 + 长度 + 键 + 帧 + 源记录逐字一致时计数。
  - 输出统一字段：http_206_count / source_record_match / sample_n / verified …
"""
import argparse
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from github_request import github_request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import query_chart as qc  # noqa: E402

API_HOST = 'api.github.com'
EXPECTED_INDEX_KEYS = 2000
DEFAULT_SEED = 20261219


def _pct(v, p):
    if not v:
        return 0.0
    i = min(len(v) - 1, int(len(v) * p))
    return v[i]


def _auth_headers():
    """唯一认证函数：只有受信 API 主机才带令牌，Accept 为 octet-stream。"""
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    h = {'Accept': 'application/octet-stream',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    return h


def _api_json(url):
    """受信 API 请求：严格校验 scheme/host/本仓路径。"""
    sp = urllib.parse.urlsplit(url)
    if sp.scheme != 'https' or sp.hostname != API_HOST:
        raise ValueError(f'untrusted API host: {sp.hostname!r}')
    if '/repos/' not in sp.path:
        raise ValueError('untrusted API path')
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    return json.load(urllib.request.urlopen(
        github_request(url, headers=h), timeout=60))


def _release(repo, tag, release_id=None):
    if release_id:
        return _api_json(f'https://api.github.com/repos/{repo}/releases/{release_id}')
    try:
        return _api_json(f'https://api.github.com/repos/{repo}/releases/tags/{tag}')
    except Exception:
        pass
    for rel in _api_json(f'https://api.github.com/repos/{repo}/releases?per_page=100') or []:
        if rel.get('tag_name') == tag:
            return rel
    return None


def _assets(repo, tag, release_id=None):
    rel = _release(repo, tag, release_id)
    if not rel:
        raise ValueError('release not found')
    if rel['tag_name'] != tag or rel['draft'] is not True or rel['id'] != release_id:
        raise ValueError('draft identity mismatch')
    assets = {}; page = 1
    while True:
        batch = _api_json(f'https://api.github.com/repos/{repo}/releases/{release_id}/assets?per_page=100&page={page}')
        for a in batch:
            if a['name'] in assets or a['url'] != f"https://api.github.com/repos/{repo}/releases/assets/{a['id']}":
                raise ValueError('asset identity mismatch')
            assets[a['name']] = a
        if len(batch) < 100: return assets
        page += 1


def _asset_url(assets, name):
    a = assets.get(name)
    if not a:
        return None
    u = a.get('url')
    sp = urllib.parse.urlsplit(u or '')
    if sp.scheme != 'https' or sp.hostname != API_HOST:
        raise ValueError(f'untrusted asset url host for {name}')
    return u


def _iter_lines_stream(chunk_path):
    """用 Python zstandard 流式解码（支持长窗口、多帧）。不跳过解析错误。"""
    import zstandard as zstd
    dctx = zstd.ZstdDecompressor(max_window_size=1 << 31)
    with open(chunk_path, 'rb') as fh:
        reader = dctx.stream_reader(fh, read_across_frames=True)
        buf = bytearray()
        try:
            while True:
                chunk = reader.read(1 << 22)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    idx = buf.find(b'\n')
                    if idx < 0:
                        break
                    yield bytes(buf[:idx])
                    del buf[:idx + 1]
            if buf.strip():
                # 末尾无换行的残留行：与 build_query_pack 行为不一致 → 明确失败
                raise ValueError('source tail without newline')
        finally:
            try:
                reader.close()
            except Exception:
                pass


def _load_source_record_sha(chunk_path, want_keys):
    """独立从原始 zstd 流 + 原始 JSONL 字节计算逐键 SHA-256。

    - 优先 zstd -dc --long=27（若可用）；否则用 Python zstandard 流式解码。
    - 不跳过解析错误：任何损坏行 → 失败。
    - 双方只剥离行分隔符（不重新序列化），这是字节级一致的定义。
    """
    out = {}
    for lineno, line in enumerate(_iter_lines_stream(chunk_path), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception as e:
            raise ValueError(f'source parse error at line {lineno}: {type(e).__name__}')
        k = qc._extract_chart_key_from_record(rec)
        if k and k in want_keys and k not in out:
            out[k] = hashlib.sha256(line).hexdigest()
            if len(out) == len(want_keys):
                break
    return out


def _pick_keys(all_keys, sample_n, seed, entries=None):
    """固定种子，按源顺序含首、中、末及另 97 个不重复键。"""
    n = len(all_keys)
    if sample_n > n:
        raise ValueError(f'SAMPLE_TOO_LARGE: sample_n={sample_n} > index={n}')
    if sample_n < 3:
        raise ValueError(f'SAMPLE_TOO_SMALL: sample_n={sample_n}')
    picks = {0, n // 2, n - 1}
    if entries is not None:
        groups = {}
        for i,key in enumerate(all_keys):
            groups.setdefault(entries[key]['pack_name'], []).append(i)
        picks = set()
        for group in groups.values():
            group.sort(key=lambda i: entries[all_keys[i]]['offset'])
            picks.update((group[0], group[len(group)//2], group[-1]))
        if len(picks) > sample_n:
            raise ValueError('insufficient samples for per-pack boundaries')
    # 按位置（不是按键值）排除已选，避免重复键或 O(n^2) index 查找
    pool = [i for i in range(n) if i not in picks]
    need = sample_n - len(picks)
    if need > len(pool):
        raise ValueError(f'SAMPLE_TOO_LARGE: need {need} > pool {len(pool)}')
    rnd = random.Random(seed)
    for i in rnd.sample(pool, need):
        picks.add(i)
    return [all_keys[i] for i in sorted(picks)]


def verify_pilot_layout(entries, keys, pack_name, pack_bytes):
    """仅用于 4E.1 的单个无头、无填充的连续帧 pack。"""
    if type(pack_bytes) is not int or pack_bytes <= 0:
        raise ValueError("BAD_PACK_SIZE")
    if len(entries) != 2000 or len(keys) != 100 or len(set(keys)) != 100:
        raise ValueError("BAD_SAMPLE_SIZE")
    rows = list(entries)
    selected = set(keys)
    if not {rows[0], rows[len(rows)//2], rows[-1]} <= selected <= set(rows):
        raise ValueError("BAD_SAMPLE_KEYS")
    next_start, expected, positives, zeros = 0, 0, 0, 0
    for key, e in entries.items():
        off, size = e["offset"], e["compressed_length"]
        if type(off) is not int or type(size) is not int or off < 0 or size <= 0:
            raise ValueError("BAD_FRAME")
        if e["pack_name"] != pack_name or e["chart_key"] != key:
            raise ValueError("BAD_BINDING")
        if off != next_start or off + size > pack_bytes:
            raise ValueError("BAD_LAYOUT")
        next_start = off + size
        if key in selected:
            expected += size
            positives += int(off > 0)
            zeros += int(off == 0)
    if next_start != pack_bytes or zeros != 1 or positives != len(keys) - 1:
        raise ValueError("BAD_COVERAGE")
    return expected, positives, zeros


def full_layout(entries, keys, assets):
    ends = {}
    chosen = set(keys)
    expected = positive = zero = 0
    for k, row in entries.items():
        pack, off, size = (row[x] for x in ('pack_name', 'offset', 'compressed_length'))
        if (k != row['chart_key'] or type(off) is not int or type(size) is not int
                or size <= 0 or off != ends.get(pack, 0)):
            raise ValueError('BAD_FULL_LAYOUT')
        ends[pack] = off + size
        if k in chosen:
            expected += size
            positive += off > 0
            zero += off == 0
    if not positive or not zero or any(end != assets[p]['size'] for p, end in ends.items()):
        raise ValueError('BAD_FULL_COVERAGE')
    return expected, positive, zero


def require_pilot(d):
    return require_report(d, 'jiazi-00-jiazi.jsonl.zst', EXPECTED_INDEX_KEYS, 100)


def require_report(d, asset, index_n, sample_n):
    """最后一道检查（来自附件 A3，未改动语义）。"""
    def check(condition, name):
        if not condition:
            raise ValueError('pilot failed: ' + name)

    def count(obj, name, n):
        x = obj.get(name)
        check(type(x) is int and x == n, name)

    check(d.get('transport') == 'github_release_https', 'transport')
    check(d.get('asset') == asset, 'asset')
    for key in ('source_digest_ok', 'remote_index_digest_ok',
                'exact_sample_set', 'repeat_same_keys', 'nonzero_offset_ok'):
        check(d.get(key) is True, key)
    count(d, 'index_unique_keys', index_n)
    count(d, 'source_compare_loaded', sample_n)
    count(d, 'error_count', 0)
    for phase in ('first', 'repeat'):
        r = d[phase]
        for key in ('requests', 'unique_keys', 'http_206_count',
                    'source_record_match', 'verified'):
            count(r, key, sample_n)
        for key in ('http_200_count', 'error_count', 'local_frame_hits'):
            count(r, key, 0)
        check(type(r.get('expected_bytes')) is int and r['expected_bytes'] > 0,
              phase + ' expected bytes')
        count(r, 'bytes_received', r['expected_bytes'])
    check(d['first']['expected_bytes'] == d['repeat']['expected_bytes'],
          'repeat byte expectation')
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--release-id', type=int, default=None)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--sample-n', type=int, default=100)
    ap.add_argument('--seed', type=int, default=DEFAULT_SEED)
    ap.add_argument('--source-chunk', default='', help='源分片 .zst 本地路径（runner temp）')
    ap.add_argument('--expect-index-keys', type=int, default=EXPECTED_INDEX_KEYS)
    ap.add_argument('--out', default='')
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--receipt')
    args = ap.parse_args(argv)
    if args.full and args.expect_index_keys != 8640:
        ap.error('full index must have 8640 keys')

    if not args.release_id:
        print('RELEASE_ID_REQUIRED: 草稿查询包必须按 release-id 访问', file=sys.stderr)
        return 12

    stem = args.asset.split('.')[0]
    idx_name = f'query_index_{stem}.jsonl'
    pack_name = f'{stem}.query.v1.pack'

    assets = _assets(args.repo, args.tag, release_id=args.release_id)
    if args.receipt:
        with open(args.receipt) as f: receipt = json.load(f)
        actual = {name:{k:a[k] for k in ('id','size','digest','state')} for name,a in assets.items()}
        if (receipt['release_id'] != args.release_id or receipt['tag'] != args.tag or
                receipt['assets'] != actual or receipt['draft'] is not True):
            raise ValueError('remote assets changed since upload')
    if idx_name not in assets:
        print('INDEX_NOT_PUBLISHED:', idx_name, 'in', args.tag)
        return 12
    idx_url = _asset_url(assets, idx_name)

    store = qc.IndexStore(cache_dir=os.path.join(
        os.environ.get('RUNNER_TEMP', '/tmp'), 'bench_cache'))
    entries = store.load(idx_url)
    all_keys = list(entries)
    if not all_keys:
        print('SAMPLE_EMPTY: index has 0 charts -> FAIL')
        return 14

    # 严格校验索引规模：不静默缩小试验
    if len(entries) != args.expect_index_keys:
        print(f'INDEX_KEY_COUNT_FAIL: got {len(entries)} expected {args.expect_index_keys}')
        return 16
    if args.sample_n > len(all_keys):
        print(f'SAMPLE_N_TOO_LARGE: {args.sample_n} > {len(all_keys)}')
        return 16

    keys = _pick_keys(all_keys, args.sample_n, args.seed, entries if args.full else None)
    if len(set(keys)) != args.sample_n:
        print(f'SAMPLE_NOT_UNIQUE: {len(set(keys))} != {args.sample_n}')
        return 16

    # 源分片原文比对
    src_sha = {}
    if not args.source_chunk or not os.path.exists(args.source_chunk):
        print('SOURCE_CHUNK_REQUIRED: 必须提供已校验的源分片用于字节级比对')
        return 15
    try:
        src_sha = _load_source_record_sha(args.source_chunk, set(keys))
    except Exception as e:
        print(f'SOURCE_COMPARE_PREP_FAILED: {type(e).__name__}: {e}')
        return 15
    if len(src_sha) != args.sample_n:
        print(f'SOURCE_KEYS_MISSING: {len(src_sha)} != {args.sample_n}')
        return 15

    # 索引中的帧压缩长度（expected_bytes 的独立来源）；索引布局用附件给定校验。
    try:
        expected_bytes, exp_pos, exp_zeros = (full_layout(entries, keys, assets) if args.full
            else verify_pilot_layout(entries, keys, pack_name, assets[pack_name]['size']))
    except (ValueError, KeyError) as e:
        print(f'PILOT_LAYOUT_FAIL: {type(e).__name__}: {e}')
        return 16
    nonzero_offset_ok = False  # 只有两轮实测通过后才置真

    def resolver(pack_name):
        u = _asset_url(assets, pack_name)
        if not u:
            raise qc.QueryNotReady(f'pack not published: {pack_name}')
        return u

    # index 自身摘要：对真实远程索引原始字节算 SHA-256，并与构建摘要/远端 digest 比对
    remote_index_digest_ok = False
    try:
        ia = assets[idx_name]
        raw_sha = store.raw_digest(idx_url) if hasattr(store, 'raw_digest') else None
        digest_field = (ia.get('digest') or '').strip()
        built = (digest_field.split('sha256:')[-1] if digest_field else '')
        remote_index_digest_ok = bool(raw_sha) and bool(built) and raw_sha == built
    except Exception:
        remote_index_digest_ok = False

    def run_phase(keys_list, want_src_sha):
        lat, byt, dec = [], [], []
        n206 = 0
        n200 = 0
        nmatch = 0
        nverified = 0
        nerr = 0
        bytes_received = 0
        local_frame_hits = 0
        seen = set()
        ok_keys = set()
        ok_zero = 0
        ok_pos = 0
        err_types = {}
        for k in keys_list:
            try:
                t0 = time.perf_counter()
                r = qc.query_chart(k, idx_url, resolver, store=store,
                                   auth_headers=_auth_headers(),
                                   pack_size=assets[entries[k]['pack_name']]['size'])
                lat.append((time.perf_counter() - t0) * 1000)
                m = r['metrics']
                if (m.get('bytes_transferred') != entries[k]['compressed_length'] or
                        m.get('fallback') or m.get('local_frame_hits')):
                    raise ValueError('not an exact remote frame')
                byt.append(m.get('bytes_transferred', 0))
                dec.append(m.get('decompress_sec', 0) * 1000)
                got = r['metrics'].get('raw_record_sha256')
                st = m.get('http_status')
                if st == 206:
                    n206 += 1
                elif st == 200:
                    n200 += 1
                    err_types['HTTP_200'] = err_types.get('HTTP_200', 0) + 1
                    continue
                else:
                    nerr += 1
                    err_types['bad_status'] = err_types.get('bad_status', 0) + 1
                    continue
                # 字节级一致：pack 内原始 payload 的 sha256 vs 原始 JSONL 行的 sha256
                ok_src = (got is not None and got == want_src_sha.get(k))
                if ok_src:
                    nmatch += 1
                # 逐次 verified：远程读取 + 206 + 区间 + 长度 + 键 + 帧 + 源记录
                if st == 206 and ok_src and k not in seen:
                    nverified += 1
                    ok_keys.add(k)
                    off = entries[k].get('offset')
                    if off == 0:
                        ok_zero += 1
                    elif isinstance(off, int) and off > 0:
                        ok_pos += 1
                seen.add(k)
                if r.get('metrics', {}).get('local_frame_hits'):
                    local_frame_hits += 1
                bytes_received += m.get('bytes_transferred', 0)
            except Exception as e:
                nerr += 1
                err_types[type(e).__name__] = err_types.get(type(e).__name__, 0) + 1
        return {
            'requests': len(keys_list), 'unique_keys': len(seen),
            'http_206_count': n206, 'http_200_count': n200,
            'source_record_match': nmatch, 'verified': nverified,
            'error_count': nerr, 'local_frame_hits': local_frame_hits,
            'expected_bytes': expected_bytes, 'bytes_received': bytes_received,
            'p50_ms': round(_pct(sorted(lat), 0.5), 2),
            'p95_ms': round(_pct(sorted(lat), 0.95), 2),
            'mean_ms': round(statistics.mean(lat), 2) if lat else 0,
            'verified_keys_hash': hashlib.sha256(
                '\n'.join(sorted(ok_keys)).encode()).hexdigest(),
            'verified_zero_offset': ok_zero,
            'verified_positive_offset': ok_pos,
            'error_types': err_types,
        }, ok_keys

    first, first_keys = run_phase(keys, src_sha)
    repeat, repeat_keys = run_phase(keys, src_sha)

    # 两轮实测：1 个零偏移 + 99 个正偏移，且实际通过键集合 == 抽样集合
    want = set(keys)
    layout_ok = all(
        ph['verified_zero_offset'] == exp_zeros and
        ph['verified_positive_offset'] == exp_pos and
        ph['verified_zero_offset'] + ph['verified_positive_offset'] == len(keys)
        for ph in (first, repeat))
    nonzero_offset_ok = bool(layout_ok and
                             first_keys == want and repeat_keys == want)
    repeat_same_keys = bool(first_keys == repeat_keys == want)

    out = {
        'asset': args.asset,
        'tag': args.tag,
        'release_id': args.release_id,
        'transport': 'github_release_https',
        'source_digest_ok': bool(src_sha) and len(src_sha) == args.sample_n,
        'remote_index_digest_ok': remote_index_digest_ok,
        'exact_sample_set': len(set(keys)) == args.sample_n and want == set(keys),
        'repeat_same_keys': repeat_same_keys,
        'nonzero_offset_ok': nonzero_offset_ok,
        'index_unique_keys': len(entries),
        'source_compare_loaded': len(src_sha),
        'sample_n': args.sample_n,
        'error_count': first['error_count'] + repeat['error_count'],
        'first': first,
        'repeat': repeat,
    }
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    print(text)
    try:
        if args.full:
            require_report(out, args.asset, 8640, args.sample_n)
        else:
            require_pilot(out)
    except ValueError as e:
        print(f'PILOT_GATE_FAIL: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
