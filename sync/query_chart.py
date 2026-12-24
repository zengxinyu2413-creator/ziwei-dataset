#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""query_chart.py — B 线：基于 GitHub Releases 单盘远程查询（纯 HTTP 客户端）

设计
----
  - 索引（query_index_<stem>.jsonl）里每盘一条：offset / compressed_length 是
    **独立 zstd 帧在 pack 文件里的压缩字节偏移**（合法按帧随机读；不是「单长帧
    未压缩偏移」）。
  - 客户端流程：
      1) 取索引（同一 asset 本地缓存，不重复下载）
      2) 按 chart_key 查索引条目
      3) 向 pack 资产发 `Range: bytes=offset-(offset+len-1)`
      4) 校验 HTTP 206 / Content-Range / Content-Length / 实际字节数
         —— 若回 200（服务器忽略 Range）立刻中止，**绝不读整个文件**
      5) 校验 compressed_sha256 → 解压独立帧 → 校验 uncompressed_length →
         校验 record_sha256 → 校验 chart_key 一致
      6) 任何失败明确抛 QueryError（禁止静默回退）

状态语义（QUERY_NOT_READY）
---------------------------
  本客户端依赖两层条件：
    (a) 索引文件可读且含该 chart_key（派生查询层已构建并发布）
    (b) 前端 Range 行为实测通过（206 而非 200）
  任一不满足 → 返回明确状态码 `QUERY_NOT_READY`（退出码 12），不静默回退到
  整片下载，也不假装成功。

用法
----
  # 本地/合成验证（不走网络）：file:// 作为 URL，见 test_query_chart.py
  python3 sync/query_chart.py --chart-key <KEY> \
      --index-url file:///path/query_index_jiazi-00-jiazi.jsonl \
      --url-map pack_name=file:///path/jiazi-00-jiazi.query.v1.pack

  # 真实：索引在 Release，pack 在 Release；URL 可由 GitHub API 解析或 --url-map 指定
  python3 sync/query_chart.py --chart-key <KEY> \
      --repo zengxinyu2413-creator/ziwei-dataset --tag query-pilot-v1 \
      --index-asset query_index_jiazi-00-jiazi.jsonl
"""
import argparse
import re
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from github_request import github_request

import zstandard as zstd

# ---- 退出码 ----------------------------------------------------------------
RC_OK = 0
RC_NOT_FOUND = 10          # chart_key 不在索引里
RC_ERROR = 11              # 其它明确错误（索引损坏/校验失败/HTTP 异常）
RC_QUERY_NOT_READY = 12    # QUERY_NOT_READY：索引缺失或 Range 不支持
RC_RANGE_UNSUPPORTED = 13  # 服务器忽略 Range（返回 200）

# ---- 常量 ------------------------------------------------------------------
DEFAULT_TIMEOUT = 60
MAX_INDEX_BYTES = 256 * 1024 * 1024      # 索引合理性上限（远小于 pack）
CACHE_DIR = os.environ.get('ZIWEI_QUERY_CACHE', os.path.join(os.path.expanduser('~'), '.cache', 'ziwei-query'))


class QueryError(Exception):
    """基类：所有可解释失败。保留 code 便于 CLI 退出码。"""
    code = RC_ERROR

    def __init__(self, message, code=None):
        super().__init__(message)
        if code is not None:
            self.code = code


class ChartNotFound(QueryError):
    code = RC_NOT_FOUND


class RangeUnsupported(QueryError):
    code = RC_RANGE_UNSUPPORTED


class QueryNotReady(QueryError):
    code = RC_QUERY_NOT_READY


# ---- 工具 ------------------------------------------------------------------
def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def _is_http(url):
    return url.startswith('http://') or url.startswith('https://')


def _is_file(url):
    return url.startswith('file://')


def _file_path(url):
    p = urllib.parse.urlparse(url).path
    return urllib.parse.unquote(p)


class _NoRedirectAuth(urllib.request.HTTPRedirectHandler):
    """自定义重定向：跨域名去 Authorization；记录跳转链。"""

    # 记录最终是否需要带 Authorization：只在首跳（同一 host）保留
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        # 跨域名/跨端口：剔除 Authorization（不把 token 交给 CDN 域名）
        old = urllib.parse.urlparse(req.full_url)
        newu = urllib.parse.urlparse(newurl)
        if (old.hostname, old.port) != (newu.hostname, newu.port):
            for h in ('Authorization',):
                try:
                    new.remove_header(h)
                except Exception:
                    pass
        return new


def http_range_get(url, start, end, headers=None, timeout=DEFAULT_TIMEOUT,
                   max_redirects=5, recorder=None, expected_total=None):
    """发 Range 请求，返回 (status, headers_dict, body_bytes[, meta])。

    约束：
      - 若返回 200（服务器忽略 Range）→ 抛 RangeUnsupported，**不读整个 body**。
      - 302 重定向：验证最终地址的 Range 行为；重新带 Range 发 GET。
      - 不把 Authorization 传给重定向域名。
    """
    if end < start:
        raise QueryError(f'invalid range: {start}-{end}')
    h = {'Range': f'bytes={start}-{end}',
         'Accept': 'application/octet-stream',
         'User-Agent': 'ziwei-query-chart/1.0'}
    if headers:
        h.update(headers)

    if _is_file(url):
        return _file_range_get(url, start, end)

    opener = urllib.request.build_opener(_NoRedirectAuth())
    req = github_request(url, headers=h, method='GET')
    hops = []
    try:
        resp = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        hops.append({'url': e.geturl(), 'status': e.code})
        # 416 等：明确报错
        raise QueryError(f'HTTP {e.code} on range {start}-{end}: {e.reason}')

    return _handle_response(resp, start, end, hops, expected_total=expected_total)


def _file_range_get(url, start, end):
    path = _file_path(url)
    with open(path, 'rb') as f:
        f.seek(start)
        data = f.read(end - start + 1)
    return (206, {'Content-Range': f'bytes {start}-{end}/{os.path.getsize(path)}',
                  'Content-Length': str(len(data))}, data, {'hops': []})


def _handle_response(resp, start, end, hops, expected_total=None):
    status = resp.status
    hdrs = {k.lower(): v for k, v in resp.headers.items()}
    hops.append({'url': resp.geturl(), 'status': status})

    if status == 200:
        # 服务器忽略 Range —— 绝不允许读整个文件
        try:
            resp.close()
        except Exception:
            pass
        raise RangeUnsupported(
            f'server ignored Range (HTTP 200) for bytes {start}-{end}; '
            f'content-length={hdrs.get("content-length")} — refusing to read whole file')

    if status != 206:
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'unexpected HTTP {status} for range {start}-{end}')

    # 校验 Content-Range / Content-Length / 实际字节数
    cr = hdrs.get('content-range')
    expect = f'bytes {start}-{end}/'
    if not cr:
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError('missing Content-Range on 206 response')
    if not cr.startswith(expect):
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'Content-Range mismatch: got {cr!r}, expected prefix {expect!r}')
    # 严格解析起止与总长，并核对远端资产大小
    m_cr = re.match(r'^bytes (\d+)-(\d+)/(\d+|\*)$', cr.strip())
    if not m_cr:
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'Content-Range unparsable: {cr!r}')
    cr_start, cr_end, cr_total = int(m_cr.group(1)), int(m_cr.group(2)), m_cr.group(3)
    if cr_start != start or cr_end != end:
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'Content-Range bounds mismatch: {cr_start}-{cr_end} != {start}-{end}')
    if cr_total != '*' and expected_total is not None and int(cr_total) != expected_total:
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'Content-Range total mismatch: {cr_total} != {expected_total}')

    cl = hdrs.get('content-length')
    if cl is not None:
        try:
            cl_i = int(cl)
        except ValueError:
            cl_i = None
        if cl_i is not None and cl_i != (end - start + 1):
            try:
                resp.close()
            except Exception:
                pass
            raise QueryError(f'Content-Length mismatch: header={cl_i} '
                             f'expected={end - start + 1}')

    body = resp.read(end - start + 1 + 1)   # 多读 1 字节以检测越界
    if len(body) != (end - start + 1):
        try:
            resp.close()
        except Exception:
            pass
        raise QueryError(f'actual bytes mismatch: got {len(body)}, '
                         f'expected {end - start + 1}')
    try:
        resp.close()
    except Exception:
        pass
    return status, hdrs, body, {'hops': hops}


# ---- 索引加载（带缓存去重）-------------------------------------------------
class IndexStore:
    """按 index_url 缓存解析后的索引（同一 asset 不重复下载）。"""

    def __init__(self, cache_dir=None):
        self.cache_dir = cache_dir or CACHE_DIR
        self._mem = {}
        self._downloads = 0

    def _cache_key(self, url):
        return hashlib.sha256(url.encode('utf-8')).hexdigest()

    def _cache_path(self, url):
        os.makedirs(self.cache_dir, exist_ok=True)
        return os.path.join(self.cache_dir, self._cache_key(url) + '.index')

    def load(self, index_url, max_bytes=MAX_INDEX_BYTES):
        if index_url in self._mem:
            return self._mem[index_url]
        text = None
        # 1) 本地缓存
        cp = self._cache_path(index_url)
        if _is_file(index_url):
            # file:// 直接读，不缓存（测试用例频繁换文件）
            text = _read_file_text(_file_path(index_url), max_bytes)
        elif os.path.exists(cp):
            text = _read_file_text(cp, max_bytes)
        else:
            text = self._download(index_url, max_bytes)
            try:
                with open(cp, 'wb') as f:
                    f.write(text.encode('utf-8'))
            except OSError:
                pass
        entries = {}
        seen_raw = set()
        for i, line in enumerate(text.splitlines()):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except Exception as ex:
                raise QueryError(f'index line {i} parse error: {ex}')
            for req in ('chart_key', 'pack_name', 'offset', 'compressed_length',
                        'compressed_sha256', 'uncompressed_length', 'record_sha256',
                        'source_version', 'schema_version', 'index_version'):
                if req not in e:
                    raise QueryError(f'index line {i} missing field {req!r}')
            # 重复键必须在写入字典前报错，不能靠字典长度掩盖
            if e['chart_key'] in seen_raw:
                raise QueryError(f'index duplicate chart_key at line {i}')
            seen_raw.add(e['chart_key'])
            entries[e['chart_key']] = e
        self._mem[index_url] = entries
        return entries

    def raw_digest(self, index_url):
        """对远程索引原始字节（不经解析/重排）计算 SHA-256。"""
        text = self._raw_text(index_url)
        return hashlib.sha256(text.encode('utf-8')).hexdigest()

    def _raw_text(self, index_url, max_bytes=MAX_INDEX_BYTES):
        cp = self._cache_path(index_url)
        if os.path.exists(cp):
            return _read_file_text(cp, max_bytes)
        if _is_file(index_url):
            return _read_file_text(_file_path(index_url), max_bytes)
        return self._download(index_url, max_bytes)

    def _download(self, url, max_bytes):
        self._downloads += 1
        h = {}
        tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        if tok and urllib.parse.urlsplit(url)[:2] == ('https', 'api.github.com'):
            h['Authorization'] = 'Bearer ' + tok
        opener = urllib.request.build_opener(_NoRedirectAuth())
        req = github_request(url, headers={**h,
            'Accept': 'application/octet-stream',
            'User-Agent': 'ziwei-query-chart/1.0'})
        try:
            resp = opener.open(req, timeout=DEFAULT_TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise QueryNotReady(f'index asset not found: {url} (HTTP 404)')
            raise QueryError(f'index HTTP {e.code}: {e.reason}')
        with resp:
            cl = resp.headers.get('Content-Length')
            if cl and int(cl) > max_bytes:
                raise QueryError(f'index too large: {cl} > {max_bytes}')
            data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise QueryError('index exceeds max_bytes')
        return data.decode('utf-8')

    def download_count(self):
        return self._downloads


def _read_file_text(path, max_bytes):
    try:
        st = os.path.getsize(path)
    except OSError as e:
        raise QueryNotReady(f'index not found: {path} ({e})')
    if st > max_bytes:
        raise QueryError(f'index too large: {st} > {max_bytes}')
    with open(path, 'rb') as f:
        return f.read().decode('utf-8')


# ---- 单盘查询 --------------------------------------------------------------
def _parse_source_version_parts(source_version):
    """从 source_version（如 final-edition-original）解析 6-8 位日期等可选标签。"""
    return source_version


def fetch_frame(index_entry, url_resolver, source_version_expected=None,
                schema_version_expected=None, timeout=DEFAULT_TIMEOUT,
                auth_headers=None, pack_size=None):
    """按索引条目取一帧并做全部校验。

    url_resolver(pack_name) -> URL（http/https/file）
    返回 (record_dict, record_bytes, metrics dict)
    """
    pack_name = index_entry['pack_name']
    pack_url = url_resolver(pack_name)
    if not pack_url:
        raise QueryNotReady(f'no URL for pack {pack_name!r}')

    # 版本一致性
    if source_version_expected and index_entry.get('source_version') != source_version_expected:
        raise QueryError(
            f"source_version mismatch: index has {index_entry.get('source_version')!r}, "
            f"expected {source_version_expected!r}")
    if schema_version_expected and index_entry.get('schema_version') != schema_version_expected:
        raise QueryError(
            f"schema_version mismatch: index has {index_entry.get('schema_version')!r}, "
            f"expected {schema_version_expected!r}")

    off = index_entry['offset']
    clen = index_entry['compressed_length']
    if not isinstance(off, int) or not isinstance(clen, int) or off < 0 or clen <= 0:
        raise QueryError(f'invalid offset/length: {off}/{clen}')

    t0 = time.perf_counter()
    status, hdrs, body, meta = http_range_get(
        pack_url, off, off + clen - 1, headers=auth_headers, timeout=timeout,
        expected_total=pack_size)
    t_net = time.perf_counter() - t0

    if len(body) != clen:
        raise QueryError(f'range length mismatch: got {len(body)} expected {clen}')

    # compressed_sha256 校验
    got_csha = sha256_bytes(body)
    if got_csha != index_entry['compressed_sha256']:
        raise QueryError(
            f'compressed_sha256 mismatch for pack {pack_name} @ {off}+{clen}: '
            f'got {got_csha}, expected {index_entry["compressed_sha256"]}')

    # 解压独立帧（必须是一个完整 zstd 帧；多帧/残留数据都会报错）
    try:
        dctx = zstd.ZstdDecompressor()
        decompressed = dctx.decompress(body)   # 单帧；若多帧/损坏会抛
    except Exception as e:
        raise QueryError(f'zstd frame decompress failed: {type(e).__name__}: {e}')
    t_decomp = time.perf_counter() - t0 - t_net

    if len(decompressed) != index_entry['uncompressed_length']:
        raise QueryError(
            f'uncompressed_length mismatch: got {len(decompressed)} '
            f'expected {index_entry["uncompressed_length"]}')

    got_rsha = sha256_bytes(decompressed)
    if got_rsha != index_entry['record_sha256']:
        raise QueryError(f'record_sha256 mismatch: got {got_rsha} '
                         f'expected {index_entry["record_sha256"]}')

    try:
        rec = json.loads(decompressed.decode('utf-8'))
    except Exception as e:
        raise QueryError(f'record JSON parse failed: {e}')

    # chart_key 一致性（索引里的 key 必须等于 payload 里的 key）
    from_schema = _extract_chart_key_from_record(rec)
    if from_schema is None:
        raise QueryError('payload has no chart_key (schema mismatch)')
    if from_schema != index_entry['chart_key']:
        raise QueryError(
            f'chart_key mismatch: payload={from_schema!r} index={index_entry["chart_key"]!r}')

    metrics = {
        'http_status': status,
        'bytes_transferred': len(body),
        'local_frame_hits': int(_is_file(pack_url) or bool(meta.get('local_frame_hits'))),
        'fallback': bool(meta.get('fallback')),
        'compressed_length': clen,
        'uncompressed_length': len(decompressed),
        'net_sec': round(t_net, 6),
        'decompress_sec': round(max(t_decomp, 0), 6),
        'range': f'bytes={off}-{off + clen - 1}',
        'hops': meta.get('hops', []),
    }
    return rec, decompressed, metrics


def _extract_chart_key_from_record(rec):
    for k in ('chart_key', 'chartKey', 'key', 'k'):
        v = rec.get(k)
        if isinstance(v, str) and v:
            return v
    for container in ('meta', 'chart', 'header', 'info'):
        sub = rec.get(container)
        if isinstance(sub, dict):
            for kk in ('chart_key', 'chartKey', 'key', 'k'):
                v = sub.get(kk)
                if isinstance(v, str) and v:
                    return v
    return None


# ---- 高层 API --------------------------------------------------------------
def query_chart(chart_key, index_url, url_resolver, *,
                source_version_expected=None, schema_version_expected=None,
                store=None, timeout=DEFAULT_TIMEOUT, auth_headers=None,
                pack_size=None):
    """查询单盘。返回 {'record':..., 'metrics':..., 'index_entry':...}。

    失败均为 QueryError（含 ChartNotFound / QueryNotReady / RangeUnsupported）。
    """
    store = store or IndexStore()
    t_ld0 = time.perf_counter()
    entries = store.load(index_url)
    t_load = time.perf_counter() - t_ld0

    if chart_key not in entries:
        raise ChartNotFound(f'chart_key not in index: {chart_key!r} '
                            f'(index has {len(entries)} entries)')
    entry = entries[chart_key]

    rec, raw, metrics = fetch_frame(
        entry, url_resolver,
        source_version_expected=source_version_expected,
        schema_version_expected=schema_version_expected,
        timeout=timeout, auth_headers=auth_headers, pack_size=pack_size)
    metrics['index_load_sec'] = round(t_load, 6)
    # 字节级证据：解压后原始 payload 的 sha256（未重新序列化）
    metrics['raw_record_sha256'] = sha256_bytes(raw)
    metrics['raw_record_length'] = len(raw)
    return {'record': rec, 'metrics': metrics, 'index_entry': entry,
            'raw_bytes': raw}


# ---- CLI -------------------------------------------------------------------
def _predictable_resolver(url_map, repo=None, tag=None):
    """url_resolver：优先 url_map（pack_name->url），否则 GitHub API 解析。"""
    def resolve(pack_name):
        if url_map and pack_name in url_map:
            return url_map[pack_name]
        if repo and tag:
            return resolve_release_asset_url(repo, tag, pack_name)
        return None
    return resolve


def resolve_release_asset_url(repo, tag, asset_name, token=None):
    tok = token or os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    api = f'https://api.github.com/repos/{repo}/releases/tags/{tag}'
    hdr = {'Accept': 'application/vnd.github+json',
           'X-GitHub-Api-Version': '2022-11-28',
           'User-Agent': 'ziwei-query-chart/1.0'}
    if tok:
        hdr['Authorization'] = 'Bearer ' + tok
    req = github_request(api, headers=hdr)
    with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as r:
        rel = json.load(r)
    for a in rel.get('assets', []):
        if a['name'] == asset_name:
            return a['browser_download_url']
    raise QueryNotReady(f'asset {asset_name!r} not in release {tag!r}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='query_chart: 按 chart_key 远程单盘查询')
    ap.add_argument('--chart-key', required=True)
    ap.add_argument('--index-url', required=True,
                    help='索引文件 URL（file:// 或 https://）')
    ap.add_argument('--pack-url', action='append', default=[],
                    help='pack_name=url，可多次')
    ap.add_argument('--repo', default='')
    ap.add_argument('--tag', default='')
    ap.add_argument('--source-version', default='')
    ap.add_argument('--schema-version', default='')
    ap.add_argument('--out', default='', help='写结果 JSON 到文件')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args(argv)

    url_map = {}
    for kv in args.pack_url:
        if '=' not in kv:
            ap.error(f'--pack-url must be name=url: {kv!r}')
        k, v = kv.split('=', 1)
        url_map[k] = v

    resolver = _predictable_resolver(url_map, args.repo, args.tag)
    store = IndexStore()
    try:
        res = query_chart(
            args.chart_key, args.index_url, resolver,
            source_version_expected=args.source_version or None,
            schema_version_expected=args.schema_version or None,
            store=store)
    except QueryError as e:
        out = {'status': 'QUERY_NOT_READY' if isinstance(e, (QueryNotReady, RangeUnsupported))
                           else ('NOT_FOUND' if isinstance(e, ChartNotFound) else 'ERROR'),
               'code': e.code, 'error': str(e)}
        if args.out:
            with open(args.out, 'w', encoding='utf-8') as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
        if not args.quiet:
            print(json.dumps(out, ensure_ascii=False))
        return e.code

    out = {'status': 'OK', 'chart_key': args.chart_key,
           'metrics': res['metrics'], 'index_entry': res['index_entry'],
           'record_keys': sorted(res['record'].keys())}
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    if not args.quiet:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    return RC_OK


if __name__ == '__main__':
    sys.exit(main())
