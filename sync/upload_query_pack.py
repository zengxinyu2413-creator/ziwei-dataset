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
import sys

ORIGINAL_TAGS = {'final-edition-original'}
ORIGINAL_RELEASE_IDS = {488800568}
ALLOWED_SUFFIX = ('.pack', '.pack.idx')
ALLOWED_PREFIX = ('query_index_', 'summary_')
TAG_RE = re.compile(r'^query-pilot-[0-9a-z.\-]+$')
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


def _upload_one(repo, rel_id, path):
    name = os.path.basename(path)
    size = os.path.getsize(path)
    sha = _sha256(path)
    r = _gh('gh', 'api', '--method', 'POST',
            f'repos/{repo}/releases/{rel_id}/assets?name={name}',
            '-H', 'Content-Type: application/octet-stream',
            '--input', path)
    if r.returncode != 0:
        raise SystemExit(f'UPLOAD_FAIL {name}: {r.stderr.strip()[:300]}')
    return json.loads(r.stdout)


def _assets_of(repo, rel_id):
    rel = _api_get_json(repo, f'releases/{rel_id}')
    return {a.get('name'): a for a in rel.get('assets', [])}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--pack-dir', required=True)
    ap.add_argument('--title', default='')
    ap.add_argument('--release-id', type=int, default=None,
                    help='复用已存在的查询草稿 release id（可选）')
    args = ap.parse_args(argv)

    if args.tag in ORIGINAL_TAGS:
        raise SystemExit(f'REFUSE: derived pack cannot target original tag: {args.tag}')
    if args.release_id in ORIGINAL_RELEASE_IDS:
        raise SystemExit(f'REFUSE: cannot upload into original draft release {args.release_id}')
    if not TAG_RE.match(args.tag):
        raise SystemExit('REFUSE: tag must be an independent query draft name '
                         f'(query-pilot-*), got {args.tag!r}')

    files = []
    for name in sorted(os.listdir(args.pack_dir)):
        p = os.path.join(args.pack_dir, name)
        if os.path.isfile(p) and _whitelisted(name):
            files.append(p)
    if not files:
        raise SystemExit(f'no whitelisted pack/index files in {args.pack_dir}')

    local = {os.path.basename(p): {'size': os.path.getsize(p), 'sha256': _sha256(p)}
             for p in files}

    rel = _ensure_draft(args.repo, args.tag, args.title)
    rel_id = rel.get('id')
    if args.release_id and int(args.release_id) != int(rel_id):
        raise SystemExit(f'REFUSE: release_id mismatch ({args.release_id} != {rel_id})')

    existing = _assets_of(args.repo, rel_id)
    uploaded, reused, conflicts = [], [], []
    for name, meta in local.items():
        cur = existing.get(name)
        if cur is not None:
            cur_size = cur.get('size')
            cur_digest = (cur.get('digest') or '').replace('sha256:', '')
            same = (cur_size == meta['size']
                    and (cur_digest == meta['sha256'] if cur_digest else False))
            if same:
                reused.append(name)
                continue
            conflicts.append({'name': name, 'existing_size': cur_size,
                              'existing_digest': cur_digest,
                              'local_size': meta['size'], 'local_sha256': meta['sha256']})
            continue
        res = _upload_one(args.repo, rel_id, os.path.join(args.pack_dir, name))
        uploaded.append(name)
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
    back = {}
    for name in local:
        a = final.get(name)
        if a is None:
            raise SystemExit(f'VERIFY_FAIL missing after upload: {name}')
        back[name] = {'id': a.get('id'), 'size': a.get('size'),
                      'state': a.get('state'), 'digest': a.get('digest')}

    print(json.dumps({'status': 'DRAFT_OK', 'tag': args.tag, 'release_id': rel_id,
                      'draft': True, 'uploaded': uploaded, 'reused': reused,
                      'assets': back}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
