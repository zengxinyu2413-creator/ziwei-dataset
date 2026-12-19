#!/usr/bin/env python3
"""
cloud_sync.py v2 — P1-B2-4C-GITHUB-PUBLIC

修复清单（对应 A1-A8）：
 A1 已验证记录不无条件 continue：每次恢复重新核对 9 项（src id/name/size/sha、
    dst id/name/size/sha/state）
 A2 同名不同摘要 → CONFLICT，不覆盖/不删除/不 --clobber
 A3 禁止 git push || true（由 workflow 侧保证，本脚本用非零退出）
 A4 BLOCKED/校验失败/上传失败 → sys.exit(2)，不用 0
 A5 DRY_RUN 不创建 release、不改 checkpoint、不上传、不改任何远端状态
 A6 冻结上游基线 source_release_id / source_tag / asset_id / filename / size / sha256；
    上游变化则隔离，不污染冻结版本
 A7 统一并发锁（GitHub Actions concurrency group 为准；脚本内再带文件锁）
 A8 自动恢复：有限次数指数退避；限流按 Retry-After/x-ratelimit-reset 等待；
    摘要不符不重试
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
BASELINE_FILE = os.path.join(STATE_DIR, 'baseline-final-edition.json')
TMP_DIR = os.environ.get('RUNNER_TEMP', '/tmp')
BATCH_ASSET = (os.environ.get('BATCH_ASSET') or '').strip()
COUNT = int(os.environ.get('COUNT') or '1')
# COUNT<=0 表示「本次跑完所有剩余」，数量由实时缺失清单决定，不写死
# DEADLINE_SEC: 在运行时限前安全退出（留出 commit 检查点的余量）
DEADLINE_SEC = int(os.environ.get('DEADLINE_SEC') or '0')
_T0 = __import__('time').time()
DRY_RUN = (os.environ.get('DRY_RUN') or 'false').lower() == 'true'
API = 'https://api.github.com'
HDR = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
       'X-GitHub-Api-Version': '2022-11-28'}
RC_CONFLICT = 3
RC_VERIFY_FAIL = 2

EXIT_OK = 0
EXIT_FAIL = 1


def log(*a):
    print(*a, flush=True)


# ---------- A8 重试策略 ----------
def gh_request(method, url, **kw):
    """统一请求入口：有限次指数退避 + 限流 Retry-After/reset。摘要不符不重试。"""
    backoff = [1, 2, 4]
    for attempt in range(len(backoff) + 1):
        try:
            r = requests.request(method, url, headers=HDR if 'headers' not in kw else kw.pop('headers'),
                                 timeout=kw.pop('timeout', 120), **kw)
        except requests.RequestException as e:
            if attempt >= len(backoff):
                raise
            log(f'[retry {attempt + 1}] {type(e).__name__}: {e}')
            time.sleep(backoff[attempt])
            continue
        if r.status_code in (403, 429):
            ra = r.headers.get('Retry-After')
            reset = r.headers.get('x-ratelimit-reset')
            wait = int(ra) if ra and ra.isdigit() else None
            if wait is None and reset and reset.isdigit():
                wait = max(1, int(reset) - int(time.time()))
            if wait is not None and wait < 1800:
                log(f'[rate-limit] sleep {wait}s')
                time.sleep(wait)
                if attempt < len(backoff):
                    continue
            raise
        if r.status_code >= 500 and attempt < len(backoff):
            log(f'[retry {attempt + 1}] HTTP {r.status_code}')
            time.sleep(backoff[attempt])
            continue
        return r
    raise RuntimeError('unreachable')


# ---------- 状态 ----------
def load_json(p, default):
    if os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    return default


def save_state(st):
    if DRY_RUN:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    st['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    tmp = STATE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def src_release():
    rels = gh_request('GET', f'{API}/repos/{SRC_REPO}/releases?per_page=100').json()
    for r in rels:
        if r['tag_name'] == SRC_TAG:
            return r
    raise SystemExit(f'source release {SRC_TAG} not found')


def dst_release_get():
    rels = gh_request('GET', f'{API}/repos/{DST_REPO}/releases?per_page=100').json()
    for r in rels:
        if r['tag_name'] == DST_TAG:
            return r
    return None


def dst_assets_paginated(rel_id):
    """A/四：必须分页读取，不用 release.assets 内嵌列表。"""
    out, page = [], 1
    while True:
        r = gh_request('GET',
                       f'{API}/repos/{DST_REPO}/releases/{rel_id}/assets?per_page=100&page={page}')
        if r.status_code != 200:
            return out
        chunk = r.json()
        if not chunk:
            break
        out += chunk
        if len(chunk) < 100:
            break
        page += 1
    return out


def asset_ok(a, rec, direction):
    """A1（4C.1 重写）：独立三方比对，禁止自证。

    参数 a 是远端实际资产元数据（src 或 dst），rec 是冻结基线 + 此前检查点。
    判定一律以**冻结基线 expect**（filename/size/source_sha256）为准，
    绝不用 a 自身写回 rec 再拿 rec 验 a。

    direction='src'：核对上游实际元数据。
    direction='dst'：核对目标实际元数据，并要求 state=='uploaded'。
    """
    expect_name = rec.get('filename')
    expect_size = rec.get('size_bytes')
    expect_sha = rec.get('source_sha256')
    if not (expect_name and expect_size is not None and expect_sha):
        return False                      # 基线缺项 → 永远不算已验证
    if a.get('id') != (rec.get('source_asset_id') if direction == 'src'
                       else rec.get('target_asset_id') if rec.get('target_asset_id') else a.get('id')):
        # src 必须有确定的 source_asset_id；dst 允许首次发现（rec 尚无 target_asset_id）
        if direction == 'src':
            return False
        if rec.get('target_asset_id') not in (None, 0) :
            return False
    if a.get('name') != expect_name:
        return False
    if a.get('size') != expect_size:
        return False
    a_sha = (a.get('digest') or '').split(':')[-1]
    if not a_sha or a_sha != expect_sha:
        return False
    if direction == 'dst':
        if (a.get('state') or '') != 'uploaded':
            return False
    return True


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def download_asset(asset, dest):
    h = dict(HDR)
    h['Accept'] = 'application/octet-stream'
    r = gh_request('GET', asset['url'], headers=h, stream=True, timeout=300)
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
    with open(path, 'rb') as f:
        r = requests.post(url, headers=h, data=f, timeout=3600)
    if r.status_code not in (200, 201):
        raise RuntimeError(f'upload failed {r.status_code}: {r.text[:300]}')
    return r.json()


def load_or_write_baseline(src, st):
    """A6：冻结上游基线（首次写入后不再改动；上游变化则隔离 new tag）。"""
    b = load_json(BASELINE_FILE, None)
    if b:
        return b
    b = {'source_repo': SRC_REPO, 'source_release_id': src['id'], 'source_tag': src['tag_name'],
         'target_repo': DST_REPO, 'target_tag': DST_TAG,
         'assets': {a['name']: {'asset_id': a['id'], 'filename': a['name'],
                                'size': a['size'],
                                'sha256': (a.get('digest') or '').split(':')[-1]}
                    for a in src['assets']}}
    if not DRY_RUN:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(BASELINE_FILE, 'w', encoding='utf-8') as f:
            json.dump(b, f, ensure_ascii=False, indent=1)
    return b


def check_baseline_diff(baseline, src):
    """上游与冻结基线不同 → 返回差异列表（隔离，不污染当前冻结版本）。"""
    cur = {a['name']: (a['id'], a['size'], (a.get('digest') or '').split(':')[-1])
           for a in src['assets']}
    diffs = []
    for n, v in baseline['assets'].items():
        c = cur.get(n)
        if not c:
            diffs.append(f'REMOVED {n}')
            continue
        if (v['asset_id'], v['size'], v['sha256']) != c:
            diffs.append(f'CHANGED {n}')
    for n in cur:
        if n not in baseline['assets']:
            diffs.append(f'ADDED {n}')
    return diffs


def main():
    if not TOKEN:
        log('[FATAL] no token')
        sys.exit(EXIT_FAIL)

    st = load_json(STATE_FILE, {'assets': {}})
    src = src_release()
    baseline = load_or_write_baseline(src, st)

    diffs = check_baseline_diff(baseline, src)
    if diffs:
        # A6: 不污染冻结版本 → 明确报错退出，由人工决定是否建新 tag
        log('[BASELINE-DIVERGED] ' + '; '.join(diffs[:5]))
        sys.exit(RC_CONFLICT)

    # A5: DRY_RUN 不得创建 release
    if DRY_RUN:
        rel = dst_release_get()
        if rel is None:
            log('[DRY] target release not exist; would create')
            rel = {'id': 0, 'upload_url': '', 'assets': []}
        dst_idx = {a['name']: a for a in dst_assets_paginated(rel['id'])} if rel.get('id') else {}
        names = [a['name'] for a in src['assets']]
        if BATCH_ASSET:
            names = [n for n in names if n == BATCH_ASSET]
        skipped, conflicts, copy = set(), set(), []
        for n in sorted(names):
            a = next(x for x in src['assets'] if x['name'] == n)
            rec = st['assets'].get(n, {})
            if a['name'] in dst_idx and asset_ok(dst_idx[n], rec, 'dst'):
                log(f'[DRY-SKIP-VERIFIED] {n}')
                skipped.add(n)
                continue
            if a['name'] in dst_idx:
                log(f'[DRY-CONFLICT] {n}: target exists but fails independent verify')
                conflicts.add(n)
                continue
            copy.append(n)
            log(f'[DRY] would copy {n} ({a["size"]} bytes)')
            if COUNT > 0 and len(copy) >= COUNT:
                break
        log('[DRY-SUMMARY] no state changed; '
            f'verified_skip={len(skipped)} conflicts={len(conflicts)} '
            f'would_copy={len(copy)} total={len(src["assets"])}')
        sys.exit(EXIT_OK)

    rel = dst_release_get()
    if rel is None:
        payload = {
            'tag_name': DST_TAG,
            'name': 'Final Edition (original archive)',
            'body': ('Independent public mirror of Renhuai123/ziwei-doushu tag final-edition.\n'
                     'Original author: Renhuai123 / Ouranic. Dataset license: CC BY 4.0. '
                     'Code license: MIT. NOT the official project.'),
            'draft': True, 'prerelease': True,
        }
        rel = gh_request('POST', f'{API}/repos/{DST_REPO}/releases', json=payload).json()

    dst_all = dst_assets_paginated(rel['id'])
    dst_idx = {a['name']: a for a in dst_all}

    assets = src['assets']
    if BATCH_ASSET:
        assets = [a for a in assets if a['name'] == BATCH_ASSET]
        if not assets:
            log(f'[FATAL] asset {BATCH_ASSET} not in source release')
            sys.exit(EXIT_FAIL)

    fail_exit = EXIT_OK
    processed = 0

    for a in sorted(assets, key=lambda x: x['size']):
        name = a['name']
        rec = st['assets'].get(name, {})
        want = (a.get('digest') or '').split(':')[-1]
        rec.update({
            'source_repo': SRC_REPO, 'source_release': SRC_TAG,
            'source_asset_id': a['id'], 'filename': name, 'size_bytes': a['size'],
            'source_sha256': want, 'target_release': DST_TAG,
        })
        st['assets'][name] = rec

        # ---------- A1/A2 目标已有 ----------
        if name in dst_idx:
            d = dst_idx[name]
            dsha = (d.get('digest') or '').split(':')[-1]
            if dsha and want and dsha != want:
                rec.update({'transfer_status': 'CONFLICT', 'verification_status': 'CONFLICT',
                            'target_asset_id': d['id'], 'target_sha256': dsha,
                            'target_size': d['size'],
                            'error_reason': 'same name, different sha256'})
                save_state(st)
                log(f'[CONFLICT] {name} dst_sha={dsha[:12]} src_sha={want[:12]}')
                fail_exit = RC_CONFLICT
                continue
            # 4C.1：先做独立三方比对（基线 vs 目标实际元数据），通过才允许记 HASH_VERIFIED
            prior_dst_id = rec.get('target_asset_id')
            ok = asset_ok(d, rec, 'dst') and (d.get('id') == rec.get('target_asset_id')
                                              if prior_dst_id else True)
            if not ok:
                rec.update({'transfer_status': 'CONFLICT', 'verification_status': 'CONFLICT',
                            'target_asset_id': d['id'], 'target_sha256': dsha,
                            'target_size': d['size'], 'target_state': d.get('state'),
                            'error_reason': 'target asset fails independent verification '
                                            '(name/size/sha/state mismatch vs frozen baseline)'})
                save_state(st)
                log(f'[CONFLICT] {name} dst fails verification: size={d.get("size")} '
                    f'sha={dsha[:12]} state={d.get("state")}')
                fail_exit = RC_CONFLICT
                continue
            rec.update({'target_asset_id': d['id'], 'target_sha256': dsha,
                        'target_size': d['size'], 'target_state': d.get('state'),
                        'transfer_status': 'TRANSFERRED', 'verification_status': 'HASH_VERIFIED'})
            save_state(st)
            log(f'[SKIP-VERIFIED-REBASE] {name} (independent verify passed)')
            continue

        # ---------- A2 同名不同 sha 且不同 asset_id ----------
        if not want:
            rec.update({'transfer_status': 'BLOCKED', 'verification_status': 'BLOCKED',
                        'error_reason': 'no official sha256 digest'})
            save_state(st)
            log(f'[BLOCKED] {name}: no digest')
            fail_exit = RC_VERIFY_FAIL
            continue

        rec.update({'transfer_status': 'TRANSFERRING',
                    'last_attempt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
        save_state(st)

        dest = os.path.join(TMP_DIR, name.replace('/', '_'))
        try:
            n = download_asset(a, dest)
            got = sha256_file(dest)
            if n != a['size'] or got != want:
                # A8: 摘要不符禁止重试
                rec.update({'transfer_status': 'BLOCKED', 'verification_status': 'BLOCKED',
                            'error_reason': f'source mismatch size={n}/{a["size"]} sha={got[:16]}'})
                save_state(st)
                log(f'[BLOCKED] {name}: source mismatch')
                fail_exit = RC_VERIFY_FAIL
                continue
            rec['transfer_status'] = 'TRANSFERRED'
            save_state(st)

            try:
                up = upload_asset(rel, dest, name)
            except Exception as e:
                rec.update({'transfer_status': 'BLOCKED', 'verification_status': 'BLOCKED',
                            'error_reason': f'upload failed: {str(e)[:200]}'})
                save_state(st)
                log(f'[BLOCKED] {name}: upload failed')
                fail_exit = RC_VERIFY_FAIL
                continue

            tsha = (up.get('digest') or '').split(':')[-1]
            ok = (tsha == want) and (up.get('size') == a['size']) and up.get('state') == 'uploaded'
            rec.update({'target_asset_id': up.get('id'), 'target_sha256': tsha,
                        'target_size': up.get('size'), 'target_state': up.get('state'),
                        'verification_status': 'HASH_VERIFIED' if ok else 'BLOCKED',
                        'error_reason': '' if ok else f'target verify fail sha={tsha[:16]}'})
            save_state(st)
            dst_idx[name] = up
            if not ok:
                fail_exit = RC_VERIFY_FAIL
            log(f'[{"OK" if ok else "FAIL"}] {name} {a["size"]} bytes')
        finally:
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
        processed += 1
        if COUNT > 0 and processed >= COUNT:
            break
        if DEADLINE_SEC and (__import__('time').time() - _T0) >= DEADLINE_SEC:
            log(f'[DEADLINE] 已达软时限 {DEADLINE_SEC}s，安全退出；'
                f'剩余由下次运行从真实远端状态继续')
            break

    done = sum(1 for v in st['assets'].values()
               if v.get('verification_status') in ('HASH_VERIFIED', 'RESTORE_VERIFIED'))
    log(f'[SUMMARY] verified={done} total_assets={len(src["assets"])}')
    sys.exit(fail_exit)


if __name__ == '__main__':
    main()
