#!/usr/bin/env python3
"""
restore_verify.py — P1-B2-4C LEVEL3/LEVEL4 独立恢复与结构验证（仅用本人仓库数据）

用法:
  python3 sync/restore_verify.py sample <asset_name>   # LEVEL3 抽样恢复（单分片）
  python3 sync/restore_verify.py structure <asset>     # LEVEL4 流式结构统计（单分片）

约束：
  * 只访问 DST_REPO 的 release 资产，禁止访问上游 Renhuai123
  * 流式读取 zstd，不落地解压整片
  * 只报告真实统计，不把抽样说成全量
"""
import json, os, sys, hashlib, io

import requests

TOKEN = os.environ.get('TOKEN') or os.environ.get('GH_TOKEN')
DST_REPO = os.environ.get('DST_REPO', 'zengxinyu2413-creator/ziwei-dataset')
DST_TAG = os.environ.get('DST_TAG', 'final-edition-original')
API = 'https://api.github.com'
HDR = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
       'X-GitHub-Api-Version': '2022-11-28'}


def dst_release():
    r = requests.get(f'{API}/repos/{DST_REPO}/releases?per_page=100', headers=HDR, timeout=60)
    r.raise_for_status()
    for x in r.json():
        if x['tag_name'] == DST_TAG:
            return x
    raise SystemExit('target release not found')


def dst_assets(rel_id):
    out, page = [], 1
    while True:
        r = requests.get(f'{API}/repos/{DST_REPO}/releases/{rel_id}/assets?per_page=100&page={page}',
                         headers=HDR, timeout=60)
        c = r.json()
        if not c:
            break
        out += c
        if len(c) < 100:
            break
        page += 1
    return out


def fetch_bytes(asset, limit=None):
    h = dict(HDR); h['Accept'] = 'application/octet-stream'
    r = requests.get(asset['url'], headers=h, timeout=300, stream=True)
    r.raise_for_status()
    buf = bytearray()
    for chunk in r.iter_content(1 << 20):
        if chunk:
            buf += chunk
            if limit and len(buf) >= limit:
                break
    return bytes(buf)


def stream_lines(asset):
    """流式解压 zstd 并逐行产出（不落地整片）"""
    import zstandard as zstd
    h = dict(HDR); h['Accept'] = 'application/octet-stream'
    r = requests.get(asset['url'], headers=h, timeout=600, stream=True)
    r.raise_for_status()
    dctx = zstd.ZstdDecompressor()
    total_in = 0
    buf = b''
    with dctx.stream_reader(r.raw, read_across_frames=True) as reader:
        while True:
            chunk = reader.read(1 << 20)
            if not chunk:
                break
            buf += chunk
            while b'\n' in buf:
                line, buf = buf.split(b'\n', 1)
                if line.strip():
                    yield line
    if buf.strip():
        yield buf


def main():
    if len(sys.argv) < 3:
        print('usage: restore_verify.py sample|structure <asset_name>'); sys.exit(2)
    mode, name = sys.argv[1], sys.argv[2]
    rel = dst_release()
    assets = dst_assets(rel['id'])
    idx = {a['name']: a for a in assets}
    if name not in idx:
        print(f'[MISSING] {name} not in {DST_REPO} release'); sys.exit(2)
    a = idx[name]

    if mode == 'sample':
        # LEVEL3: 读 MANIFEST / SHA256SUMS / 分片首条记录
        info = {'asset': name, 'size': a['size'], 'sha256': (a.get('digest') or '').split(':')[-1],
                'release': DST_TAG}
        if name.endswith('.zst'):
            first = None
            n = 0
            for line in stream_lines(a):
                n += 1
                if first is None:
                    first = line[:400]
                if n >= 1:
                    break
            info['first_record_bytes'] = len(first or b'')
            try:
                info['first_record_keys'] = sorted(json.loads(first).keys())[:14]
            except Exception as e:
                info['parse_error'] = str(e)[:120]
            info['stream_ok'] = n >= 1
        print(json.dumps(info, ensure_ascii=False, indent=1))
        sys.exit(0 if info.get('stream_ok', True) else 1)

    if mode == 'structure':
        # LEVEL4: 全片流式统计
        n_charts = 0
        keys = set()
        missing = 0
        field_stats = {}
        for line in stream_lines(a):
            try:
                rec = json.loads(line)
            except Exception:
                missing += 1
                continue
            n_charts += 1
            k = rec.get('chartKey') or rec.get('chart_key') or rec.get('id')
            if k is not None:
                keys.add(k)
            for f in ('natal', 'daxian', 'liunian'):
                if f not in rec:
                    field_stats[f] = field_stats.get(f, 0) + 1
        out = {'asset': name, 'records': n_charts, 'unique_keys': len(keys),
               'parse_fail': missing, 'missing_field_counts': field_stats}
        print(json.dumps(out, ensure_ascii=False))
        sys.exit(0)


if __name__ == '__main__':
    main()
