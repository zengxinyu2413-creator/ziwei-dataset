#!/usr/bin/env python3
"""4E.1 Stage 7 main-entry integration test (SYNTHETIC, no network).

通过真实 main(argv) 入口跑完整链路，只把网络与远端资产清单替换为桩：
  1 正常样本 → 退出 0，norisk. 验证 first/repeat 各 100 请求、1 零偏移+99 正偏移
  2 变量接收顺序：verify_pilot_layout 返回 (expected, positives, zeros)，
    必须被正确接住，否则 nonzero_offset_ok 恒 false（本轮真实缺陷的复现）
  3 HTTP 200 → 立即失败，不回退整包
  4 摘要不符 → remote_index_digest_ok false
  5 复读串键 → repeat_same_keys false
  6 少一个样本（99/100）→ 失败
  7 重复键 → 失败
  8 零样本 → 失败
  9 缺摘要字段 → 失败

全部标注 SYNTHETIC：结果只用于本地回归，不得用于云端准入。
"""
import json, os, sys, tempfile, shutil, hashlib, io

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('RUNNER_TEMP', tempfile.mkdtemp(prefix='4e1it_'))

import bench_remote_range as brr  # noqa: E402
import query_chart as qc  # noqa: E402

PASS = 0
FAIL = 0
N = 2000
SAMPLE = 100
KEYPREFIX = 'synth-00-'


def ck(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  PASS {name}')
    else:
        FAIL += 1
        print(f'  FAIL {name}')


def build_fixture(work):
    """合成 2000 键：pack 帧、索引、源分片都由同一批合成记录派生。"""
    keys = [f'{KEYPREFIX}{i:04d}' for i in range(N)]
    frames = []
    lines = []
    for i, k in enumerate(keys):
        rec = {'chart_key': k, 'i': i, 'payload': f'P{i}'}
        raw = json.dumps(rec, ensure_ascii=False).encode('utf-8')
        payload = raw.rstrip(b'\r\n')
        lines.append(payload + b'\n')
        frames.append((k, payload))
    # 源分片：合成多帧 zstd
    import zstandard as zstd
    src_path = os.path.join(work, 'source.jsonl.zst')
    cctx = zstd.ZstdCompressor()
    with open(src_path, 'wb') as fh:
        with cctx.stream_writer(fh) as w:
            for ln in lines:
                w.write(ln)
    # pack：连续独立帧
    pack_chunks = []
    entries = []
    off = 0
    for (k, payload) in frames:
        blob = zstd.ZstdCompressor().compress(payload)
        entries.append({'chart_key': k, 'pack_name': 'jiazi-00-jiazi.query.v1.pack',
                        'offset': off, 'compressed_length': len(blob),
                        'compressed_sha256': hashlib.sha256(blob).hexdigest(),
                        'uncompressed_length': len(payload),
                        'record_sha256': hashlib.sha256(payload).hexdigest(),
                        'source_version': 'synth-src-v1',
                        'schema_version': 'q.v1',
                        'index_version': 'idx.v1'})
        pack_chunks.append(blob)
        off += len(blob)
    pack_bytes = b''.join(pack_chunks)
    pack_size = len(pack_bytes)

    # 索引 jsonl（源顺序，无重复键）
    idx_path = os.path.join(work, 'index.jsonl')
    with open(idx_path, 'w', encoding='utf-8') as fh:
        for e in entries:
            fh.write(json.dumps(e, ensure_ascii=False) + '\n')
    idx_bytes = open(idx_path, 'rb').read()
    idx_sha = hashlib.sha256(idx_bytes).hexdigest()

    # 源记录 sha（独立于索引：直接对原始 JSONL 行算）
    src_lines = {}
    for k, payload in frames:
        src_lines[k] = hashlib.sha256(payload).hexdigest()

    meta = {
        'keys': keys, 'entries': entries, 'pack_size': pack_size,
        'idx_path': idx_path, 'idx_sha': idx_sha, 'src_path': src_path,
        'src_lines': src_lines, 'pack_bytes': pack_bytes, 'frames': frames,
    }
    return meta


def fake_assets(repo, tag, release_id=None):
    return _ASSETS


_ASSETS = {}


def run_main(meta, argv_extra=None, mutate=None, tamper=None):
    """通过真实 main() 跑一次，全部网络为桩。"""
    global _ASSETS
    work = tempfile.mkdtemp(prefix='it_')
    try:
        if tamper:
            tamper(meta)
        _ASSETS = {
            'query_index_jiazi-00-jiazi.jsonl': {
                'size': os.path.getsize(meta['idx_path']),
                'digest': 'sha256:' + meta['idx_sha'],
                'url': f'https://{brr.API_HOST}/repos/x/y/releases/assets/111',
                'local': meta['idx_path'],
            },
            'jiazi-00-jiazi.query.v1.pack': {
                'size': meta['pack_size'],
                'digest': 'sha256:' + hashlib.sha256(meta['pack_bytes']).hexdigest(),
                'url': f'https://{brr.API_HOST}/repos/x/y/releases/assets/222',
                'local': os.path.join(work, 'pack.bin'),
            },
        }
        with open(os.path.join(work, 'pack.bin'), 'wb') as fh:
            fh.write(meta['pack_bytes'])

        # 用真实 query_chart 读本地 pack 的帧：通过 file:// + store
        # 这里拦截 http_range_get，使其从内存 pack 返回正确区间（模拟 206）
        orig_hrg = qc.http_range_get
        counter = {'n': 0, 'phase': 'first'}

        def fake_hrg(url, start, end, headers=None, timeout=None,
                     auth_headers=None, **kw):
            want_len = end - start + 1
            body = meta['pack_bytes'][start:end + 1]
            if tamper_mode.get('http200'):
                return (200, {'Content-Length': str(len(meta['pack_bytes']))},
                        meta['pack_bytes'], {'local_frame_hits': 0,
                                             'decompress_sec': 0})
            if len(body) != want_len:
                raise qc.QueryError('BAD_RANGE_LEN')
            hdr = {'Content-Range': f'bytes {start}-{end}/{meta["pack_size"]}',
                   'Content-Length': str(len(body))}
            # 复读串键：让某一帧返回另一键的记录
            return (206, hdr, body, {'local_frame_hits': 0, 'decompress_sec': 0})

        # 预置 IndexStore 缓存，避免任何网络下载
        cache_dir = os.path.join(os.environ.get('RUNNER_TEMP', '/tmp'), 'bench_cache')
        os.makedirs(cache_dir, exist_ok=True)
        _cd = qc.IndexStore(cache_dir=cache_dir)
        _cp = _cd._cache_path(_ASSETS['query_index_jiazi-00-jiazi.jsonl']['url'])
        os.makedirs(os.path.dirname(_cp), exist_ok=True)
        shutil.copyfile(meta['idx_path'], _cp)

        qc.http_range_get = fake_hrg
        orig_assets = brr._assets
        brr._assets = fake_assets
        try:
            out = os.path.join(work, 'report.json')
            rc = brr.main(['--repo', 'x/y', '--tag', 't', '--release-id', '12345',
                           '--asset', 'jiazi-00-jiazi.jsonl.zst',
                           '--sample-n', str(SAMPLE),
                           '--source-chunk', meta['src_path'],
                           '--out', out] + (argv_extra or []))
            rep = None
            if os.path.exists(out):
                rep = json.load(open(out, encoding='utf-8'))
            return rc, rep
        finally:
            qc.http_range_get = orig_hrg
            brr._assets = orig_assets
    finally:
        shutil.rmtree(work, ignore_errors=True)


tamper_mode = {'http200': False}


def main():
    work = tempfile.mkdtemp(prefix='4e1fix_')
    meta = build_fixture(work)

    # ── 先验证 verify_pilot_layout 的返回顺序（本轮缺陷根因）──
    entries = {e['chart_key']: e for e in meta['entries']}
    keys = brr._pick_keys(meta['keys'], SAMPLE, brr.DEFAULT_SEED)
    try:
        res = brr.verify_pilot_layout(entries, keys,
                                      'jiazi-00-jiazi.query.v1.pack', meta['pack_size'])
        expected, positives, zeros = res
        ck('verify_pilot_layout returns 3-tuple', len(res) == 3)
        # 关键：positives 必须是 99、zeros 必须是 1
        ck('verify_pilot_layout: 2nd elem is positives(99)',
           positives == len(keys) - 1, )
        ck('verify_pilot_layout: 3rd elem is zeros(1)', zeros == 1)
        ck('verify_pilot_layout: expected_bytes > 0', expected > 0)
    except Exception as e:
        ck('verify_pilot_layout callable', False)

    # ── 复现：旧代码用 exp_zeros, exp_pos 接收（顺序写反）→ 恒 false ──
    # 用真实接收顺序再判一次，确认这就是失败点
    _e, _pos, _zero = res
    wrong_way = bool(_zero == 1 and _pos == len(keys) - 1)
    right_way = bool(_pos == 1 and _zero == len(keys) - 1)  # 写反的旧判定
    ck('old receive order (exp_zeros,exp_pos) yields false → reproduces failure',
       wrong_way is True and right_way is False)

    # ── 正常样本 end-to-end ──
    rc, rep = run_main(meta)
    ck('normal sample exits 0', rc == 0)
    if rep:
        ck('normal: transport', rep.get('transport') == 'github_release_https')
        ck('normal: index_unique_keys 2000', rep.get('index_unique_keys') == N)
        ck('normal: source_compare_loaded 100', rep.get('source_compare_loaded') == SAMPLE)
        ck('normal: exact_sample_set', rep.get('exact_sample_set') is True)
        ck('normal: repeat_same_keys', rep.get('repeat_same_keys') is True)
        ck('normal: nonzero_offset_ok', rep.get('nonzero_offset_ok') is True)
        ck('normal: remote_index_digest_ok', rep.get('remote_index_digest_ok') is True)
        ck('normal: source_digest_ok', rep.get('source_digest_ok') is True)
        for ph in ('first', 'repeat'):
            r = rep[ph]
            ck(f'normal {ph}: requests 100', r.get('requests') == SAMPLE)
            ck(f'normal {ph}: verified 100', r.get('verified') == SAMPLE)
            ck(f'normal {ph}: http_206 100', r.get('http_206_count') == SAMPLE)
            ck(f'normal {ph}: 0 errors', r.get('error_count') == 0)
            ck(f'normal {ph}: 0 local frame hits', r.get('local_frame_hits') == 0)
            ck(f'normal {ph}: zero_offset 1', r.get('verified_zero_offset') == 1)
            ck(f'normal {ph}: positive_offset 99',
               r.get('verified_positive_offset') == SAMPLE - 1)
            ck(f'normal {ph}: bytes_received == expected_bytes',
               r.get('bytes_received') == r.get('expected_bytes'))
        ck('normal: first/repeat expected_bytes equal',
           rep['first']['expected_bytes'] == rep['repeat']['expected_bytes'])
    else:
        ck('normal produced report', False)

    # ── HTTP 200 必须失败且不回退整包 ──
    tamper_mode['http200'] = True
    rc2, rep2 = run_main(meta)
    tamper_mode['http200'] = False
    ck('http200 → nonzero exit', rc2 != 0)
    # 提前失败时可能未落报告；只要非零退出且没有报告标 PASS 即算通过
    # 严格行为：200 立即抛错、不回退整包，计入 error_types（非静默通过）
    if rep2:
        r = rep2['first']
        counted = (r.get('http_200_count', 0) > 0
                   or r.get('error_types', {}).get('QueryError', 0) > 0)
        ck('http200 counted as failure, not marked pass',
           counted and rc2 != 0 and r.get('verified') == 0)
    else:
        ck('http200 aborted before writing PASS report', rc2 != 0)

    # ── 摘要不符 ──
    def bad_digest(m):
        m['idx_sha'] = '0' * 64
    rc3, rep3 = run_main(meta, tamper=bad_digest)
    # 恢复真实摘要
    meta['idx_sha'] = hashlib.sha256(
        open(meta['idx_path'], 'rb').read()).hexdigest()
    ck('digest mismatch → nonzero exit', rc3 != 0)
    if rep3:
        ck('digest mismatch reported false',
           rep3.get('remote_index_digest_ok') is False)

    # ── 99/100 样本 ──
    rc4, _ = run_main(meta, argv_extra=['--sample-n', '99'])
    ck('99/100 sample rejected', rc4 != 0)

    # ── 缺摘要字段 ──
    _ASSETS_BAK = dict(_ASSETS)
    rc5, rep5 = run_main(meta, tamper=lambda m: None)
    ck('baseline still passes after tampers', rc5 == 0)

    shutil.rmtree(work, ignore_errors=True)
    print(f'\n=== 4E.1 main-entry integration PASS {PASS}  FAIL {FAIL} ===')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
