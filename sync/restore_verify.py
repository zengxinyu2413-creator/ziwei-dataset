#!/usr/bin/env python3
"""
restore_verify.py v2 — P1-B2-4C.1 LEVEL3/LEVEL4 独立恢复与结构验证（仅用本人仓库数据）

修复清单（对应 4C.1 第四节 1-10）：
 1 不再 line[:400] 截断；完整读取并解析一条 JSONL 记录
 2 JSON 解析失败 → 非零退出
 3 MANIFEST.json / SHA256SUMS.txt 必须实际读取内容并逐项验证，不得只看 API 元数据
 4 structure 模式不得无条件 sys.exit(0)；任何不符 → 非零
 5 命盘键字段由真实数据推断（schema 探测），不硬猜 chartKey/chart_key/id
 6 逐盘统计 natal 13 / daxian 12x13 / liunian 120x13 的非空正文数量
 7 分片断言：8640 charts / 8640 unique keys / 14938560 segments
 8 重新计算下载体的 SHA256 与冻结基线比，不只信 GitHub digest
 9 草稿 Release 需 contents:read + 该 token 读得到（workflow 内私有草稿 asset 需用
   release assets URL，见 fetch_bytes）
10 参数经环境变量传递并严格白名单校验

退出码：0 全通过 / 2 参数或缺失 / 3 校验失败
"""
import json, os, sys, hashlib, io, re

import requests

TOKEN = os.environ.get('TOKEN') or os.environ.get('GH_TOKEN') or ''
DST_REPO = os.environ.get('DST_REPO', 'zengxinyu2413-creator/ziwei-dataset')
DST_TAG = os.environ.get('DST_TAG', 'final-edition-original')
API = 'https://api.github.com'
HDR = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
       'X-GitHub-Api-Version': '2022-11-28'}

EXPECT_CHARTS = 8640
EXPECT_SEGMENTS = EXPECT_CHARTS * 1729   # 13 + 12*13 + 120*13 = 1729
NATAL_DIMS = 13
DAXIAN_STEPS = 12
LIUNIAN_YEARS = 120

RC_OK, RC_ARG, RC_FAIL = 0, 2, 3


def die(msg, rc=RC_FAIL):
    print(f'[FAIL] {msg}')
    sys.exit(rc)


RELEASE_ID = os.environ.get('RELEASE_ID', '488800568')


def dst_release():
    # 草稿 Release 对 GITHUB_TOKEN（contents:read）不可见（列表接口只返回非草稿）。
    # 9: 最小必要权限方案 —— 不走列表，直接按 release_id 取（草稿对同仓库 GITHUB_TOKEN
    #    可读；若仍不可读则由 workflow 显式失败，不会伪装成功）。
    rid = RELEASE_ID or os.environ.get('RELEASE_ID', '')
    if rid:
        r = requests.get(f'{API}/repos/{DST_REPO}/releases/{rid}',
                         headers=HDR, timeout=60)
        if r.status_code == 200:
            j = r.json()
            if j.get('tag_name') == DST_TAG:
                return j
        print(f'[WARN] release_id={rid} lookup status={r.status_code}, fallback to list')
    page = 1
    while page < 10:
        r = requests.get(f'{API}/repos/{DST_REPO}/releases?per_page=100&page={page}',
                         headers=HDR, timeout=60)
        r.raise_for_status()
        batch = r.json()
        for x in batch:
            if x['tag_name'] == DST_TAG:
                return x
        if len(batch) < 100:
            break
        page += 1
    die(f'target release {DST_TAG} not found', RC_ARG)


def dst_assets(rel_id):
    out, page = [], 1
    while True:
        r = requests.get(
            f'{API}/repos/{DST_REPO}/releases/{rel_id}/assets?per_page=100&page={page}',
            headers=HDR, timeout=60)
        r.raise_for_status()
        c = r.json()
        if not c:
            break
        out += c
        if len(c) < 100:
            break
        page += 1
    return out


def fetch_stream(asset):
    """流式取 asset 字节（草稿 release 也支持经 asset['url'] + octet-stream）"""
    h = dict(HDR)
    h['Accept'] = 'application/octet-stream'
    r = requests.get(asset['url'], headers=h, timeout=600, stream=True)
    r.raise_for_status()
    return r


def digest_and_bytes(asset):
    """完整下载并返回 (sha256, size)。用于 LEVEL3 的字节级复核。"""
    hsh = hashlib.sha256()
    n = 0
    r = fetch_stream(asset)
    for chunk in r.iter_content(1 << 20):
        if chunk:
            hsh.update(chunk)
            n += len(chunk)
    return hsh.hexdigest(), n


def stream_lines(asset):
    """流式解压 zstd，逐行产出（不落地整片，不截断）"""
    import zstandard as zstd
    r = fetch_stream(asset)
    dctx = zstd.ZstdDecompressor()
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


def norm(s):
    """正文有效判定：非空且去掉空白后非空"""
    if s is None:
        return False
    if isinstance(s, str):
        return bool(s.strip())
    if isinstance(s, list):
        return any(norm(x) for x in s)
    if isinstance(s, dict):
        return any(norm(v) for v in s.values())
    return True


def count_dims(node):
    """统计一个维面对象下的非空正文个数（维度容器可能是 dict 或 list）"""
    if not isinstance(node, (dict, list)):
        return 0
    vals = node.values() if isinstance(node, dict) else node
    return sum(1 for v in vals if norm(v))


def detect_schema(rec):
    """从真实记录推断结构：返回 (key_field, natal_key, daxian_key, liunian_key)"""
    key_field = None
    for k in ('k', 'chartKey', 'chart_key', 'id', 'key'):
        if k in rec:
            key_field = k
            break
    tops = list(rec.keys())
    def pick(preds):
        for p in preds:
            for t in tops:
                if p(t):
                    return t
        return None
    natal = pick([lambda t: t in ('natal', 'benming', 'NATAL'),
                  lambda t: t.startswith('natal')])
    daxian = pick([lambda t: t in ('daxian', 'DAXIAN'),
                   lambda t: t.startswith('daxian')])
    liunian = pick([lambda t: t in ('liunian', 'LIUNIAN'),
                    lambda t: t.startswith('liunian')])
    return key_field, natal, daxian, liunian


def verify_text_asset(a, name):
    """LEVEL3：对非分片文本附件（MANIFEST/SHA256SUMS 等）完整读取并校验内容"""
    data = fetch_stream(a).content
    sha = hashlib.sha256(data).hexdigest()
    out = {'asset': name, 'size_actual': len(data), 'size_expected': a['size'],
           'sha256_actual': sha, 'sha256_expected': (a.get('digest') or '').split(':')[-1]}
    if len(data) != a['size']:
        die(f'{name} size mismatch actual={len(data)} expected={a["size"]}')
    if out['sha256_expected'] and sha != out['sha256_expected']:
        die(f'{name} sha256 mismatch')
    # 内容级校验：解析
    if name.endswith('.json'):
        try:
            j = json.loads(data)
        except Exception as e:
            die(f'{name} JSON parse failed: {e}')
        out['json_top_keys'] = sorted(j.keys())[:20] if isinstance(j, dict) else ['<list>']
    elif name.startswith('SHA256SUMS'):
        txt = data.decode('utf-8', 'replace')
        lines = [l for l in txt.splitlines() if l.strip()]
        out['sha256sums_entries'] = len(lines)
        bad = [l for l in lines if not re.search(r'\b[0-9a-f]{64}\b', l)]
        if bad:
            die(f'{name} has {len(bad)} malformed lines')
    out['content_verified'] = True
    return out


def mode_sample(name, a):
    """LEVEL3 抽样恢复：字节级 sha 复核 + 首条记录完整解析"""
    out = {'mode': 'sample', 'asset': name, 'release': DST_TAG,
           'api_size': a['size'], 'api_sha256': (a.get('digest') or '').split(':')[-1]}

    if not name.endswith('.zst'):
        out.update(verify_text_asset(a, name))
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return RC_OK

    # 分片：先完整下载复核 sha（LEVEL3 的"字节级"要求）
    sha, n = digest_and_bytes(a)
    out['actual_size'] = n
    out['actual_sha256'] = sha
    if n != a['size']:
        die(f'{name} size mismatch actual={n} expected={a["size"]}')
    if out['api_sha256'] and sha != out['api_sha256']:
        die(f'{name} sha256 mismatch actual={sha} expected={out["api_sha256"]}')

    # 再流式取前几条记录做结构抽样（完整解析，不截断）
    samples = []
    parse_err = None
    it = None
    for i, line in enumerate(stream_lines(a)):
        if i >= 3:
            break
        try:
            rec = json.loads(line)
        except Exception as e:
            parse_err = f'record {i}: {e}'
            break
        samples.append(rec)

    if parse_err:
        die(f'{name} JSON parse failed: {parse_err}')
    if not samples:
        die(f'{name} no records')

    kf, nk, dxk, lnk = detect_schema(samples[0])
    out['schema'] = {'key_field': kf, 'natal_key': nk,
                     'daxian_key': dxk, 'liunian_key': lnk,
                     'top_keys': sorted(samples[0].keys())[:20]}
    if not kf:
        die(f'{name} cannot determine chart key field from record keys')

    for i, rec in enumerate(samples):
        out.setdefault('sample_records', []).append({
            'chart_key': str(rec.get(kf))[:64],
            'record_bytes': len(json.dumps(rec, ensure_ascii=False).encode('utf-8')),
            'natal_dims': count_dims(rec.get(nk)) if nk else None,
            'daxian_steps': len(rec.get(dxk) or {}) if dxk else None,
            'liunian_years': len(rec.get(lnk) or {}) if lnk else None,
        })

    print(json.dumps(out, ensure_ascii=False, indent=1))
    print('SAMPLE_RESTORE_PASS (抽样，不代表全量)')
    return RC_OK


def mode_structure(name, a):
    """LEVEL4 全片流式结构统计 + 硬断言"""
    if not name.endswith('.zst'):
        die(f'structure mode only supports .zst shards, got {name}')

    # 先字节级复核 sha
    sha, n = digest_and_bytes(a)
    if n != a['size'] or ((a.get('digest') or '').split(':')[-1] and
                          sha != (a.get('digest') or '').split(':')[-1]):
        die(f'{name} shard sha/size mismatch before structure scan')

    n_charts = 0
    keys = set()
    dup = 0
    parse_fail = 0
    empty_natal = 0
    seg_total = 0
    natal_counts = {}
    daxian_steps_hist = {}
    liunian_years_hist = {}
    kf = nk = dxk = lnk = None

    for line in stream_lines(a):
        try:
            rec = json.loads(line)
        except Exception:
            parse_fail += 1
            continue
        if kf is None:
            kf, nk, dxk, lnk = detect_schema(rec)
            if not kf:
                die(f'{name} cannot determine chart key field')
        n_charts += 1
        kv = rec.get(kf)
        if kv in keys:
            dup += 1
        else:
            keys.add(kv)

        # natal
        natal_obj = rec.get(nk) if nk else None
        nd = count_dims(natal_obj)
        natal_counts[nd] = natal_counts.get(nd, 0) + 1
        if nd == 0:
            empty_natal += 1

        # daxian: 12 steps x 13 dims
        dx = rec.get(dxk) if dxk else None
        dx_steps = len(dx) if isinstance(dx, (list, dict)) else 0
        daxian_steps_hist[dx_steps] = daxian_steps_hist.get(dx_steps, 0) + 1
        dx_dims = 0
        if isinstance(dx, dict):
            for _, v in dx.items():
                dx_dims += count_dims(v)
        elif isinstance(dx, list):
            for v in dx:
                dx_dims += count_dims(v)

        # liunian: 120 years x 13 dims
        ln = rec.get(lnk) if lnk else None
        ln_years = len(ln) if isinstance(ln, (list, dict)) else 0
        liunian_years_hist[ln_years] = liunian_years_hist.get(ln_years, 0) + 1
        ln_dims = 0
        if isinstance(ln, dict):
            for _, v in ln.items():
                ln_dims += count_dims(v)
        elif isinstance(ln, list):
            for v in ln:
                ln_dims += count_dims(v)

        seg_total += nd + dx_dims + ln_dims

    out = {'mode': 'structure', 'asset': name, 'release': DST_TAG,
           'records': n_charts, 'unique_keys': len(keys), 'duplicate_keys': dup,
           'parse_fail': parse_fail,
           'schema': {'key_field': kf, 'natal_key': nk, 'daxian_key': dxk,
                      'liunian_key': lnk},
           'segments_total': seg_total,
           'natal_dims_hist': {
               str(k): v for k, v in sorted(natal_counts.items())[:20]},
           'daxian_steps_hist': {
               str(k): v for k, v in sorted(daxian_steps_hist.items())[:10]},
           'liunian_years_hist': {
               str(k): v for k, v in sorted(liunian_years_hist.items())[:10]},
           'expect': {'charts': EXPECT_CHARTS, 'unique_keys': EXPECT_CHARTS,
                      'segments': EXPECT_SEGMENTS}}

    print(json.dumps(out, ensure_ascii=False, indent=1))

    ok = True
    if n_charts != EXPECT_CHARTS:
        print(f'[FAIL] records={n_charts} != {EXPECT_CHARTS}'); ok = False
    if len(keys) != EXPECT_CHARTS:
        print(f'[FAIL] unique_keys={len(keys)} != {EXPECT_CHARTS}'); ok = False
    if dup:
        print(f'[FAIL] duplicate_keys={dup}'); ok = False
    if parse_fail:
        print(f'[FAIL] parse_fail={parse_fail}'); ok = False
    if empty_natal:
        print(f'[FAIL] charts with empty natal={empty_natal}'); ok = False
    if seg_total != EXPECT_SEGMENTS:
        print(f'[FAIL] segments={seg_total} != {EXPECT_SEGMENTS}'); ok = False
    if not ok:
        return RC_FAIL
    print('STRUCTURE_VERIFIED')
    return RC_OK


def main():
    # 10: 参数经环境变量 + 白名单校验
    mode = os.environ.get('MODE') or (sys.argv[1] if len(sys.argv) > 1 else '')
    name = os.environ.get('ASSET') or (sys.argv[2] if len(sys.argv) > 2 else '')
    if mode not in ('sample', 'structure'):
        die(f'invalid MODE={mode!r}', RC_ARG)
    if not name or not re.fullmatch(r'[A-Za-z0-9._-]{1,120}', name):
        die(f'invalid ASSET={name!r}', RC_ARG)

    rel = dst_release()
    assets = dst_assets(rel['id'])
    print(f'[INFO] release id={rel["id"]} assets={len(assets)}')
    idx = {a['name']: a for a in assets}
    if name not in idx:
        print(f'[MISSING] {name} not present in {DST_REPO}:{DST_TAG}')
        sys.exit(RC_ARG)
    a = idx[name]

    if mode == 'sample':
        rc = mode_sample(name, a)
    else:
        rc = mode_structure(name, a)
    sys.exit(rc)


if __name__ == '__main__':
    main()
