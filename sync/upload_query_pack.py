#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""upload_query_pack.py — 把 pilot pack + 索引上传为**独立的派生查询草稿**。

硬约束（本轮 4E.1 收敛后）：
  - 只允许草稿：draft=true。永久禁止转正、禁止 --publish、禁止 --clobber。
  - 目标 tag 必须是独立的查询草稿名（query-pilot-*），且不得等于原始层标签。
  - 禁止操作原始草稿 Release（488800568 / final-edition-original）。
  - 上传前逐文件核对白名单、本地大小与 sha256；上传后按 asset id 回读
    名称/大小/digest 校验。
  - 同级同名资产：状态、大小、SHA-256 全同才复用；任一不同则保留双方并
    停下报告（不覆盖、不删旧）。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from github_request import github_request

ORIGINAL_TAGS = {'final-edition-original'}
ORIGINAL_RELEASE_IDS = {488800568}
ALLOWED_SUFFIX = ('.pack', '.pack.idx')
ALLOWED_PREFIX = ('query_index_', 'summary_')
TAG_RE = re.compile(r'^query-pilot-[0-9a-z.\-]+$')
# 全量派生草稿标签：query-full-<两位分片号>-<构建 SHA 前 12 位>
# 精确匹配，且分片号必须与本次真实输入绑定的 --shard 一致（禁止泛化成任意 query-full-*）。
FULL_TAG_RE = re.compile(r'^query-full-(\d{2})-([0-9a-f]{12})$')
ALLOWED_JSON_KEYS = None  # placeholder to keep module-level constants together


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def _whitelisted(name):
    return name.endswith(ALLOWED_SUFFIX) or name.startswith(ALLOWED_PREFIX)


def _gh(*args, **kw):
    r = subprocess.run(list(args), capture_output=True, text=True, **kw)
    return r


def _api_get_json(repo, path):
    r = _gh('gh', 'api', f'repos/{repo}/{path}',
            '-H', 'Accept: application/vnd.github+json')
    if r.returncode != 0:
        raise SystemExit(f'API_FAIL {path}: {r.stderr.strip()[:200]}')
    return json.loads(r.stdout)


def _find_release(repo, tag, release_id=None):
    """草稿 Release 可能不在 /releases 列表里 → 优先按 id 直取。"""
    if release_id:
        return _api_get_json(repo, f'releases/{release_id}')
    r = _gh('gh', 'api', f'repos/{repo}/releases/tags/{tag}')
    if r.returncode == 0:
        return json.loads(r.stdout)
    rels = _api_get_json(repo, 'releases?per_page=100')
    for x in rels:
        if x.get('tag_name') == tag:
            return x
    return None


def _ensure_draft(repo, tag, title):
    """只创建/复用一个 draft Release；已存在则必须是 draft 且是独立查询标签。"""
    rel = _find_release(repo, tag)
    if rel is not None:
        if not rel.get('draft'):
            raise SystemExit('REFUSE: target release is published (not draft); '
                             'refusing to touch a non-draft release')
        return rel
    body = json.dumps({
        'tag_name': tag,
        'name': title or ('query pilot ' + tag),
        'body': 'Derived query pack (independent zstd frames). Pilot only, draft. '
                'Not the original data layer.',
        'draft': True,
        'prerelease': True,
    })
    import tempfile
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False,
                                     encoding='utf-8') as tf:
        tf.write(body)
        tpath = tf.name
    try:
        r = _gh('gh', 'api', '--method', 'POST', f'repos/{repo}/releases',
                '-H', 'Accept: application/vnd.github+json', '--input', tpath)
    finally:
        os.unlink(tpath)
    if r.returncode != 0:
        raise SystemExit(f'CREATE_FAIL: {r.stderr.strip()[:300]}')
    return json.loads(r.stdout)


def _upload_one(repo, rel_id, path, upload_url=None):
    """用 GitHub 返回的 upload_url 提交二进制。

    upload_url 形如 https://uploads.github.com/repos/OWNER/REPO/releases/ID/assets{?name,label}
    —— 必须去掉 {?name,label} 模板后缀，并在受信任的 HTTPS 上传域名上提交。
    不拼接相对 REST 路径（旧实现 repos/... 走错域，草稿上传会失败）。
    """
    name = os.path.basename(path)
    size = os.path.getsize(path)

    if upload_url:
        url = upload_url.split('{', 1)[0]
    else:
        url = f'https://uploads.github.com/repos/{repo}/releases/{rel_id}/assets'
    sp = urllib.parse.urlsplit(url)
    if sp.scheme != 'https':
        raise SystemExit(f'REFUSE: upload url must be https, got {sp.scheme!r}')
    if sp.hostname != 'uploads.github.com':
        raise SystemExit(f'REFUSE: untrusted upload host {sp.hostname!r}')
    if url != f'https://uploads.github.com/repos/{repo}/releases/{rel_id}/assets':
        raise SystemExit('REFUSE: unexpected upload target')
    url = url + '?name=' + urllib.parse.quote(name, safe='')
    hdr = {'Content-Type': 'application/octet-stream',
           'Content-Length': str(size),
           'Accept': 'application/vnd.github+json',
           'X-GitHub-Api-Version': '2022-11-28',
           'User-Agent': 'ziwei-query-pilot/1.0'}
    tok = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if not tok:
        raise SystemExit('UPLOAD_FAIL: no GitHub token in env')
    hdr['Authorization'] = 'Bearer ' + tok
    try:
        with open(path, 'rb') as stream:
            req = github_request(url, data=stream, headers=hdr, method='POST')
            with urllib.request.urlopen(req, timeout=1800) as resp:
                body = resp.read().decode('utf-8')
    except Exception as e:
        raise SystemExit(f'UPLOAD_FAIL {name}: {type(e).__name__}')
    try:
        return json.loads(body)
    except Exception:
        raise SystemExit(f'UPLOAD_FAIL {name}: non-JSON response')


def _assets_of(repo, rel_id):
    out = {}
    page = 1
    while True:
        assets = _api_get_json(repo, f'releases/{rel_id}/assets?per_page=100&page={page}')
        for a in assets:
            if a['name'] in out:
                raise SystemExit('REFUSE: duplicate asset')
            out[a['name']] = a
        if len(assets) < 100:
            return out
        page += 1


def _verify_draft_identity(repo, rel_id, tag):
    """按 ID 核实 owner/repo/tag/draft/非原始 ID —— 禁止先创建再校验。"""
    rel = _api_get_json(repo, f'releases/{rel_id}')
    if int(rel.get('id', -1)) != int(rel_id):
        raise SystemExit(f'REFUSE: release id mismatch {rel.get("id")} != {rel_id}')
    if int(rel_id) in ORIGINAL_RELEASE_IDS:
        raise SystemExit(f'REFUSE: original draft release {rel_id}')
    if rel.get('tag_name') != tag:
        raise SystemExit(f'REFUSE: release tag mismatch {rel.get("tag_name")!r} != {tag!r}')
    if not rel.get('draft'):
        raise SystemExit('REFUSE: target release is not draft')
    if rel.get('tag_name') in ORIGINAL_TAGS:
        raise SystemExit(f'REFUSE: original tag {rel.get("tag_name")!r}')
    # owner/repo 必须与 --repo 一致

    if rel.get('url') != f'https://api.github.com/repos/{repo}/releases/{rel_id}':
        raise SystemExit('REFUSE: unexpected release API host')
    return rel


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--pack-dir', required=True)
    ap.add_argument('--title', default='')
    ap.add_argument('--release-id', type=int, default=None,
                    help='复用已存在的查询草稿 release id（可选）')
    ap.add_argument('--shard', default=None,
                    help='两位分片号；全量标签必须与此绑定（试点可不传）')
    args = ap.parse_args(argv)

    if args.tag in ORIGINAL_TAGS:
        raise SystemExit(f'REFUSE: derived pack cannot target original tag: {args.tag}')
    if args.release_id in ORIGINAL_RELEASE_IDS:
        raise SystemExit(f'REFUSE: cannot upload into original draft release {args.release_id}')
    if TAG_RE.match(args.tag):
        pass  # 试点标签：保持原有 query-pilot-* 语义不变
    else:
        m = FULL_TAG_RE.fullmatch(args.tag)
        if not m:
            raise SystemExit('REFUSE: tag must be an independent query draft name '
                             '(query-pilot-*) or a bound full tag '
                             '(query-full-<2位分片号>-<构建SHA前12位>), '
                             f'got {args.tag!r}')
        # 全量标签必须与真实输入绑定：分片号一致，且构建 SHA 与本次 checkouts 一致
        tag_shard = m.group(1)
        if args.shard != tag_shard or not re.fullmatch(r"[0-5][0-9]", tag_shard):
            raise SystemExit('REFUSE: full tag shard mismatch: tag says '
                             f'{tag_shard}, --shard says {args.shard!r}')
        import subprocess as _sp
        try:
            head = _sp.check_output(['git', 'rev-parse', 'HEAD'],
                                    text=True).strip()
        except Exception as e:
            raise SystemExit(f'REFUSE: cannot resolve HEAD for full-tag binding: {e}')
        if head[:12] != m.group(2):
            raise SystemExit('REFUSE: full tag build SHA mismatch: tag says '
                             f'{m.group(2)}, HEAD says {head[:12]}')

    files = []
    for name in sorted(os.listdir(args.pack_dir)):
        p = os.path.join(args.pack_dir, name)
        if os.path.isfile(p) and _whitelisted(name):
            files.append(p)
    if not files:
        raise SystemExit(f'no whitelisted pack/index files in {args.pack_dir}')

    local = {os.path.basename(p): {'size': os.path.getsize(p), 'sha256': _sha256(p)}
             for p in files}

    rel = (_verify_draft_identity(args.repo, args.release_id, args.tag) if args.release_id
           else _ensure_draft(args.repo, args.tag, args.title))
    rel_id = rel.get('id')
    if not isinstance(rel_id, int) or rel_id <= 0:
        raise SystemExit(f'REFUSE: release_id must be positive int, got {rel_id!r}')
    if args.release_id and int(args.release_id) != int(rel_id):
        raise SystemExit(f'REFUSE: release_id mismatch ({args.release_id} != {rel_id})')
    rel = _verify_draft_identity(args.repo, rel_id, args.tag)
    upload_url = rel.get('upload_url') or ''

    existing = _assets_of(args.repo, rel_id)
    ids = {}
    if existing and set(existing) != set(local):
        raise SystemExit('REFUSE: existing draft inventory differs')
    uploaded, reused, conflicts = [], [], []
    for name, meta in local.items():
        cur = existing.get(name)
        if cur is not None:
            cur_size = cur.get('size')
            cur_digest = (cur.get('digest') or '').replace('sha256:', '')
            same = (cur_size == meta['size']
                    and (cur_digest == meta['sha256'] if cur_digest else False))
            if same:
                ids[name] = cur.get('id')
                reused.append(name)
                continue
            conflicts.append({'name': name, 'existing_size': cur_size,
                              'existing_digest': cur_digest,
                              'local_size': meta['size'], 'local_sha256': meta['sha256']})
            continue
        res = _upload_one(args.repo, rel_id, os.path.join(args.pack_dir, name),
                          upload_url=upload_url)
        uploaded.append(name)
        ids[name] = res.get('id')
        if res.get('name') != name or res.get('digest') != 'sha256:' + meta['sha256']:
            raise SystemExit('VERIFY_FAIL upload receipt')
        if (res.get('size') != meta['size']):
            raise SystemExit(f'VERIFY_FAIL size mismatch for {name}: '
                             f'{res.get("size")} != {meta["size"]}')

    if conflicts:
        print(json.dumps({'status': 'CONFLICT_STOP', 'tag': args.tag,
                          'release_id': rel_id, 'conflicts': conflicts},
                         ensure_ascii=False))
        return 2

    # 按 id 回读最终结果
    final = _assets_of(args.repo, rel_id)
    _verify_draft_identity(args.repo, rel_id, args.tag)
    if set(final) != set(local) or len(set(ids.values())) != len(local):
        raise SystemExit('VERIFY_FAIL inventory mismatch')
    back = {}
    for name in local:
        a = final.get(name)
        if a is None:
            raise SystemExit(f'VERIFY_FAIL missing after upload: {name}')
        if (type(ids[name]) is not int or ids[name] <= 0 or a.get('id') != ids[name]
                or a.get('state') != 'uploaded' or a.get('size') != local[name]['size']
                or a.get('digest') != 'sha256:' + local[name]['sha256']):
            raise SystemExit(f'VERIFY_FAIL remote metadata mismatch: {name}')
        back[name] = {'id': a.get('id'), 'size': a.get('size'),
                      'state': a.get('state'), 'digest': a.get('digest')}

    print(json.dumps({'status': 'DRAFT_OK', 'tag': args.tag, 'release_id': rel_id,
                      'draft': True, 'uploaded': uploaded, 'reused': reused,
                      'assets': back}, ensure_ascii=False))
    gho = os.environ.get('GITHUB_OUTPUT')
    if gho:
        try:
            with open(gho, 'a', encoding='utf-8') as f:
                f.write(f'release_id={rel_id}\n')
                f.write(f'draft_status=DRAFT_OK\n')
        except OSError:
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
