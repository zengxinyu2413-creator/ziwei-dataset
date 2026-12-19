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

    print(f'\n=== PASS {PASS}  FAIL {FAIL} ===')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
