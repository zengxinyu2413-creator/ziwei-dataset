#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""range_probe.py — 实测 GitHub Release 资产是否支持 HTTP Range（必须为 206）。

  - 发 `Range: bytes=0-1023`，打印 status / Content-Range / Content-Length / 实际字节数。
  - 若返回 200（忽略 Range）→ 立刻停止，退出码 13，绝不读整个文件。
  - 输出 JSON 便于写 benchmark。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def _asset_url(repo, tag, asset):
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    api = f'https://api.github.com/repos/{repo}/releases/tags/{tag}'
    rel = json.load(urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=60))
    for a in rel.get('assets', []):
        if a['name'] == asset:
            return a['browser_download_url']
    raise SystemExit(f'asset not found: {asset}')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--nbytes', type=int, default=1024)
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)

    url = _asset_url(args.repo, args.tag, args.asset)
    req = urllib.request.Request(
        url, headers={'Range': f'bytes=0-{args.nbytes - 1}',
                      'User-Agent': 'ziwei-query-pilot/1.0'})
    t0 = time.time()
    try:
        resp = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        resp = e
    status = resp.status
    hdrs = {k.lower(): v for k, v in resp.headers.items()}
    body = b''
    if status in (200, 206):
        body = resp.read(args.nbytes)   # 只读 nbytes，即便 200 也只读这么点
    try:
        resp.close()
    except Exception:
        pass
    elapsed = time.time() - t0

    out = {
        'asset': args.asset, 'url': url, 'status': status,
        'content_range': hdrs.get('content-range'),
        'content_length': hdrs.get('content-length'),
        'accept_ranges': hdrs.get('accept-ranges'),
        'range_supported': status == 206,
        'bytes_read': len(body),
        'elapsed_sec': round(elapsed, 3),
        'final_url': getattr(resp, 'geturl', lambda: url)(),
    }
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    print(text)
    if status != 206:
        print(f'RANGE_NOT_SUPPORTED (status={status})', file=sys.stderr)
        return 13
    return 0


if __name__ == '__main__':
    sys.exit(main())
