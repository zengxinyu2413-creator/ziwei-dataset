#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_release_asset.py — 把 Release 资产下载到 runner 临时目录（仅云端）。

只用于 runner（Cloud）。绝不把 640MB 分片拉回个人电脑。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from github_request import github_request


class _NoAuthCrossHost(urllib.request.HTTPRedirectHandler):
    """跨主机重定向时剥掉 Authorization，避免令牌泄露给 CDN。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        if urllib.parse.urlparse(req.full_url).netloc != urllib.parse.urlparse(newurl).netloc:
            for k in list(new.headers):
                if k.lower() == 'authorization':
                    del new.headers[k]
            new.unredirected_hdrs.pop('Authorization', None)
        return new


_OPENER = urllib.request.build_opener(_NoAuthCrossHost())


def _tok():
    return os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or ''


def _api_get(url, accept='application/vnd.github+json'):
    h = {'Accept': accept,
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    t = _tok()
    if t:
        h['Authorization'] = 'Bearer ' + t
    return json.load(_OPENER.open(github_request(url, headers=h), timeout=60))


def _find_release(repo, tag, release_id=None):
    """草稿 Release 对 /releases/tags 与列表可能不可见 → 优先按 release_id 直取。"""
    if release_id:
        return _api_get(f'https://api.github.com/repos/{repo}/releases/{release_id}')
    try:
        return _api_get(f'https://api.github.com/repos/{repo}/releases/tags/{tag}')
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    page = 1
    while page <= 10:
        batch = _api_get(f'https://api.github.com/repos/{repo}/releases?per_page=100&page={page}')
        for x in batch:
            if x.get('tag_name') == tag:
                return x
        if len(batch) < 100:
            break
        page += 1
    raise SystemExit(f'release not found: tag={tag!r} release_id={release_id}')


def resolve_asset_url(repo, tag, asset_name, release_id=None):
    """返回 (api_asset_url, size, asset_id)。草稿资产必须带
    Accept: application/octet-stream 且带 Authorization 访问 asset API URL。"""
    rel = _find_release(repo, tag, release_id=release_id)
    rid = rel['id']
    if rel['tag_name'] != tag or release_id and rid != release_id:
        raise ValueError('source release mismatch')
    page = 1
    while True:
        assets = _api_get(f'https://api.github.com/repos/{repo}/releases/{rid}/assets?per_page=100&page={page}')
        for a in assets:
            if a.get('name') == asset_name:
                if a['url'] != f"https://api.github.com/repos/{repo}/releases/assets/{a['id']}":
                    raise ValueError('source asset URL mismatch')
                return a['url'], a['size'], a['id']
        if len(assets) < 100: break
        page += 1
    raise SystemExit(f'asset not found: {asset_name}')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--release-id', type=int, default=None)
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
    url, size, aid = resolve_asset_url(args.repo, args.tag, args.asset,
                                      release_id=args.release_id)
    print('download asset_id=%s size=%s -> %s' % (aid, size, out), flush=True)
    h = {'Accept': 'application/octet-stream',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    t = _tok()
    if t:
        h['Authorization'] = 'Bearer ' + t
    req = github_request(url, headers=h)
    with _OPENER.open(req, timeout=3600) as r, open(out + '.part', 'wb') as f:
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
