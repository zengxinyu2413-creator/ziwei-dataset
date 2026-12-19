#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_release_asset.py — 把 Release 资产下载到 runner 临时目录（仅云端）。

只用于 runner（Cloud）。绝不把 640MB 分片拉回个人电脑。
"""
import argparse
import json
import os
import sys
import urllib.request


def resolve_asset_url(repo, tag, asset_name):
    api = f'https://api.github.com/repos/{repo}/releases/tags/{tag}'
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    rel = json.load(urllib.request.urlopen(urllib.request.Request(api, headers=h), timeout=60))
    for a in rel.get('assets', []):
        if a['name'] == asset_name:
            return a['browser_download_url'], a.get('size')
    raise SystemExit(f'asset not found: {asset_name}')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--force', action='store_true')
    args = ap.parse_args(argv)

    if os.environ.get('GITHUB_ACTIONS') != 'true' and os.environ.get('ZIWEI_ALLOW_LOCAL_DOWNLOAD') != '1':
        raise SystemExit('refusing to download 600MB+ shard outside a CI runner '
                         '(set ZIWEI_ALLOW_LOCAL_DOWNLOAD=1 only if you really mean it)')

    os.makedirs(args.out_dir, exist_ok=True)
    out = os.path.join(args.out_dir, args.asset)
    if os.path.exists(out) and not args.force:
        print('already exists:', out)
        return 0
    url, size = resolve_asset_url(args.repo, args.tag, args.asset)
    print('downloading', url, '->', out, 'size', size, flush=True)
    tok = os.environ.get('GH_TOKEN') or ''
    req = urllib.request.Request(url, headers={'User-Agent': 'ziwei-query-pilot/1.0'})
    # 关键：不把 Authorization 传给 CDN 下载域名（browser_download_url 会 302）
    with urllib.request.urlopen(req, timeout=3600) as r, open(out + '.part', 'wb') as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    os.replace(out + '.part', out)
    print('done', os.path.getsize(out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
