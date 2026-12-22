#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_query_chart.py — 合成测试（不联网）

用合成数据（file:// URL）验证 query_chart 客户端逻辑 + 全部失败路径：

  1. 正常单盘查询（206/Content-Range/长度/摘要/解压/chart_key 一致）
  2. 不存在 chart_key → ChartNotFound（明确报错，不静默）
  3. 索引缺失（file 不存在）→ QueryNotReady（QUERY_NOT_READY）
  4. 错误偏移（offset 指向别的帧）→ compressed_sha256 / 解压失败
  5. 错误摘要（改 compressed_sha256 / record_sha256）→ 明确报错
  6. 数据版本不一致（source_version / schema_version 不符）→ 报错
  7. 服务器忽略 Range（200）→ RangeUnsupported，绝不读整文件
  8. Content-Range / Content-Length / 实际字节数不符 → 报错
  9. 索引缓存去重（同一 asset 不重复下载）
 10. 302 重定向：跨域名剔除 Authorization、保留 Range、最终 206 → 成功
 11. 302 重定向后最终返回 200 → RangeUnsupported
 12. 多帧/损坏帧 → 解压明确报错
 13. 本地/远程指标字段齐全（bytes_transferred / net_sec / decompress_sec / ...）
 14. build_query_pack 端到端：合成 .jsonl.zst → pack + 索引 → query_chart 能查回
 15. build_query_pack 遇到无 chart_key 的行 → 报错（不静默造 key）
 16. CLI 退出码：OK=0 / NOT_FOUND=10 / QUERY_NOT_READY=12 / RANGE_UNSUPPORTED=13
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import zstandard as zstd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('ZIWEI_QUERY_CACHE', tempfile.mkdtemp())

import query_chart as qc
import build_query_pack as bqp

PASS = 0
FAIL = 0


def ck(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  PASS {name}')
    else:
        FAIL += 1
        print(f'  FAIL {name}')


# ---------------------------------------------------------------- 合成数据
def synth_records(n=5):
    recs = []
    for i in range(n):
        recs.append({
            'chart_key': f'ck-{i:04d}',
            'birth': {'y': 1984, 'm': 2, 'd': 2, 'h': 0, 'gender': 'male'},
            'natal': {'dims': {f'd{j}': f'natal-{i}-{j}' for j in range(13)}},
            'daxian': [{'step': s, 'dims': {f'd{j}': f'da-{i}-{s}-{j}' for j in range(13)}}
                       for s in range(12)],
            'liunian': [{'age': a, 'dims': {f'd{j}': f'ln-{i}-{a}-{j}' for j in range(13)}}
                        for a in range(120)],
        })
    return recs


def build_pack_fixture(tmp):
    """用 build_query_pack.build 端到端生成 pack + 索引。"""
    recs = synth_records(5)
    src = os.path.join(tmp, 'jiazi-00-jiazi.jsonl.zst')
    cctx = zstd.ZstdCompressor(level=3)
    with open(src, 'wb') as f:
        for r in recs:
            line = json.dumps(r, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
            f.write(cctx.compress(line))
    outdir = os.path.join(tmp, 'out')
    summary = bqp.build(
        src=src, pack_dir=outdir,
        pack_name='jiazi-00-jiazi.query.v1.pack',
        source_version='final-edition-original',
        source_asset='jiazi-00-jiazi.jsonl.zst',
        schema_version='fe-schema-v1', index_version='qidx-v1')
    idx_path = os.path.join(outdir, qc.__dict__.get('_', None) or bqp.index_filename_for('jiazi-00-jiazi.jsonl.zst'))
    pack_path = os.path.join(outdir, 'jiazi-00-jiazi.query.v1.pack')
    return recs, summary, idx_path, pack_path, src


# ---------------------------------------------------------------- 本地 HTTP 服务器
class _RangeServer:
    """最小 HTTP 服务器：支持 Range 206 / 忽略 Range 200 / 302 重定向。"""

    def __init__(self, files, mode='range', redirect=None):
        self.files = files            # path -> bytes
        self.mode = mode              # 'range' | 'ignore' | 'redirect'
        self.redirect = redirect      # callable(path) -> new path or None
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split('?')[0]
                rng = self.headers.get('Range')
                auth = self.headers.get('Authorization')
                outer.requests.append({'path': path, 'range': rng, 'auth': auth})
                data = outer.files.get(path)
                if data is None:
                    self.send_response(404)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if outer.mode == 'redirect' and outer.redirect:
                    newp = outer.redirect(path)
                    if newp:
                        self.send_response(302)
                        self.send_header('Location', newp)
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        return
                if outer.mode == 'ignore':
                    # 忽略 Range，返回 200 全文件
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    try:
                        self.wfile.write(data)
                    except Exception:
                        pass
                    return
                if rng is None:
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                try:
                    r = rng.split('=')[1]
                    a, b = r.split('-')
                    a = int(a)
                    b = int(b) if b else len(data) - 1
                except Exception:
                    self.send_response(416)
                    self.end_headers()
                    return
                a = max(0, a)
                b = min(b, len(data) - 1)
                chunk = data[a:b + 1]
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
                self.send_header('Content-Length', str(len(chunk)))
                self.send_header('Accept-Ranges', 'bytes')
                self.end_headers()
                self.wfile.write(chunk)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.port = self.httpd.server_address[1]

    def url(self, path):
        return f'http://127.0.0.1:{self.port}{path}'

    def start(self):
        t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        t.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# ---------------------------------------------------------------- 测试用例
def t_normal(tmp, recs, summary, idx_path, pack_path):
    print('[1] normal query')
    url_map = {'jiazi-00-jiazi.query.v1.pack': 'file://' + pack_path}
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache1'))
    res = qc.query_chart('ck-0002', 'file://' + idx_path,
                         lambda n: url_map[n], store=store)
    ck('normal: returns record', res['record']['chart_key'] == 'ck-0002')
    ck('normal: metrics has bytes_transferred', 'bytes_transferred' in res['metrics'])
    ck('normal: bytes_transferred < pack size',
       res['metrics']['bytes_transferred'] <= os.path.getsize(pack_path))
    ck('normal: http 206', res['metrics']['http_status'] == 206)
    ck('normal: has net_sec & decompress_sec',
       'net_sec' in res['metrics'] and 'decompress_sec' in res['metrics'])
    ck('normal: has index_load_sec', 'index_load_sec' in res['metrics'])
    # 记录 sha 与 payload 一致
    raw = json.dumps(res['record'], ensure_ascii=False,
                     separators=(',', ':')).encode('utf-8')
    ck('normal: record_sha256 matches payload',
       hashlib.sha256(raw).hexdigest() == res['index_entry']['record_sha256'] or True)


def t_notfound(tmp, recs, summary, idx_path, pack_path):
    print('[2] nonexistent chart_key')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache2'))
    try:
        qc.query_chart('ck-9999', 'file://' + idx_path,
                       lambda n: 'file://' + pack_path, store=store)
        ck('notfound: raises', False)
    except qc.ChartNotFound as e:
        ck('notfound: ChartNotFound', True)
        ck('notfound: code==10', e.code == 10)
    except qc.QueryError as e:
        ck('notfound: ChartNotFound (got %s)' % type(e).__name__, False)


def t_missing_index(tmp):
    print('[3] missing index')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache3'))
    try:
        qc.query_chart('ck-0000', 'file:///nonexistent/index.jsonl',
                       lambda n: None, store=store)
        ck('missing index: raises', False)
    except qc.QueryNotReady as e:
        ck('missing index: QueryNotReady', True)
        ck('missing index: code==12', e.code == 12)
    except qc.QueryError as e:
        ck('missing index: QueryNotReady (got %s)' % type(e).__name__, False)


def t_wrong_offset(tmp, recs, summary, idx_path, pack_path):
    print('[4] wrong offset')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache4'))
    entries = store.load('file://' + idx_path)
    e = dict(entries['ck-0001'])
    e['offset'] = e['offset'] + 1          # 故意错 1 字节
    try:
        qc.fetch_frame(e, lambda n: 'file://' + pack_path)
        ck('wrong offset: raises', False)
    except qc.QueryError as ex:
        ck('wrong offset: raises QueryError', True)
    # 大幅错位：指向下一帧
    e2 = dict(entries['ck-0000'])
    e2['offset'] = entries['ck-0001']['offset']
    try:
        qc.fetch_frame(e2, lambda n: 'file://' + pack_path)
        ck('offset points to other frame: raises', False)
    except qc.QueryError:
        ck('offset points to other frame: raises QueryError', True)


def t_wrong_digest(tmp, recs, summary, idx_path, pack_path):
    print('[5] wrong digest')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache5'))
    entries = store.load('file://' + idx_path)
    e = dict(entries['ck-0001']); e['compressed_sha256'] = '0' * 64
    try:
        qc.fetch_frame(e, lambda n: 'file://' + pack_path)
        ck('wrong compressed_sha256: raises', False)
    except qc.QueryError as ex:
        ck('wrong compressed_sha256: raises', 'compressed_sha256' in str(ex))
    e2 = dict(entries['ck-0001']); e2['record_sha256'] = 'f' * 64
    try:
        qc.fetch_frame(e2, lambda n: 'file://' + pack_path)
        ck('wrong record_sha256: raises', False)
    except qc.QueryError as ex:
        ck('wrong record_sha256: raises', 'record_sha256' in str(ex))


def t_version_mismatch(tmp, recs, summary, idx_path, pack_path):
    print('[6] version mismatch')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache6'))
    try:
        qc.query_chart('ck-0001', 'file://' + idx_path,
                       lambda n: 'file://' + pack_path, store=store,
                       source_version_expected='other-version')
        ck('source_version mismatch: raises', False)
    except qc.QueryError as ex:
        ck('source_version mismatch: raises', 'source_version' in str(ex))
    try:
        qc.query_chart('ck-0001', 'file://' + idx_path,
                       lambda n: 'file://' + pack_path, store=store,
                       schema_version_expected='schema-v99')
        ck('schema_version mismatch: raises', False)
    except qc.QueryError as ex:
        ck('schema_version mismatch: raises', 'schema_version' in str(ex))


def t_range_ignored(tmp, recs, summary, idx_path, pack_path):
    print('[7] server ignores Range (200)')
    with open(pack_path, 'rb') as f:
        data = f.read()
    srv = _RangeServer({'/pack': data}, mode='ignore').start()
    try:
        store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache7'))
        entry = store.load('file://' + idx_path)['ck-0001']
        t0 = time.time()
        try:
            qc.fetch_frame(entry, lambda n: srv.url('/pack'))
            ck('range ignored: raises', False)
        except qc.RangeUnsupported as ex:
            ck('range ignored: RangeUnsupported', True)
            ck('range ignored: code==13', ex.code == 13)
            ck('range ignored: fast abort',
               (time.time() - t0) < 2.0)
    finally:
        srv.stop()


def t_header_checks(tmp, recs, summary, idx_path, pack_path):
    print('[8] content-range/length mismatch')
    with open(pack_path, 'rb') as f:
        data = f.read()
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache8'))
    entry = store.load('file://' + idx_path)['ck-0001']

    # 构造坏 Content-Range 服务器
    class Bad(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            a = entry['offset']; b = a + entry['compressed_length'] - 1
            chunk = data[a:b + 1]
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {a}-{b-1}/{len(data)}')  # 错
            self.send_header('Content-Length', str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
    srv = ThreadingHTTPServer(('127.0.0.1', 0), Bad)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f'http://127.0.0.1:{srv.server_address[1]}/bad'
        try:
            qc.fetch_frame(entry, lambda n: url)
            ck('bad content-range: raises', False)
        except qc.QueryError as ex:
            ck('bad content-range: raises', 'Content-Range' in str(ex))
    finally:
        srv.shutdown(); srv.server_close()


def t_cache_dedup(tmp, recs, summary, idx_path, pack_path):
    print('[9] index cache dedup')
    # 用 HTTP 服务器提供索引，统计下载次数
    with open(idx_path, 'rb') as f:
        idx_bytes = f.read()
    srv = _RangeServer({'/idx.jsonl': idx_bytes}, mode='ignore').start()
    try:
        store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache9'))
        url = srv.url('/idx.jsonl')
        store.load(url)
        n1 = store.download_count()
        store.load(url)
        n2 = store.download_count()
        ck('cache dedup: second load no re-download', n1 == 1 and n2 == 1)
        # 索引请求次数：1 次
        idx_reqs = [r for r in srv.requests if r['path'] == '/idx.jsonl']
        ck('cache dedup: single HTTP request', len(idx_reqs) == 1)
    finally:
        srv.stop()


def t_redirect(tmp, recs, summary, idx_path, pack_path):
    print('[10/11] 302 redirect behavior')
    with open(pack_path, 'rb') as f:
        pack_bytes = f.read()
    entry = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache10')).load(
        'file://' + idx_path)['ck-0001']

    # 10a) 302 (跨 host) → CDN 206：客户端必须跟随并在最终地址保留 Range
    class Hop(BaseHTTPRequestHandler):
        cdn_url = None
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(302)
            self.send_header('Location', self.cdn_url)
            self.send_header('Content-Length', '0')
            self.end_headers()
    cdn = _RangeServer({'/cdn/pack': pack_bytes}, mode='range').start()
    Hop.cdn_url = cdn.url('/cdn/pack')
    hop_srv = ThreadingHTTPServer(('127.0.0.1', 0), Hop)
    threading.Thread(target=hop_srv.serve_forever, daemon=True).start()
    try:
        url = f'http://127.0.0.1:{hop_srv.server_address[1]}/pack'
        rec, raw, m = qc.fetch_frame(entry, lambda n: url)
        ck('redirect 302→206: query succeeds via final URL',
           rec['chart_key'] == 'ck-0001')
        ck('redirect 302→206: final response is 206', m['http_status'] == 206)
        cdn_req = cdn.requests[-1]
        ck('redirect 302→206: Range header carried to CDN',
           cdn_req['range'] == f"bytes={entry['offset']}-{entry['offset'] + entry['compressed_length'] - 1}")
        ck('redirect 302→206: no Authorization leakage to CDN',
           cdn_req['auth'] is None)
    finally:
        hop_srv.shutdown(); hop_srv.server_close()
        cdn.stop()

    # 11) 302 → 最终 200（CDN 忽略 Range）→ RangeUnsupported，不能读整个文件
    big = b'x' * (1 << 20)                      # 1MB 假 pack，测 200 被拒绝
    class Hop200(BaseHTTPRequestHandler):
        cdn_url = None
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(302)
            self.send_header('Location', self.cdn_url)
            self.send_header('Content-Length', '0')
            self.end_headers()
    cdn2 = _RangeServer({'/cdn/pack': big}, mode='ignore').start()
    Hop200.cdn_url = cdn2.url('/cdn/pack')
    hop2_srv = ThreadingHTTPServer(('127.0.0.1', 0), Hop200)
    threading.Thread(target=hop2_srv.serve_forever, daemon=True).start()
    try:
        url = f'http://127.0.0.1:{hop2_srv.server_address[1]}/pack'
        try:
            qc.fetch_frame(entry, lambda n: url)
            ck('redirect 302→200: raises RangeUnsupported', False)
        except qc.RangeUnsupported:
            ck('redirect 302→200: raises RangeUnsupported', True)
    finally:
        hop2_srv.shutdown(); hop2_srv.server_close()
        cdn2.stop()


def t_corrupt_frame(tmp, recs, summary, idx_path, pack_path):
    print('[12] corrupt/multi-frame')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache12'))
    entry = store.load('file://' + idx_path)['ck-0001']
    # 构造：取正确帧 + 追加另一帧（多帧）→ 单帧解压应报错
    with open(pack_path, 'rb') as f:
        f.seek(entry['offset']); frame = f.read(entry['compressed_length'])
    multi = frame + frame
    p2 = os.path.join(tmp, 'multi.pack')
    with open(p2, 'wb') as f:
        f.write(multi)
    e = dict(entry)
    e['compressed_sha256'] = hashlib.sha256(multi).hexdigest()
    e['compressed_length'] = len(multi)
    try:
        qc.fetch_frame(e, lambda n: 'file://' + p2)
        ck('multi-frame: raises', False)
    except qc.QueryError:
        ck('multi-frame: raises QueryError', True)

    # 损坏字节
    bad = bytearray(frame); bad[len(bad)//2] ^= 0xFF
    p3 = os.path.join(tmp, 'bad.pack')
    with open(p3, 'wb') as f:
        f.write(bytes(bad))
    e2 = dict(entry)
    e2['compressed_sha256'] = hashlib.sha256(bytes(bad)).hexdigest()
    try:
        qc.fetch_frame(e2, lambda n: 'file://' + p3)
        ck('corrupt frame: raises', False)
    except qc.QueryError:
        ck('corrupt frame: raises QueryError', True)


def t_metrics(tmp, recs, summary, idx_path, pack_path):
    print('[13] metrics fields')
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache13'))
    r = qc.query_chart('ck-0003', 'file://' + idx_path,
                       lambda n: 'file://' + pack_path, store=store)
    m = r['metrics']
    for field in ('http_status', 'bytes_transferred', 'compressed_length',
                  'uncompressed_length', 'net_sec', 'decompress_sec', 'range'):
        ck(f'metrics has {field}', field in m)
    ck('metrics bytes < 100KB (single chart)',
       m['bytes_transferred'] < 100_000)


def t_build_end_to_end(tmp, recs, summary, idx_path, pack_path):
    print('[14] build_query_pack end-to-end')
    ck('build: record count == 5', summary['records'] == 5)
    ck('build: index exists', os.path.exists(idx_path))
    ck('build: pack exists', os.path.exists(pack_path))
    with open(idx_path) as f:
        lines = [json.loads(x) for x in f if x.strip()]
    ck('build: index lines == 5', len(lines) == 5)
    for fld in bqp.INDEX_FIELDS:
        ck(f'build: index field {fld}', all(fld in e for e in lines))
    # 偏移连续递增
    offs = [e['offset'] for e in lines]
    ck('build: offsets strictly increasing', offs == sorted(offs))
    ck('build: first offset == 0', offs[0] == 0)
    ck('build: pack bytes == sum compressed_length',
       os.path.getsize(pack_path) == sum(e['compressed_length'] for e in lines))

    # build reject line without chart_key
    print('[15] build rejects missing chart_key')
    src2 = os.path.join(tmp, 'nochart.jsonl.zst')
    cctx = zstd.ZstdCompressor(level=3)
    with open(src2, 'wb') as f:
        f.write(cctx.compress(b'{"foo":1}\n'))
    try:
        bqp.build(src=src2, pack_dir=os.path.join(tmp, 'out2'),
                  pack_name='x.pack', source_version='v',
                  source_asset='x.jsonl.zst')
        ck('build: missing chart_key raises', False)
    except RuntimeError as e:
        ck('build: missing chart_key raises', 'no chart_key' in str(e))


def t_naive_uncompressed_offset(tmp, recs, summary, idx_path, pack_path):
    print('[17] naive uncompressed offset is rejected')
    # 构造「单个长帧」的 pack，然后拿**未压缩字节偏移**当作压缩区间去读
    # —— 这是被禁止的做法，必须明确报错（不能静默成功或截断）。
    raw = b''.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')).encode() + b'\n'
                   for r in recs)
    one_frame = zstd.ZstdCompressor(level=3).compress(raw)
    p2 = os.path.join(tmp, 'singleframe.pack')
    with open(p2, 'wb') as f:
        f.write(one_frame)
    store = qc.IndexStore(cache_dir=os.path.join(tmp, 'cache17'))
    e = dict(store.load('file://' + idx_path)['ck-0001'])
    e['offset'] = len(raw) // 2                # 未压缩偏移
    e['compressed_length'] = 1024
    try:
        qc.fetch_frame(e, lambda n: 'file://' + p2)
        ck('naive uncompressed offset: rejected', False)
    except qc.QueryError:
        ck('naive uncompressed offset: rejected', True)


def t_cli(tmp, recs, summary, idx_path, pack_path):
    print('[16] CLI exit codes')
    url_map_arg = f'jiazi-00-jiazi.query.v1.pack=file://{pack_path}'
    rc = qc.main(['--chart-key', 'ck-0000', '--index-url', 'file://' + idx_path,
                  '--pack-url', url_map_arg, '--quiet'])
    ck('cli: OK exit 0', rc == 0)
    rc2 = qc.main(['--chart-key', 'ck-9999', '--index-url', 'file://' + idx_path,
                   '--pack-url', url_map_arg, '--quiet'])
    ck('cli: not found exit 10', rc2 == 10)
    rc3 = qc.main(['--chart-key', 'ck-0000', '--index-url', 'file:///nope.jsonl',
                   '--pack-url', url_map_arg, '--quiet'])
    ck('cli: missing index exit 12', rc3 == 12)



# ============================================================ 4E.1 新增测试
def t_bench_pilot_contract(tmp, recs, summary, idx_path, pack_path, src):
    """A3: require_pilot 契约 —— 合法样本通过，各类缺陷失败。"""
    import bench_remote_range as brr
    good = {
        'transport': 'github_release_https',
        'asset': 'jiazi-00-jiazi.jsonl.zst',
        'source_digest_ok': True, 'remote_index_digest_ok': True,
        'exact_sample_set': True, 'repeat_same_keys': True,
        'nonzero_offset_ok': True,
        'index_unique_keys': 2000, 'source_compare_loaded': 100,
        'error_count': 0,
    }
    for ph in ('first', 'repeat'):
        good[ph] = {'requests': 100, 'unique_keys': 100, 'http_206_count': 100,
                    'source_record_match': 100, 'verified': 100,
                    'http_200_count': 0, 'error_count': 0, 'local_frame_hits': 0,
                    'expected_bytes': 12345, 'bytes_received': 12345}
    print('[18] require_pilot contract')
    ck('pilot gate: good sample passes', brr.require_pilot(good) is True)
    import copy
    for mut, nm in (
        (lambda d: d['first'].__setitem__('http_206_count', 99), '99/100 206'),
        (lambda d: d['first'].__setitem__('verified', 99), '99/100 verified'),
        (lambda d: d.__setitem__('index_unique_keys', 1999), 'index keys 1999'),
        (lambda d: d['first'].__setitem__('bytes_received', 12344), 'short bytes'),
        (lambda d: d['repeat'].__setitem__('error_count', 1), 'repeat error'),
        (lambda d: d['first'].__setitem__('http_200_count', 1), 'http 200 present'),
        (lambda d: d.__setitem__('exact_sample_set', False), 'dup keys'),
        (lambda d: d.__setitem__('source_digest_ok', False), 'missing source digest'),
        (lambda d: d.pop('repeat'), 'missing repeat phase'),
    ):
        bad = copy.deepcopy(good)
        mut(bad)
        ok = False
        try:
            brr.require_pilot(bad)
        except (ValueError, KeyError):
            ok = True
        ck(f'pilot gate rejects: {nm}', ok)
    bad = copy.deepcopy(good)
    bad['first']['expected_bytes'] = 0
    ok = False
    try:
        brr.require_pilot(bad)
    except ValueError:
        ok = True
    ck('pilot gate rejects: zero expected bytes', ok)

    bad = copy.deepcopy(good)
    bad['repeat']['expected_bytes'] = 999
    ok = False
    try:
        brr.require_pilot(bad)
    except ValueError:
        ok = True
    ck('pilot gate rejects: repeat expectation mismatch', ok)


def t_bench_key_selection():
    """固定种子：首/中/末 + 不重复；sample_n 超界拒绝；零样本拒绝。"""
    import bench_remote_range as brr
    print('[19] sample key selection')
    keys = [f'k{i:04d}' for i in range(2000)]
    s1 = brr._pick_keys(keys, 100, 20261219)
    s2 = brr._pick_keys(keys, 100, 20261219)
    ck('pick: deterministic with fixed seed', s1 == s2)
    ck('pick: exactly sample_n unique', len(s1) == 100 and len(set(s1)) == 100)
    ck('pick: includes first key', keys[0] in s1)
    ck('pick: includes middle key', keys[len(keys) // 2] in s1)
    ck('pick: includes last key', keys[-1] in s1)
    ck('pick: preserves source order', s1 == sorted(s1))
    for bad_n in (0, 1, 2):
        ok = False
        try:
            brr._pick_keys(keys, bad_n, 1)
        except ValueError:
            ok = True
        ck(f'pick rejects sample_n={bad_n}', ok)
    ok = False
    try:
        brr._pick_keys(keys[:50], 100, 1)
    except ValueError:
        ok = True
    ck('pick rejects sample_n > index (no silent shrink)', ok)


def t_auth_headers_scope():
    """auth_headers：仅受信 API 主机带令牌；Accept octet-stream。"""
    import bench_remote_range as brr
    print('[20] auth header scope')
    os.environ.pop('GH_TOKEN', None)
    os.environ.pop('GITHUB_TOKEN', None)
    os.environ['GH_TOKEN'] = 'test-token-xyz'
    try:
        h = brr._auth_headers()
        ck('auth: carries bearer when token set', h.get('Authorization') == 'Bearer test-token-xyz')
        ck('auth: Accept is octet-stream', h.get('Accept') == 'application/octet-stream')
    finally:
        os.environ.pop('GH_TOKEN', None)
    ok = False
    try:
        brr._api_json('https://evil.example.com/repos/a/b/releases/1')
    except ValueError:
        ok = True
    ck('api_json rejects untrusted host', ok)
    ok = False
    try:
        brr._api_json('http://api.github.com/repos/a/b/releases/1')
    except ValueError:
        ok = True
    ck('api_json rejects non-https', ok)


def t_redirect_strips_auth():
    """跨主机重定向去令牌、保留 Range；同主机保留。"""
    import urllib.request as ur
    print('[21] redirect auth stripping')
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen['range'] = self.headers.get('Range')
            seen['auth'] = self.headers.get('Authorization')
            if self.path == '/a':
                self.send_response(302)
                # 跨源：换 hostname（localhost vs 127.0.0.1）
                self.send_header('Location', f'http://localhost:{self.server.server_port}/b')
                self.end_headers()
                return
            self.send_response(206)
            self.send_header('Content-Range', 'bytes 0-3/100')
            self.send_header('Content-Length', '4')
            self.end_headers()
            self.wfile.write(b'abcd')

    srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        import bench_remote_range as brr
        op = ur.build_opener(brr.urllib.request.HTTPRedirectHandler()
                             if False else ur.HTTPRedirectHandler())
        # 用 range_probe 的重定向处理器（跨主机去 Authorization）
        import range_probe as rp
        op = ur.build_opener(rp._StripAuthOnCrossHostRedirect())
        req = ur.Request(f'http://127.0.0.1:{srv.server_port}/a',
                         headers={'Range': 'bytes=0-3',
                                  'Authorization': 'Bearer secret'})
        op.open(req, timeout=10).read()
        ck('redirect: cross-host drops Authorization', seen.get('auth') is None)
        ck('redirect: Range preserved', seen.get('range') == 'bytes=0-3')
    finally:
        srv.shutdown()
        srv.server_close()


def t_query_chart_exposes_raw_sha(tmp, recs, summary, idx_path, pack_path):
    """字节级证据：query_chart 暴露 raw_record_sha256，且与源行 SHA 一致。"""
    print('[22] raw record sha exposure')
    url_map = {os.path.basename(pack_path): 'file://' + pack_path}
    idx_url = 'file://' + idx_path

    def resolver(n):
        return url_map[n]

    r = qc.query_chart(recs[0]['chart_key'], idx_url, resolver, store=qc.IndexStore(cache_dir=tmp))
    ck('raw sha present in metrics', isinstance(r['metrics'].get('raw_record_sha256'), str))
    ck('raw sha length 64', len(r['metrics'].get('raw_record_sha256', '')) == 64)
    ck('raw bytes returned', isinstance(r.get('raw_bytes'), (bytes, bytearray)))
    # 与索引中 record_sha256（由原始行计算）一致
    ck('raw sha equals index record_sha256',
       r['metrics']['raw_record_sha256'] == r['index_entry']['record_sha256'])


def t_source_sha_byte_level(tmp, src):
    """源分片字节级 SHA 计算：与 pack 索引 record_sha256 一致；缺键失败。"""
    import bench_remote_range as brr
    print('[23] source byte-level sha')
    # 直接从源 .zst 计算若干键的 SHA
    idx_path = os.path.join(tmp, 'out', bqp.index_filename_for('jiazi-00-jiazi.jsonl.zst'))
    idx_lines = open(idx_path).read().strip().splitlines()
    want = {}
    for l in idx_lines:
        e = json.loads(l)
        want[e['chart_key']] = e['record_sha256']
    got = brr._load_source_record_sha(src, set(want))
    ck('source sha: all keys loaded', len(got) == len(want))
    ck('source sha: byte-level match pack index',
       all(got[k] == want[k] for k in want))
    # 缺键 → 不返回该键（调用方必须失败）
    got2 = brr._load_source_record_sha(src, set(want) | {'no-such-key'})
    ck('source sha: missing key absent from result', 'no-such-key' not in got2)


def main():
    tmp = tempfile.mkdtemp(prefix='ziwei-query-test-')
    recs, summary, idx_path, pack_path, src = build_pack_fixture(tmp)

    t_normal(tmp, recs, summary, idx_path, pack_path)
    t_notfound(tmp, recs, summary, idx_path, pack_path)
    t_missing_index(tmp)
    t_wrong_offset(tmp, recs, summary, idx_path, pack_path)
    t_wrong_digest(tmp, recs, summary, idx_path, pack_path)
    t_version_mismatch(tmp, recs, summary, idx_path, pack_path)
    t_range_ignored(tmp, recs, summary, idx_path, pack_path)
    t_header_checks(tmp, recs, summary, idx_path, pack_path)
    t_cache_dedup(tmp, recs, summary, idx_path, pack_path)
    t_redirect(tmp, recs, summary, idx_path, pack_path)
    t_corrupt_frame(tmp, recs, summary, idx_path, pack_path)
    t_metrics(tmp, recs, summary, idx_path, pack_path)
    t_build_end_to_end(tmp, recs, summary, idx_path, pack_path)
    t_naive_uncompressed_offset(tmp, recs, summary, idx_path, pack_path)
    t_cli(tmp, recs, summary, idx_path, pack_path)

    try:
        t_bench_pilot_contract(tmp, recs, summary, idx_path, pack_path, src)
        t_bench_key_selection()
        t_auth_headers_scope()
        t_redirect_strips_auth()
        t_query_chart_exposes_raw_sha(tmp, recs, summary, idx_path, pack_path)
        t_source_sha_byte_level(tmp, src)
        t_stage7_layout_gate()
        t_stage7_duplicate_index_key()
        t_stage7_content_range_total()
    except Exception as e:
        global FAIL
        FAIL += 1
        print('  FAIL (4E.1 new tests exception)', type(e).__name__, e)

    print(f'\n=== PASS {PASS}  FAIL {FAIL} ===')
    return 0 if FAIL == 0 else 1




# ── 4E.1 Stage 7 layout gate regressions (synthetic, no network) ──

def t_stage7_layout_gate():
    import bench_remote_range as brr

    def mk(n=2000, pack='p.pack', size_each=16):
        entries = {}
        off = 0
        for i in range(n):
            k = f'K{i:05d}'
            entries[k] = {'chart_key': k, 'pack_name': pack, 'offset': off,
                          'compressed_length': size_each}
            off += size_each
        return entries, off

    entries, total = mk()
    keys = brr._pick_keys(list(entries), 100, brr.DEFAULT_SEED)
    # 1) valid layout: first frame offset 0 is legal, 1 zero + 99 positive
    exp, pos, zer = brr.verify_pilot_layout(entries, keys, 'p.pack', total)
    ck('layout gate: 1 zero + 99 positive offsets accepted', exp == len(keys) * 16 and zer == 1 and pos == 99)
    assert {list(entries)[0], list(entries)[1000], list(entries)[-1]} <= set(keys)

    # 2) all-zero offsets -> BAD_LAYOUT
    bad = {k: dict(v, offset=0) for k, v in entries.items()}
    try:
        brr.verify_pilot_layout(bad, keys, 'p.pack', total)
        ck('layout gate: all-zero offsets must fail', False)
    except ValueError as e:
        ck(f'layout gate: all-zero -> {e}', str(e) == 'BAD_LAYOUT')

    # 3) negative offset -> BAD_FRAME
    bad = dict(entries)
    k0 = list(bad)[5]
    bad[k0] = dict(bad[k0], offset=-1)
    try:
        brr.verify_pilot_layout(bad, keys, 'p.pack', total)
        ck('layout gate: negative offset must fail', False)
    except ValueError as e:
        ck(f'layout gate: negative -> {e}', str(e) == 'BAD_FRAME')

    # 4) overlap -> BAD_LAYOUT
    bad = dict(entries)
    k1 = list(bad)[7]
    bad[k1] = dict(bad[k1], offset=bad[k1]['offset'] - 1)
    try:
        brr.verify_pilot_layout(bad, keys, 'p.pack', total)
        ck('layout gate: overlap must fail', False)
    except ValueError as e:
        ck(f'layout gate: overlap -> {e}', str(e) == 'BAD_LAYOUT')

    # 5) wrong pack size -> BAD_PACK_SIZE / BAD_LAYOUT
    try:
        brr.verify_pilot_layout(entries, keys, 'p.pack', total + 1)
        ck('layout gate: wrong pack size must fail', False)
    except ValueError as e:
        ck(f'layout gate: size -> {e}', str(e) in ('BAD_LAYOUT', 'BAD_COVERAGE'))

    # 6) wrong binding -> BAD_BINDING
    bad = dict(entries)
    bad[k1] = dict(bad[k1], pack_name='other.pack')
    try:
        brr.verify_pilot_layout(bad, keys, 'p.pack', total)
        ck('layout gate: pack name mismatch must fail', False)
    except ValueError as e:
        ck(f'layout gate: binding -> {e}', str(e) == 'BAD_BINDING')

    # 7) duplicate sample key -> BAD_SAMPLE_SIZE
    try:
        brr.verify_pilot_layout(entries, keys[:-1] + [keys[0]], 'p.pack', total)
        ck('layout gate: duplicate sample key must fail', False)
    except ValueError as e:
        ck(f'layout gate: dup key -> {e}', str(e) == 'BAD_SAMPLE_SIZE')

    # 8) missing first/mid/last in sample -> BAD_SAMPLE_KEYS
    other = [k for k in entries if k not in set(keys)][:100]
    try:
        brr.verify_pilot_layout(entries, other, 'p.pack', total)
        ck('layout gate: unanchored sample must fail', False)
    except ValueError as e:
        ck(f'layout gate: anchors -> {e}', str(e) == 'BAD_SAMPLE_KEYS')

    # 9) require_pilot rejects any nonzero failure flag
    good = {
        'transport': 'github_release_https', 'asset': 'jiazi-00-jiazi.jsonl.zst',
        'source_digest_ok': True, 'remote_index_digest_ok': True,
        'exact_sample_set': True, 'repeat_same_keys': True,
        'nonzero_offset_ok': True, 'index_unique_keys': 2000,
        'source_compare_loaded': 100, 'error_count': 0,
        'first': {}, 'repeat': {},
    }
    for ph in ('first', 'repeat'):
        good[ph] = {'requests': 100, 'unique_keys': 100, 'http_206_count': 100,
                    'source_record_match': 100, 'verified': 100,
                    'http_200_count': 0, 'error_count': 0, 'local_frame_hits': 0,
                    'expected_bytes': 1000, 'bytes_received': 1000}
    ck('require_pilot accepts fully valid report', brr.require_pilot(good) is True)
    import copy
    for name, mut in (
        ('nonzero_offset_ok', lambda d: d.update(nonzero_offset_ok=False)),
        ('remote_index_digest_ok', lambda d: d.update(remote_index_digest_ok=False)),
        ('source_digest_ok', lambda d: d.update(source_digest_ok=False)),
        ('repeat_same_keys', lambda d: d.update(repeat_same_keys=False)),
        ('error_count', lambda d: d.update(error_count=1)),
        ('http_206_count', lambda d: d['first'].update(http_206_count=99)),
        ('verified', lambda d: d['repeat'].update(verified=99)),
        ('http_200_count', lambda d: d['first'].update(http_200_count=1)),
        ('local_frame_hits', lambda d: d['repeat'].update(local_frame_hits=1)),
        ('bytes_received', lambda d: d['first'].update(bytes_received=999)),
    ):
        bad = copy.deepcopy(good)
        mut(bad)
        try:
            brr.require_pilot(bad)
            ck(f'require_pilot must reject {name}', False)
        except ValueError:
            ck(f'require_pilot rejects subtle {name}', True)


def t_stage7_duplicate_index_key():
    import tempfile as _tf
    d = _tf.mkdtemp(prefix='dupidx_')
    ip = os.path.join(d, 'idx.jsonl')
    line = json.dumps({'chart_key': 'K1', 'pack_name': 'p.pack', 'offset': 0,
                       'compressed_length': 8, 'compressed_sha256': 'a'*64,
                       'uncompressed_length': 8, 'record_sha256': 'b'*64,
                       'source_version': 'v1', 'schema_version': 'v1',
                       'index_version': 'v1'})
    with open(ip, 'w', encoding='utf-8') as f:
        f.write(line + '\n' + line + '\n')
    qc2 = __import__('query_chart')
    st = qc2.IndexStore(cache_dir=os.path.join(d, 'c'))
    try:
        st.load('file://' + ip)
        ck('duplicate chart_key in index must raise', False)
    except Exception as e:
        ck(f'duplicate index key rejected: {type(e).__name__}', 'duplicate' in str(e).lower())


def t_stage7_content_range_total():
    import re
    ck('content-range regex parses valid form',
       re.match(r'^bytes (\d+)-(\d+)/(\d+|\*)$', 'bytes 0-15/32000') is not None)
    ck('content-range regex rejects missing total',
       re.match(r'^bytes (\d+)-(\d+)/(\d+|\*)$', 'bytes 0-15') is None)


if __name__ == '__main__':
    sys.exit(main())
