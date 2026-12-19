#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fe_schema_probe.py — B 线数据形状探测（必须在云端 runner 内运行，勿在 Mac 上跑）

目的
----
真实 JSONL 结构尚未被探测。本脚本**流式**解压一片分片的**前 N 条记录**，
只读前几 MB 压缩流就停止，绝不落盘整片。输出 JSON：

  - 顶层 key 列表（union / intersection）
  - chart_key 字段名候选（自动排序）
  - 本命 / 大限 / 流年 三层的真实结构与字段名
  - 每盘实际「段数」（递归计数：所有 dict 节点）

硬约束
------
  - 不把 640MB 分片下载到本地磁盘（含 /tmp）。默认从 Release 远端以
    「流式 Range / 流式 GET + 提前 close」方式读；--local 仅限 runner 内使用。
  - 只读原始附件；本脚本不写任何数据文件（除 --out 指定的 JSON）。

用法
----
  # 云端 runner，从 Release 流式探测（不落盘整片）
  python3 sync/fe_schema_probe.py \
      --repo zengxinyu2413-creator/ziwei-dataset --tag final-edition-original \
      --asset jiazi-00-jiazi.jsonl.zst --records 3 \
      --remote --max-bytes 8000000 --out /tmp/probe.json

  # 已有本地分片（仅允许在 runner 的临时目录内，例如刚同步的 runner job）
  python3 sync/fe_schema_probe.py --asset jiazi-00-jiazi.jsonl.zst \
      --records 3 --local /path/on/runner/jiazi-00-jiazi.jsonl.zst --out /tmp/probe.json

  注意：--remote 需要「按 Range 前缀流式读」。若服务器不支持 Range（返回 200），
  本脚本只读 max_bytes 字节就 close，不会下载整片（但会让实测报告 range_supported=false）。
  Range 支持性由 sync/range_probe.py 单独实测。
"""
import argparse
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

import zstandard as zstd

DEFAULT_REPO = os.environ.get('REPO', 'zengxinyu2413-creator/ziwei-dataset')
DEFAULT_TAG = os.environ.get('TAG', 'final-edition-original')

# 候选 chart key 字段名（按优先级尝试）
CHART_KEY_CANDIDATES = [
    'chart_key', 'chartKey', 'key', 'k', 'id', 'uid', 'uuid', 'hash',
    'chart_id', 'chartId', 'chart_hash', 'fingerprint', 'chart',
]
# 兼容「嵌套」chart_key：例如 {"meta": {"key": ...}}
NESTED_SEARCH_DEPTH = 3


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- remote readers
def _gh_headers(accept='application/octet-stream', auth=None):
    h = {'Accept': accept, 'User-Agent': 'ziwei-fe-schema-probe/1.0'}
    if auth:
        h['Authorization'] = auth
    return h


class _NoAuthCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """跟随重定向，但跨主机时剥掉 Authorization（避免令牌泄露给
    objects.githubusercontent.com 等第三方域名）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        old_host = urllib.parse.urlparse(req.full_url).netloc
        new_host = urllib.parse.urlparse(newurl).netloc
        if old_host != new_host:
            for k in list(new.headers):
                if k.lower() == 'authorization':
                    del new.headers[k]
            new.unredirected_hdrs.pop('Authorization', None)
        return new


_OPENER = urllib.request.build_opener(_NoAuthCrossHostRedirect())


def _gh_get_json(url, token=None):
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-fe-schema-probe/1.0'}
    if token:
        h['Authorization'] = f'Bearer {token}'
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def _find_release(repo, tag, token=None, release_id=None):
    """草稿 Release 对无权限/列表接口不可见 → 优先按 release_id 直取。
    返回 (release_json, matched_by)。"""
    if release_id:
        rel = _gh_get_json(
            f'https://api.github.com/repos/{repo}/releases/{release_id}', token)
        if tag and rel.get('tag_name') != tag:
            raise SystemExit(
                f'release_id={release_id} tag mismatch: got {rel.get("tag_name")!r}, want {tag!r}')
        return rel, 'release_id'
    try:
        return _gh_get_json(
            f'https://api.github.com/repos/{repo}/releases/tags/{tag}', token), 'tag'
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    page = 1
    while page <= 10:
        batch = _gh_get_json(
            f'https://api.github.com/repos/{repo}/releases?per_page=100&page={page}', token)
        for x in batch:
            if x.get('tag_name') == tag:
                return x, 'list'
        if len(batch) < 100:
            break
        page += 1
    raise SystemExit(f'release not found: tag={tag!r} release_id={release_id}')


def resolve_asset_url(repo, tag, asset_name, token=None, release_id=None):
    """按 release(优先 ID)+asset 名解析下载地址。
    草稿 Release 的资产 API url 为
    /repos/{repo}/releases/assets/{asset_id}，需 Accept: application/octet-stream。
    返回 (download_url, size, asset_id)。"""
    rel, _how = _find_release(repo, tag, token=token, release_id=release_id)
    for a in rel.get('assets', []):
        if a.get('name') == asset_name:
            url = a.get('url') or a.get('browser_download_url')
            return url, a.get('size'), a.get('id')
    raise SystemExit(
        f'asset not found: {asset_name} (tag={tag} release_id={release_id})')


def open_remote_prefix_stream(url, token=None, max_bytes=8_000_000, timeout=60):
    """向 Release 资产发起「流式 GET / 带 Range」请求，只读 max_bytes 就 close。

    不落盘。若服务器忽略 Range 返回 200，会带 Content-Length 整个文件大小，
    我们只从 socket 读 max_bytes 然后 close —— 不下载整片。
    返回 (stream: io.BufferedReader-like, meta dict)。
    """
    auth = f'Bearer {token}' if token else None
    h = _gh_headers(auth=auth)
    # 显式 Range: 0..max_bytes-1：若支持则 206；不支持则 200（只读 max_bytes）
    h['Range'] = f'bytes=0-{max_bytes - 1}'
    req = urllib.request.Request(url, headers=h)
    try:
        resp = _OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        # 某些 CDN 对 Range 边界越界会回 416；退化为不带 Range 的流式 GET
        if e.code == 416 and 'Range' in h:
            h.pop('Range', None)
            req = urllib.request.Request(url, headers=h)
            resp = _OPENER.open(req, timeout=timeout)
        else:
            raise
    meta = {
        'status': resp.status,
        'content_range': resp.headers.get('Content-Range'),
        'content_length': resp.headers.get('Content-Length'),
        'accept_ranges': resp.headers.get('Accept-Ranges'),
        'final_url': resp.geturl(),
        'range_requested': True,
    }
    return resp, meta


def iter_remote_prefix(resp, max_bytes):
    """只读 max_bytes 从流中产出 bytes，随后 close 释放。"""
    got = 0
    try:
        while got < max_bytes:
            chunk = resp.read(min(1 << 16, max_bytes - got))
            if not chunk:
                break
            got += len(chunk)
            yield chunk
    finally:
        try:
            resp.close()
        except Exception:
            pass


# ---------------------------------------------------------------- line extraction
class _ChunkStream:
    """把一个 bytes 迭代器包成最小 file-like（给 zstd.stream_reader 用）。"""

    def __init__(self, byte_iter):
        self._it = iter(byte_iter)
        self._buf = b''
        self._eof = False

    def read(self, n=-1):
        if n is None or n < 0:
            n = 1 << 20
        while not self._eof and len(self._buf) < n:
            try:
                chunk = next(self._it)
            except StopIteration:
                self._eof = True
                break
            if chunk:
                self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out


def iter_prefix_lines(byte_iter, want_lines=3, max_raw=64 * 1024 * 1024):
    """流式解压 + 按 \\n 切行，只产出前 want_lines 行原文（bytes）。"""
    dctx = zstd.ZstdDecompressor()
    raw_seen = 0

    def input_gen():
        nonlocal raw_seen
        for chunk in byte_iter:
            raw_seen += len(chunk)
            yield chunk

    stream = _ChunkStream(input_gen())
    reader = dctx.stream_reader(stream)
    buf = bytearray()
    lines = []
    try:
        while len(lines) < want_lines and raw_seen < max_raw:
            piece = reader.read(1 << 16)
            if not piece:
                break
            buf.extend(piece)
            while True:
                idx = buf.find(b'\n')
                if idx < 0:
                    break
                line = bytes(buf[:idx])
                del buf[:idx + 1]
                if line.strip():
                    lines.append(line)
                if len(lines) >= want_lines:
                    break
    finally:
        try:
            reader.close()
        except Exception:
            pass
    return lines


# ---------------------------------------------------------------- schema analysis
def _type_name(v):
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'bool'
    if isinstance(v, (int, float)):
        return 'number'
    if isinstance(v, str):
        return 'string'
    if isinstance(v, list):
        return 'array'
    if isinstance(v, dict):
        return 'object'
    return type(v).__name__


def _count_segments(node):
    """递归计数所有 dict 节点 = 「段」数（本命维/大限步/流年步 每维一个 dict）。"""
    if isinstance(node, dict):
        return 1 + sum(_count_segments(v) for v in node.values())
    if isinstance(node, list):
        return sum(_count_segments(v) for v in node)
    return 0


def _dict_skeleton(d, depth=2):
    """返回 dict 的结构骨架（字段名 → 类型），depth 控制展开。"""
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and depth > 0:
            out[k] = {'_type': 'object', '_keys': _dict_skeleton(v, depth - 1)}
        elif isinstance(v, list):
            out[k] = {'_type': 'array', '_len': len(v),
                      '_elem_type': _type_name(v[0]) if v else None}
            if v and isinstance(v[0], dict) and depth > 0:
                out[k]['_elem_keys'] = _dict_skeleton(v[0], depth - 1)
        else:
            out[k] = {'_type': _type_name(v)}
    return out


def _find_chart_key(obj):
    """在顶层 + 浅层嵌套里找 chart_key 候选。

    返回 (field_path, value, source)。无法判定时返回 (None, None, 'none')。
    """
    # 1) 顶层直接候选（按优先级）
    for c in CHART_KEY_CANDIDATES:
        if c in obj and isinstance(obj[c], (str, int)):
            # 排除明显的数值/长度字段
            if isinstance(obj[c], int):
                continue
            return c, obj[c], 'top_candidate'
    # 2) 浅层嵌套
    def walk(o, path, depth):
        if depth < 0 or not isinstance(o, dict):
            return None
        for c in CHART_KEY_CANDIDATES:
            if c in o and isinstance(o[c], str):
                return '.'.join(path + [c]), o[c], 'nested_candidate'
        for k, v in o.items():
            if isinstance(v, dict):
                r = walk(v, path + [k], depth - 1)
                if r:
                    return r
        return None
    r = walk(obj, [], NESTED_SEARCH_DEPTH)
    if r:
        return r
    # 3) 兜底：找第一个看似 sha256 的 64-hex 字符串
    def scan(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                r = scan(v, path + [k])
                if r:
                    return r
        elif isinstance(o, str) and len(o) == 64 and all(c in '0123456789abcdef' for c in o.lower()):
            return '.'.join(path), o, 'sha256_heuristic'
        elif isinstance(o, list):
            for i, v in enumerate(o[:2]):
                r = scan(v, path + [f'[0]'])
                if r:
                    return r
        return None
    r = scan(obj, [])
    if r:
        return r
    return None, None, 'none'


def _layer_keys(obj):
    """把顶层字段分成 本命/大限/流年 三层候选。"""
    out = {'natal': None, 'daxian': None, 'liunian': None, 'other_top': []}
    for k, v in obj.items():
        kl = k.lower()
        if any(s in kl for s in ('daxian', 'daxian', 'limit', 'decade', 'daxian_steps')):
            out['daxian'] = k
        elif any(s in kl for s in ('liunian', 'annual', 'year', 'yearly')):
            out['liunian'] = k
        elif any(s in kl for s in ('natal', 'benming', 'native', 'chart', 'base', 'body')):
            out['natal'] = k
        else:
            out['other_top'].append(k)
    return out


def analyze_records(records):
    """对前 N 条记录做结构分析。"""
    if not records:
        return {'error': 'no_records'}
    top_keys_union = []
    top_keys_inter = None
    for r in records:
        ks = list(r.keys())
        for k in ks:
            if k not in top_keys_union:
                top_keys_union.append(k)
        top_keys_inter = set(ks) if top_keys_inter is None else (top_keys_inter & set(ks))

    r0 = records[0]
    ck_path, ck_val, ck_src = _find_chart_key(r0)

    layers = _layer_keys(r0)

    # 每盘段数（第一个记录）
    segments = _count_segments(r0)

    # 三层结构
    layer_detail = {}
    for name in ('natal', 'daxian', 'liunian'):
        lk = layers.get(name)
        if not lk or lk not in r0:
            layer_detail[name] = {'present': False}
            continue
        v = r0[lk]
        info = {'present': True, 'field': lk, 'type': _type_name(v)}
        if isinstance(v, dict):
            info['keys'] = list(v.keys())
            info['skeleton'] = _dict_skeleton(v, depth=1)
            info['segments'] = _count_segments(v)
        elif isinstance(v, list):
            info['len'] = len(v)
            info['elem_type'] = _type_name(v[0]) if v else None
            if v and isinstance(v[0], dict):
                info['elem_keys'] = list(v[0].keys())
                info['skeleton'] = _dict_skeleton(v[0], depth=1)
            info['segments'] = _count_segments(v)
        layer_detail[name] = info

    # 如果没识别出三层字段名，就输出整个顶层骨架供人工判定
    top_skeleton = _dict_skeleton(r0, depth=1)

    return {
        'record_count_analyzed': len(records),
        'top_keys_union': top_keys_union,
        'top_keys_intersection': sorted(top_keys_inter) if top_keys_inter is not None else [],
        'chart_key': {'path': ck_path, 'value': ck_val, 'source': ck_src},
        'layers': layers,
        'layer_detail': layer_detail,
        'segments_per_record_recursive_dicts': segments,
        'top_skeleton': top_skeleton,
    }


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description='fe_schema_probe: 流式探测分片前 N 条记录结构')
    ap.add_argument('--repo', default=DEFAULT_REPO, help='GitHub repo owner/name')
    ap.add_argument('--tag', default=DEFAULT_TAG, help='Release tag')
    ap.add_argument('--release-id', type=int, default=None,
                    help='草稿 Release 的 ID（草稿必须按 ID 访问）')
    ap.add_argument('--asset', default='jiazi-00-jiazi.jsonl.zst', help='分片附件名')
    ap.add_argument('--records', type=int, default=3, help='探测记录数（默认 3）')
    ap.add_argument('--remote', action='store_true', help='从 Release 流式读取（不落盘整片）')
    ap.add_argument('--local', default='', help='本地分片路径（仅 runner 内临时目录）')
    ap.add_argument('--max-bytes', type=int, default=8_000_000,
                    help='remote 模式最多读多少压缩字节（默认 8MB，足够 3 条）')
    ap.add_argument('--token', default=os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN'),
                    help='可选 GitHub token（私有资产用；公开资产无需）')
    ap.add_argument('--out', default='', help='写 JSON 到文件（可选）')
    args = ap.parse_args(argv)

    t0 = time.time()
    transport = {}
    try:
        if args.local:
            if not os.path.exists(args.local):
                raise SystemExit(f'local file not found: {args.local}')
            with open(args.local, 'rb') as f:
                byte_iter = iter(lambda: f.read(1 << 16), b'')
                lines = iter_prefix_lines(byte_iter, want_lines=args.records)
            transport = {'mode': 'local', 'path': args.local,
                         'file_size': os.path.getsize(args.local)}
        else:
            if not args.remote:
                raise SystemExit('必须指定 --remote 或 --local（不会自动下载整片）')
            url, size, _aid = resolve_asset_url(args.repo, args.tag, args.asset,
                                                token=args.token, release_id=args.release_id)
            resp, meta = open_remote_prefix_stream(url, token=args.token, max_bytes=args.max_bytes)
            transport = {'mode': 'remote', 'asset_url': url, 'asset_size': size, **meta}
            lines = iter_prefix_lines(iter_remote_prefix(resp, args.max_bytes), want_lines=args.records)
    except SystemExit:
        raise
    except Exception as e:
        print(json.dumps({'error': f'{type(e).__name__}: {e}', 'transport': transport},
                        ensure_ascii=False, indent=1))
        return 2

    transport['compressed_bytes_read'] = None  # filled below

    records = []
    parse_errors = []
    for i, raw in enumerate(lines):
        try:
            records.append(json.loads(raw.decode('utf-8')))
        except Exception as e:
            parse_errors.append(f'line {i}: {type(e).__name__}: {e}')

    result = {
        'probe_version': 'fe-schema-probe-v1',
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'asset': args.asset,
        'repo': args.repo,
        'tag': args.tag,
        'transport': transport,
        'raw_line_count': len(lines),
        'raw_line_bytes': [len(x) for x in lines],
        'parse_errors': parse_errors,
        'analysis': analyze_records(records) if records else {'error': 'no_records_parsed'},
        'elapsed_sec': round(time.time() - t0, 3),
    }

    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        log(f'wrote {args.out}')
    print(text)
    return 0 if records else 1


if __name__ == '__main__':
    sys.exit(main())
