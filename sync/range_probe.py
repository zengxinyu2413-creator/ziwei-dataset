#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""range_probe.py — 实测 GitHub Release 资产是否支持 HTTP Range（必须为 206）。

4E.1 修复：
  - 支持 --release-id：按 ID 读取草稿 Release + asset（草稿不能用 /tags/{tag}）。
  - 复用 Stage 2 已通过的受信下载方法（asset API URL + Accept: octet-stream）。
  - 跨主机重定向时剥离 Authorization，保留 Range。
  - 拒绝 200 回退：只读 nbytes，绝不整包下载。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from github_request import github_request


API_HOST = 'api.github.com'


class _StripAuthOnCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """跨主机跳转时删除 Authorization，保留 Range。用 host 比对，不用 URL 子串。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        old = urllib.parse.urlsplit(req.full_url)
        newu = urllib.parse.urlsplit(newurl)
        # host 含端口一起比：同 hostname 不同端口也视为跨源，必须去令牌
        if (newu.hostname, newu.port) != (old.hostname, old.port) and newu.hostname != API_HOST:
            new.remove_header('Authorization')
        new.add_header('Range', req.get_header('Range') or '')
        return new


def _gh_headers():
    h = {'Accept': 'application/vnd.github+json',
         'X-GitHub-Api-Version': '2022-11-28',
         'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    return h


def _release(repo, tag, release_id=None):
    """按 ID 直取草稿；否则 tags 接口；再退化到列表扫描。"""
    if release_id:
        api = f'https://api.github.com/repos/{repo}/releases/{release_id}'
        return json.load(urllib.request.urlopen(
            github_request(api, headers=_gh_headers()), timeout=60))
    try:
        api = f'https://api.github.com/repos/{repo}/releases/tags/{tag}'
        return json.load(urllib.request.urlopen(
            github_request(api, headers=_gh_headers()), timeout=60))
    except Exception:
        pass
    for rel in json.load(urllib.request.urlopen(github_request(
            f'https://api.github.com/repos/{repo}/releases?per_page=100',
            headers=_gh_headers()), timeout=60)) or []:
        if rel.get('tag_name') == tag:
            return rel
    return None


def _asset_meta(repo, tag, asset, release_id=None):
    """按 ID/标签取 asset 元数据：(asset_api_url, asset_id, size, is_draft)。"""
    rel = _release(repo, tag, release_id)
    if not rel:
        raise SystemExit(f'release not found: tag={tag} id={release_id}')
    for a in rel.get('assets', []) or []:
        if a.get('name') == asset:
            return a.get('url'), a.get('id'), a.get('size'), bool(rel.get('draft'))
    raise SystemExit(f'asset not found: {asset}')


def _asset_url(repo, tag, asset, release_id=None):
    """公开 tag 资产可用 browser_download_url；草稿必须用 asset API URL。"""
    rel = _release(repo, tag, release_id)
    if not rel:
        raise SystemExit(f'release not found: tag={tag} id={release_id}')
    for a in rel.get('assets', []) or []:
        if a.get('name') == asset:
            # 草稿：browser_download_url 不可用（未发布），必须走 asset API
            if rel.get('draft'):
                return a['url']
            return a.get('browser_download_url') or a['url']
    raise SystemExit(f'asset not found: {asset}')


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--asset', required=True)
    ap.add_argument('--release-id', type=int, default=None)
    ap.add_argument('--nbytes', type=int, default=1024)
    ap.add_argument('--out', default='')
    args = ap.parse_args(argv)

    url = _asset_url(args.repo, args.tag, args.asset, release_id=args.release_id)
    asset_api = url
    hdrs_req = {'Range': f'bytes=0-{args.nbytes - 1}',
                'User-Agent': 'ziwei-query-pilot/1.0'}
    # asset API 需要 Authorization + Accept: octet-stream；公开 URL 无需令牌
    if urllib.parse.urlsplit(url)[:2] == ('https', 'api.github.com'):
        hdrs_req.update(_gh_headers())
        hdrs_req['Accept'] = 'application/octet-stream'
        hdrs_req.pop('X-GitHub-Api-Version', None)

    opener = urllib.request.build_opener(_StripAuthOnCrossHostRedirect())
    t0 = time.time()
    try:
        resp = opener.open(github_request(url, headers=hdrs_req), timeout=120)
    except urllib.error.HTTPError as e:
        resp = e
    status = resp.status
    hdrs = {k.lower(): v for k, v in resp.headers.items()}
    body = b''
    if status == 206:
        body = resp.read(args.nbytes)   # 只读 nbytes，即便 200 也只读这么点
    try:
        resp.close()
    except Exception:
        pass
    elapsed = time.time() - t0

    out = {
        'asset': args.asset,
        'asset_id': None,
        'status': status,
        'content_range': hdrs.get('content-range'),
        'content_length': hdrs.get('content-length'),
        'accept_ranges': hdrs.get('accept-ranges'),
        'range_supported': status == 206,
        'bytes_read': len(body),
        'elapsed_sec': round(elapsed, 3),
        # 不打印 url / final_url（含签名），只给主机名
        'final_host': urllib.parse.urlsplit(getattr(resp, 'geturl', lambda: url)()).hostname,
        'asset_api_host': urllib.parse.urlsplit(asset_api).hostname,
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
