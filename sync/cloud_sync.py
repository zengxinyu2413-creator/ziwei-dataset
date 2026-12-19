#!/usr/bin/env python3
"""
cloud_sync.py — 在 GitHub Actions runner（免费标准公开仓库 runner）内执行的附件迁移器。

硬约束：
  * 每次只处理 1 个附件；下载到 RUNNER_TEMP 后立即 os.remove
  * 只用官方 asset.digest(sha256) 做校验基线；无 digest 则 BLOCKED
  * 幂等：目标已有同名同 sha 资产 → 跳过（不重复上传）
  * 无删除路径（不删目标资产）；源端删除不影响目标端
  * token 只从环境变量读，绝不打印
  * checkpoint 原子写（.tmp → os.replace）
  * 状态：PENDING / TRANSFERRING / TRANSFERRED / HASH_VERIFIED / RESTORE_VERIFIED / BLOCKED
"""
import hashlib
import json
import os
import sys
import time
import urllib.parse

import requests

TOKEN = os.environ.get('TOKEN') or os.environ.get('GH_TOKEN') or ''
SRC_REPO = os.environ.get('SRC_REPO', 'Renhuai123/ziwei-doushu')
SRC_TAG = os.environ.get('SRC_TAG', 'final-edition')
DST_REPO = os.environ.get('DST_REPO', 'zengxinyu2413-creator/ziwei-dataset')
DST_TAG = os.environ.get('DST_TAG', 'final-edition-original')
STATE_DIR = os.path.join(os.environ.get('SYNC_ROOT', '.'), 'state')
STATE_FILE = os.path.join(STATE_DIR, 'final-edition.json')
TMP_DIR = os.environ.get('RUNNER_TEMP', '/tmp')
BATCH_ASSET = (os.environ.get('BATCH_ASSET') or '').strip()
COUNT = int(os.environ.get('COUNT') or '1')
DRY_RUN = (os.environ.get('DRY_RUN') or 'false').lower() == 'true'
API = 'https://api.github.com'
HDR = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
       'X-GitHub-Api-Version': '2022-11-28'}


def die(msg):
    print(f'[FATAL] {msg}')
    sys.exit(1)


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding='utf-8') as f:
            return json.load(f)
    return {'source_repo': SRC_REPO, 'source_release': SRC_TAG,
            'target_repo': DST_REPO, 'target_release': DST_TAG, 'assets': {}}


def save_state(st):
    os.makedirs(STATE_DIR, exist_ok=True)
    st['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    tmp = STATE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def gh_get(path, params=None):
    r = requests.get(API + path, headers=HDR, params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def src_release():
    rels = gh_get(f'/repos/{SRC_REPO}/releases', {'per_page': 100})
    for r in rels:
        if r['tag_name'] == SRC_TAG:
            return r
    die(f'source release {SRC_TAG} not found')


def dst_release_create_or_get():
    rels = gh_get(f'/repos/{DST_REPO}/releases', {'per_page': 100})
    for r in rels:
        if r['tag_name'] == DST_TAG:
            return r
    payload = {
        'tag_name': DST_TAG,
        'name': 'Final Edition (original archive)',
        'body': ('Independent public mirror of Renhuai123/ziwei-doushu tag final-edition.\n'
                 'Original author: Renhuai123. Dataset license: CC BY 4.0. Code license: MIT.\n'
                 'This repository is NOT the official project.'),
        'draft': True, 'prerelease': True,
    }
    r = requests.post(API + f'/repos/{DST_REPO}/releases', headers=HDR, json=payload, timeout=60)
    r.raise_for_status()
    return r.json()


def dst_assets_index(rel):
    return {a['name']: a for a in rel.get('assets', [])}


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def download_asset(asset, dest):
    url = asset['url']
    h = dict(HDR)
    h['Accept'] = 'application/octet-stream'
    with requests.get(url, headers=h, stream=True, timeout=300, allow_redirects=True) as r:
        r.raise_for_status()
        n = 0
        with open(dest, 'wb') as f:
            for chunk in r.iter_content(1 << 20):
                if chunk:
                    f.write(chunk)
                    n += len(chunk)
    return n


def upload_asset(rel, path, name):
    url = rel['upload_url'].split('{')[0] + '?name=' + urllib.parse.quote(name)
    h = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
         'Content-Type': 'application/octet-stream'}
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        r = requests.post(url, headers=h, data=f, timeout=3600)
    if r.status_code not in (200, 201):
        die(f'upload failed {r.status_code}: {r.text[:300]}')
    return r.json()


def main():
    if not TOKEN:
        die('no token')
    st = load_state()
    src = src_release()
    dst = dst_release_create_or_get()
    dst_idx = dst_assets_index(dst)

    assets = src['assets']
    if BATCH_ASSET:
        assets = [a for a in assets if a['name'] == BATCH_ASSET]
        if not assets:
            die(f'asset {BATCH_ASSET} not in source release')

    processed = 0
    for a in sorted(assets, key=lambda x: x['size']):
        name = a['name']
        rec = st['assets'].get(name, {})
        if rec.get('verification_status') in ('HASH_VERIFIED', 'RESTORE_VERIFIED'):
            continue
        if name in dst_idx:
            # 目标已有 → 只做比对
            d = dst_idx[name]
            if d.get('digest') and a.get('digest') and d['digest'] == a['digest']:
                rec.update({'transfer_status': 'TRANSFERRED', 'verification_status': 'HASH_VERIFIED',
                            'target_asset_id': d['id'], 'target_sha256': d['digest'].split(':')[-1],
                            'target_size': d['size']})
                st['assets'][name] = rec
                save_state(st)
                print(f'[SKIP-VERIFIED] {name}')
                continue

        dg = a.get('digest')
        if not dg or not dg.startswith('sha256:'):
            rec.update({'transfer_status': 'BLOCKED', 'verification_status': 'BLOCKED',
                        'error_reason': 'no official sha256 digest'})
            st['assets'][name] = rec
            save_state(st)
            print(f'[BLOCKED] {name}: no digest')
            continue

        want = dg.split(':')[1]
        rec.update({
            'source_repo': SRC_REPO, 'source_release': SRC_TAG,
            'source_asset_id': a['id'], 'filename': name, 'size_bytes': a['size'],
            'source_sha256': want, 'target_release': DST_TAG,
            'transfer_status': 'TRANSFERRING',
            'last_attempt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        })
        st['assets'][name] = rec
        save_state(st)

        if DRY_RUN:
            print(f'[DRY] would copy {name} ({a["size"]} bytes)')
            processed += 1
            if processed >= COUNT:
                break
            continue

        dest = os.path.join(TMP_DIR, name.replace('/', '_'))
        try:
            n = download_asset(a, dest)
            got = sha256_file(dest)
            if n != a['size'] or got != want:
                rec.update({'transfer_status': 'BLOCKED', 'verification_status': 'BLOCKED',
                            'error_reason': f'source mismatch size={n}/{a["size"]} sha={got}'})
                st['assets'][name] = rec
                save_state(st)
                print(f'[BLOCKED] {name}: source mismatch')
                continue
            rec['transfer_status'] = 'TRANSFERRED'
            st['assets'][name] = rec
            save_state(st)

            up = upload_asset(dst, dest, name)
            tgt_digest = (up.get('digest') or '')
            if tgt_digest.startswith('sha256:'):
                tgt = tgt_digest.split(':')[1]
            else:
                tgt = ''
            ok = (tgt == want) and (up.get('size') == a['size'])
            rec.update({
                'target_asset_id': up.get('id'), 'target_sha256': tgt,
                'target_size': up.get('size'),
                'verification_status': 'HASH_VERIFIED' if ok else 'BLOCKED',
                'error_reason': '' if ok else f'target verify fail sha={tgt} size={up.get("size")}',
            })
            st['assets'][name] = rec
            save_state(st)
            dst_idx[name] = up
            print(f'[{"OK" if ok else "FAIL"}] {name} {a["size"]} bytes')
        finally:
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
        processed += 1
        if processed >= COUNT:
            break

    done = sum(1 for v in st['assets'].values()
               if v.get('verification_status') in ('HASH_VERIFIED', 'RESTORE_VERIFIED'))
    print(f'[SUMMARY] verified={done} total_assets={len(src["assets"])}')


if __name__ == '__main__':
    main()
