#!/usr/bin/env python3
"""
restore_verify.py v3 — 独立恢复 / 结构校验（只用本人仓库数据，只读 GET）

与 v2 的关键差异（v2 的结构统计口径是错的）：
  v2 对 daxian/liunian 的每一步/每一年直接调用 count_dims(v)，
  把 age / palace / dxStep / step / b / taisuiSihua / taisuiBranch ... 这些
  元数据字段也当成"解读正文"计数 → 一盘的段数被严重抬高（例如把 12 步的
  age 列表、palace 字符串算成正文），"14938560 段"这个断言因此失去意义。

v3 的口径：**只统计名为 `c` 的字段里的 13 个主题正文**，且：
  * natal：13 个主题键，每个键必须是 非空 str（不是"非空数字/非空字典"）
  * daxian：12 个 step，每个 step 的正文 = step["c"]（13 个主题键，非空 str）
  * liunian：120 个 age，每个 age 的正文 = age["c"]（13 个主题键，非空 str）
  * 兼容 queries wrapper 形式：
        sections["natal.<theme>"]  ->  本命主题正文
        daxian[i]["raw"]["c"]      ->  该步正文
        liunian[i]["raw"]["c"]     ->  该年正文
  * 禁止用"非空字典/非空数字"当作正文存在的证据：正文必须是去掉空白后非空的
    str（dict 只有其值全部递归通过 norm() 才算正文容器，且必须正好 13 个键）

探测 + 校验双轨（不写死 schema）：
  probe(rec) 记录「实际探到什么」；随后 validate(rec, probe) 逐盘校验「探到的东西
  必须成立」。探测不到（无 key 字段 / 无 natal / 无 c / 主题数不是 13）→ 直接失败，
  不会因为"猜一个默认值"而静默放过。

退出码：0 通过 / 2 参数错(或本地文件不存在/不可读) / 3 校验失败
"""
import json
import os
import re
import sys
import hashlib

try:
    import requests
except Exception:  # 本地跑 --file 模式时允许没有 requests
    requests = None

TOKEN = (os.environ.get('TOKEN') or os.environ.get('GITHUB_TOKEN')
         or os.environ.get('GH_TOKEN') or '')
DST_REPO = os.environ.get('DST_REPO', 'zengxinyu2413-creator/ziwei-dataset')
DST_TAG = os.environ.get('DST_TAG', 'final-edition-original')
RELEASE_ID = os.environ.get('RELEASE_ID', '488800568')
API = 'https://api.github.com'
HDR = {'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
       'X-GitHub-Api-Version': '2022-11-28'}

EXPECT_CHARTS = 8640
NATAL_DIMS = 13
DAXIAN_STEPS = 12
LIUNIAN_YEARS = 120
TOPICS_PER_STEP = 13
SEG_PER_CHART = NATAL_DIMS + DAXIAN_STEPS * TOPICS_PER_STEP + LIUNIAN_YEARS * TOPICS_PER_STEP
EXPECT_SEGMENTS = EXPECT_CHARTS * SEG_PER_CHART  # 8640 * 1729 = 14938560

RC_OK, RC_ARG, RC_FAIL = 0, 2, 3

# 元数据字段：明确不是正文，探测/统计时一律跳过
META_KEYS = {
    'k', 'engine', 'jz', 'jzName', 'lm', 'ld', 'h', 'g', 'refSolar', 'wxj',
    'mingBranch', 'shenBranch', 'ms',
    'step', 'age', 'b', 'palace', 'dxStep',
    'taisuiBranch', 'taisuiBranchName', 'taisuiPalace', 'taisuiStem',
    'taisuiStemName', 'taisuiSihua',
}
# 这些顶层键是结构化推演（星曜/四化表），不是解读正文
NON_TEXT_TOPS = {'flow12', 'meta', 'index', 'sha256', 'raw'}


def die(msg, rc=RC_FAIL):
    print(f'[FAIL] {msg}')
    sys.exit(rc)


def _is_nonempty_text(x):
    """真正的正文判定：只认 str 且 strip() 后非空。
    v2 的 `return True`（任何非 None 对象都算正文）是本次修复的核心缺陷。"""
    return isinstance(x, str) and bool(x.strip())


def norm(x):
    """正文有效性（递归版，仅用于 dict 容器）：
    - str  -> strip() 后非空
    - dict -> 每个值都 norm 且非空（避免"有 key 没内容"被算成正文）
    - list -> 任一元素 norm
    - 其它 -> False（数字 / bool / None 永远不是正文证据）
    """
    if _is_nonempty_text(x):
        return True
    if isinstance(x, dict):
        return bool(x) and all(norm(v) for v in x.values())
    if isinstance(x, list):
        return any(norm(v) for v in x)
    return False


def count_dims(node):
    """统计一个"主题容器"下真正非空的主题正文个数。
    node 必须是 dict（主题名 -> 正文）；list/标量一律 0。
    """
    if not isinstance(node, dict):
        return 0
    return sum(1 for k, v in node.items() if k not in META_KEYS and _is_nonempty_text(v))


def _unwrap_step(container):
    """把一步/一年的对象归一化成 (正文dict, meta_dict)。

    只认「包装对象里的正文槽位」这条唯一路径：
      {"c": {...13 主题...}, "age":..., "palace":...}      -> container['c']
      {"raw": {"c": {...13 主题...}, ...}, "index":...}    -> container['raw']['c']

    v3 修正：v2 在这里把 `container['c']` 整个容器直接当成正文，
    于是 `liunian[57].c` 少了一个主题键（只剩 12 个）时仍然有 dict 可数，
    缺段被静默掩盖。现在只认严格 13 主题的 c / raw.c，形状不对返回 None，
    由调用方判 fail。
    """
    if not isinstance(container, dict):
        return None, container
    if isinstance(container.get('raw'), dict):
        raw = container['raw']
        return _exact_topics(raw.get('c')), raw
    return _exact_topics(container.get('c')), container


def _exact_topics(c_obj):
    """c 槽位必须是 dict 且恰好 13 个主题键；否则不算正文容器（返回 None）。"""
    if not isinstance(c_obj, dict):
        return None
    if len(_topics_of(c_obj)) != TOPICS_PER_STEP:
        return None
    return c_obj


def _topics_of(c_obj):
    """从 c 对象里取出 13 个主题（过滤掉可能的元数据键）"""
    if not isinstance(c_obj, dict):
        return {}
    return {k: v for k, v in c_obj.items() if k not in META_KEYS}


def _natal_topics(rec, natal_key):
    """取本命 13 主题：兼容两种形态
      A. rec["natal"] = {"overview": "正文", ...}
      B. rec["sections"] = {"natal.overview": {"text": "正文"}, ...}   (queries wrapper)
    第 B 种里 rec["natal"] 可能不存在，所以这里两处都看。
    """
    obj = rec.get(natal_key)
    if isinstance(obj, dict):
        sec = obj.get('sections')
        if isinstance(sec, dict):
            return _topics_from_sections(sec, natal_key)
        if _looks_like_topics(obj):
            return _topics_of(obj)
        # rec["natal"] 是壳（{"sections":...} 之外的形态）→ 继续看顶层
    sec = rec.get('sections')
    if isinstance(sec, dict):
        got = _topics_from_sections(sec, natal_key)
        if got:
            return got
    if isinstance(obj, dict):
        return _topics_of(obj)
    return None


def _looks_like_topics(obj):
    """obj 看起来像「主题名 -> 正文」，而不是 {"sections": ...} 这类壳。"""
    if not isinstance(obj, dict):
        return False
    if not obj:
        return False
    return not all(isinstance(v, dict) and ('text' in v or 'chars' in v)
                   for v in obj.values())


def _topics_from_sections(sec, natal_key):
    pre = f'{natal_key}.'
    topics = {}
    for sk, sv in sec.items():
        if not isinstance(sk, str) or not sk.startswith(pre):
            continue
        t = sk[len(pre):]
        if not t or '.' in t:
            continue
        if isinstance(sv, dict) and 'text' in sv:
            topics[t] = sv['text']
        else:
            topics[t] = sv
    return topics


def _pick_top(rec, names, prefixes):
    for n in names:
        if isinstance(rec.get(n), (dict, list)):
            return n
    for k in rec:
        if k in NON_TEXT_TOPS:
            continue
        if any(k.startswith(p) for p in prefixes):
            return k
    return None


def detect_schema(rec):
    """从真实记录推断结构：返回 dict。
    探测不到就返回 Nones，调用方必须据此失败（不猜默认值）。
    """
    if not isinstance(rec, dict):
        return {'key_field': None, 'natal_key': None, 'daxian_key': None,
                'liunian_key': None, 'step_shape': None, 'wrapper': None}

    key_field = None
    for k in ('k', 'chartKey', 'chart_key', 'id', 'key'):
        if k in rec and isinstance(rec[k], (str, int)):
            key_field = k
            break

    natal_key = _pick_top(rec, ('natal', 'benming', 'NATAL'), ('natal', 'benming'))
    # wrapper 形态：本命在顶层 sections["natal.<theme>"]，没有 rec["natal"]
    if natal_key is None and isinstance(rec.get('sections'), dict):
        pre = None
        for sk in rec['sections']:
            if isinstance(sk, str) and '.' in sk:
                pre = sk.split('.', 1)[0]
                break
        if pre and _topics_from_sections(rec['sections'], pre):
            natal_key = pre
    daxian_key = _pick_top(rec, ('daxian', 'DAXIAN'), ('daxian',))
    liunian_key = _pick_top(rec, ('liunian', 'LIUNIAN'), ('liunian',))

    # step 形状：直接 c / raw.c / 无 wrapper
    step_shape = None
    wrapper = None
    for keys in ((daxian_key,), (liunian_key,)):
        kk = keys[0]
        if not kk:
            continue
        seq = rec.get(kk)
        if isinstance(seq, list) and seq and isinstance(seq[0], dict):
            s0 = seq[0]
            if isinstance(s0.get('c'), dict):
                step_shape = 'c'
            elif isinstance(s0.get('raw'), dict) and isinstance(s0['raw'].get('c'), dict):
                step_shape = 'raw.c'
                wrapper = 'raw'
            else:
                step_shape = 'unknown'
            break
    return {'key_field': key_field, 'natal_key': natal_key,
            'daxian_key': daxian_key, 'liunian_key': liunian_key,
            'step_shape': step_shape, 'wrapper': wrapper}


def _seq_items(seq_obj):
    """把 daxian/liunian 容器展开成 (标签, item) 列表。
    list -> 用下标；dict -> 用 key（真实数据是 list，dict 形态也容许，但数量必须 12/120）
    """
    if isinstance(seq_obj, list):
        return list(enumerate(seq_obj)), 'list'
    if isinstance(seq_obj, dict):
        return list(seq_obj.items()), 'dict'
    return [], 'none'


def _items_ok(items, expect_n, top):
    """统一校验：容器长度、每项是否 13 个主题、是否空正文。
    返回 (ok, detail)
    """
    detail = {'count': len(items), 'empty_bodies': 0, 'bad_topic_counts': [],
              'meta_only': 0, 'non_text_bodies': 0}
    if len(items) != expect_n:
        detail['count_mismatch'] = f'{len(items)} != {expect_n}'
        return False, detail

    for label, it in items:
        body, meta = _unwrap_step(it)
        if body is None:
            # 没有 c / raw.c，或 c 里的主题数不是 13：
            # 典型 v2 误计来源 = 只剩 age/palace/dxStep/taisuiSihua 之类的元数据
            raw_c = meta.get('c') if isinstance(meta, dict) else None
            if isinstance(raw_c, dict):
                # 有 c 但主题数不对 → 记成 bad_topic_counts，同时空正文/非文本也要点名
                n = count_dims(_topics_of(raw_c))
                detail['bad_topic_counts'].append(f'{label}:{n}')
                if any(not _is_nonempty_text(v) for v in _topics_of(raw_c).values()):
                    detail['empty_bodies'] += 1
                if any(not isinstance(v, str) for v in _topics_of(raw_c).values()):
                    detail['non_text_bodies'] += 1
            elif isinstance(meta, dict):
                detail['meta_only'] += 1
            continue
        topics = _topics_of(body)
        n = count_dims(topics)
        if n != TOPICS_PER_STEP:
            detail['bad_topic_counts'].append(f'{label}:{n}')
        if any(not _is_nonempty_text(v) for v in topics.values()):
            detail['empty_bodies'] += 1
        if any(not isinstance(v, str) for v in topics.values()):
            detail['non_text_bodies'] += 1

    ok = (not detail['meta_only'] and not detail['bad_topic_counts']
          and not detail['empty_bodies'] and not detail['non_text_bodies'])
    return ok, detail


def validate_chart(rec, probe):
    """逐盘严格校验「探到的结构必须成立」，返回报告 dict。
    任何一项不满足都 return ok=False（调用方据此非零退出）。
    """
    rep = {'ok': True, 'fail': []}
    kf = probe['key_field']
    nk = probe['natal_key']
    dxk = probe['daxian_key']
    lnk = probe['liunian_key']

    def bad(m):
        rep['ok'] = False
        rep['fail'].append(m)

    # ---- key ----
    if not kf:
        bad('no chart key field')
        rep['key'] = None
    else:
        kv = rec.get(kf)
        rep['key'] = kv
        if not isinstance(kv, (str, int)) or not str(kv).strip():
            bad(f'empty chart key {kv!r}')

    # ---- natal: 13 themes, each non-empty str ----
    rep['natal'] = None
    if not nk:
        bad('no natal container')
    else:
        topics = _natal_topics(rec, nk)
        if topics is None:
            bad(f'natal not a dict/container: {type(rec.get(nk)).__name__}')
            topics = {}
        rep['natal'] = count_dims(topics)
        if len(topics) != NATAL_DIMS:
            bad(f'natal topics {len(topics)} != {NATAL_DIMS}')
        for k, v in topics.items():
            if not _is_nonempty_text(v):
                bad(f'natal.{k} body not non-empty str ({type(v).__name__})')

    # ---- daxian: 12 steps x 13 themes ----
    rep['daxian'] = None
    if not dxk:
        bad('no daxian container')
    else:
        items, shape = _seq_items(rec.get(dxk))
        rep['daxian_shape'] = shape
        ok, d = _items_ok(items, DAXIAN_STEPS, 'daxian')
        rep['daxian'] = d
        if not ok:
            bad(f'daxian bad: {json.dumps(d, ensure_ascii=False)}')

    # ---- liunian: 120 ages x 13 themes ----
    rep['liunian'] = None
    if not lnk:
        bad('no liunian container')
    else:
        items, shape = _seq_items(rec.get(lnk))
        rep['liunian_shape'] = shape
        ok, d = _items_ok(items, LIUNIAN_YEARS, 'liunian')
        rep['liunian'] = d
        if not ok:
            bad(f'liunian bad: {json.dumps(d, ensure_ascii=False)}')

    # ---- 元数据不应被计成正文：把 v2 那种误计暴露出来 ----
    # 如果某个 step 顶层有 c 但 c 是 dict 且 13 个值全是 str 才 ok；
    # 若 c 缺失而只有 age/palace → _items_ok 已把它记进 meta_only 并判 fail。
    return rep


def chart_segments(rec, probe):
    """返回该盘的「有效解读段数」= 本命 13 + 12*13 + 120*13 = 1729（按规矩计数）"""
    nk = probe['natal_key']
    dxk = probe['daxian_key']
    lnk = probe['liunian_key']
    n = 0
    if nk:
        topics = _natal_topics(rec, nk) or {}
        n += count_dims(topics)
    for kk, need in ((dxk, DAXIAN_STEPS), (lnk, LIUNIAN_YEARS)):
        if not kk:
            continue
        items, _ = _seq_items(rec.get(kk))
        for _, it in items:
            body, meta = _unwrap_step(it)
            if body is not None:
                n += count_dims(_topics_of(body))
            else:
                # 未达 13 主题的段仍要计数（否则缺段会被算成「整段不存在」而不入账）
                c_obj = None
                if isinstance(it, dict):
                    if isinstance(it.get('raw'), dict):
                        c_obj = it['raw'].get('c')
                    if c_obj is None:
                        c_obj = it.get('c')
                if isinstance(c_obj, dict):
                    n += count_dims(_topics_of(c_obj))
    return n


# --------------------------------------------------------------------------
# 本地/远端 IO
# --------------------------------------------------------------------------
def dst_release():
    """草稿 Release 对 GITHUB_TOKEN 的列表接口不可见 → 按 release_id 直取。"""
    rid = RELEASE_ID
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
            if x.get('tag_name') == DST_TAG:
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
    h = dict(HDR)
    h['Accept'] = 'application/octet-stream'
    r = requests.get(asset['url'], headers=h, timeout=600, stream=True)
    r.raise_for_status()
    return r


def stream_lines(asset):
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


def stream_lines_local(path):
    """本地 zstd 分片逐行流出（不读进内存，不落地解压文件）"""
    import zstandard as zstd
    dctx = zstd.ZstdDecompressor()
    with open(path, 'rb') as f:
        buf = b''
        with dctx.stream_reader(f, read_across_frames=True) as reader:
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


def digest_and_bytes(asset):
    hsh = hashlib.sha256()
    n = 0
    r = fetch_stream(asset)
    for chunk in r.iter_content(1 << 20):
        if chunk:
            hsh.update(chunk)
            n += len(chunk)
    return hsh.hexdigest(), n


# --------------------------------------------------------------------------
# 结构统计（核心修复）
# --------------------------------------------------------------------------
def structure_stats(lines_iter, expect_charts=EXPECT_CHARTS):
    """对一片 JSONL 流做全量结构统计 + 硬断言。
    返回 report dict（含 ok / fail 列表），不打印不退出。
    """
    n_charts = 0
    keys = set()
    dup_keys = 0
    parse_fail = 0
    probe = None
    seg_total = 0
    fail = []
    topic_hist = {}
    chart_bad = 0
    empty_natal = 0
    meta_only_steps = 0

    for line in lines_iter:
        try:
            rec = json.loads(line)
        except Exception as e:
            parse_fail += 1
            continue
        if not isinstance(rec, dict):
            parse_fail += 1
            continue
        if probe is None:
            probe = detect_schema(rec)
            if not probe['key_field']:
                return {'ok': False, 'fail': ['cannot determine chart key field'],
                        'probe': probe, 'records': n_charts}
            if not probe['natal_key'] or not probe['daxian_key'] or not probe['liunian_key']:
                return {'ok': False, 'fail': ['cannot determine natal/daxian/liunian container'],
                        'probe': probe, 'records': n_charts}
            if probe['step_shape'] not in ('c', 'raw.c'):
                return {'ok': False,
                        'fail': [f"cannot determine step body field (step_shape={probe['step_shape']})"],
                        'probe': probe, 'records': n_charts}

        n_charts += 1
        kv = rec.get(probe['key_field'])
        if kv in keys:
            dup_keys += 1
        else:
            keys.add(kv)

        rep = validate_chart(rec, probe)
        if not rep['ok']:
            chart_bad += 1
            if chart_bad <= 3:
                fail.append(f'chart {kv!r}: ' + '; '.join(rep['fail'])[:400])
            # 继续统计，便于一次报告多类问题
        if rep.get('natal') == 0:
            empty_natal += 1

        seg_total += chart_segments(rec, probe)

        # 主题数直方图（对第一盘记一次即可，避免热路径开销）
        if n_charts == 1:
            for kk in (probe['natal_key'], probe['daxian_key'], probe['liunian_key']):
                if not kk:
                    continue
                obj = rec.get(kk)
                items, _ = _seq_items(obj) if isinstance(obj, (list, dict)) else ([], 'none')
                if kk == probe['natal_key']:
                    topic_hist[kk] = count_dims(_topics_of(obj)) if isinstance(obj, dict) else 0
                else:
                    cnt = 0
                    for _, it in items:
                        body, _ = _unwrap_step(it)
                        if body is not None:
                            cnt += count_dims(_topics_of(body))
                    topic_hist[kk] = cnt

    if probe is None:
        return {'ok': False, 'fail': ['no records parsed'], 'probe': probe,
                'records': 0, 'parse_fail': parse_fail}

    for label, got, want in (
        ('records', n_charts, expect_charts),
        ('unique_keys', len(keys), expect_charts),
        ('segments_total', seg_total, expect_charts * SEG_PER_CHART),
    ):
        if got != want:
            fail.append(f'{label}={got} != {want}')
    if dup_keys:
        fail.append(f'duplicate_keys={dup_keys}')
    if parse_fail:
        fail.append(f'parse_fail={parse_fail}')
    if chart_bad:
        fail.append(f'charts_with_bad_structure={chart_bad}')
    if empty_natal:
        fail.append(f'charts_with_empty_natal={empty_natal}')

    return {
        'ok': not fail,
        'fail': fail,
        'probe': probe,
        'records': n_charts,
        'unique_keys': len(keys),
        'duplicate_keys': dup_keys,
        'parse_fail': parse_fail,
        'segments_total': seg_total,
        'seg_per_chart': SEG_PER_CHART,
        'charts_with_bad_structure': chart_bad,
        'charts_with_empty_natal': empty_natal,
        'topic_hist_first_chart': topic_hist,
        'expect': {'charts': expect_charts, 'unique_keys': expect_charts,
                   'segments': expect_charts * SEG_PER_CHART},
    }


def mode_structure(name, a=None, path=None):
    """LEVEL4 全片流式结构统计 + 硬断言。
    path 给出时读本地分片（不下载），否则走 Release asset。
    """
    if a is not None and not name.endswith('.zst'):
        die(f'structure mode only supports .zst shards, got {name}', RC_ARG)

    if path is not None:
        lines = stream_lines_local(path)
    else:
        # 先字节级复核 sha（避免拿坏字节做结构结论）
        sha, n = digest_and_bytes(a)
        if n != a['size'] or ((a.get('digest') or '').split(':')[-1] and
                              sha != (a.get('digest') or '').split(':')[-1]):
            die(f'{name} shard sha/size mismatch before structure scan')
        lines = stream_lines(a)

    rep = structure_stats(lines)
    rep['mode'] = 'structure'
    rep['asset'] = name
    rep['release'] = DST_TAG
    print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    if not rep['ok']:
        for m in rep['fail'][:10]:
            print(f'[FAIL] {m}')
        return RC_FAIL
    print('STRUCTURE_VERIFIED')
    return RC_OK


def mode_sample(name, a=None, path=None):
    """LEVEL3 抽样恢复：字节级 sha 复核 + 首条记录完整解析（不截断）"""
    if path is not None:
        with open(path, 'rb') as f:
            data = f.read()
        sha = hashlib.sha256(data).hexdigest()
        out = {'mode': 'sample', 'asset': name, 'release': DST_TAG,
               'actual_size': len(data), 'actual_sha256': sha}
        import io
        import zstandard as zstd
        dctx = zstd.ZstdDecompressor()
        try:
            dec = dctx.decompress(data)
            first = dec.split(b'\n', 1)[0]
        except Exception:
            # 超大流式
            first = b''
            buf = b''
            with dctx.stream_reader(io.BytesIO(data), read_across_frames=True) as rd:
                while b'\n' not in buf:
                    c = rd.read(1 << 20)
                    if not c:
                        break
                    buf += c
                first = buf.split(b'\n', 1)[0]
        rec = json.loads(first)
    else:
        out = {'mode': 'sample', 'asset': name, 'release': DST_TAG,
               'api_size': a['size'], 'api_sha256': (a.get('digest') or '').split(':')[-1]}
        if not name.endswith('.zst'):
            out.update(verify_text_asset(a, name))
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return RC_OK
        sha, n = digest_and_bytes(a)
        out['actual_size'] = n
        out['actual_sha256'] = sha
        if n != a['size']:
            die(f'{name} size mismatch actual={n} expected={a["size"]}')
        if out['api_sha256'] and sha != out['api_sha256']:
            die(f'{name} sha256 mismatch actual={sha} expected={out["api_sha256"]}')
        samples = []
        for i, line in enumerate(stream_lines(a)):
            if i >= 3:
                break
            try:
                samples.append(json.loads(line))
            except Exception as e:
                die(f'{name} JSON parse failed: {e}')
        rec = samples[0]

    probe = detect_schema(rec)
    out['schema'] = probe
    if not probe['key_field']:
        die(f'{name} cannot determine chart key field from record keys')
    if probe['step_shape'] not in ('c', 'raw.c'):
        die(f"{name} cannot determine step body field (step_shape={probe['step_shape']})")
    rep = validate_chart(rec, probe)
    out['first_chart'] = rep
    out['first_chart_segments'] = chart_segments(rec, probe)
    if not rep['ok']:
        out['fail'] = rep['fail']
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
        print('SAMPLE_RESTORE_FAIL')
        return RC_FAIL
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print('SAMPLE_RESTORE_PASS (抽样，不代表全量)')
    return RC_OK


def verify_text_asset(a, name):
    data = fetch_stream(a).content
    sha = hashlib.sha256(data).hexdigest()
    out = {'asset': name, 'size_actual': len(data), 'size_expected': a['size'],
           'sha256_actual': sha, 'sha256_expected': (a.get('digest') or '').split(':')[-1]}
    if len(data) != a['size']:
        die(f'{name} size mismatch actual={len(data)} expected={a["size"]}')
    if out['sha256_expected'] and sha != out['sha256_expected']:
        die(f'{name} sha256 mismatch')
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


def run_local(mode, path, expect):
    """本地模式：不联网，不起轮询 API。供测试与本地抽样使用。"""
    if not os.path.isfile(path):
        die(f'file not found: {path}', RC_ARG)
    global EXPECT_CHARTS, EXPECT_SEGMENTS
    if expect is not None:
        EXPECT_CHARTS = expect
    if mode == 'structure':
        return mode_structure(os.path.basename(path), None, path=path)
    if mode == 'sample':
        return mode_sample(os.path.basename(path), None, path=path)
    die(f'invalid MODE={mode!r}', RC_ARG)


def main():
    mode = os.environ.get('MODE') or (sys.argv[1] if len(sys.argv) > 1 else '')
    name = os.environ.get('ASSET') or (sys.argv[2] if len(sys.argv) > 2 else '')
    path = os.environ.get('FILE') or ''
    expect_raw = os.environ.get('EXPECT_CHARTS') or ''

    if mode not in ('sample', 'structure'):
        die(f'invalid MODE={mode!r}', RC_ARG)

    if path:
        # 本地文件模式（无需 token / 不联网）
        exp = None
        if expect_raw:
            if not expect_raw.isdigit():
                die(f'invalid EXPECT_CHARTS={expect_raw!r}', RC_ARG)
            exp = int(expect_raw)
        sys.exit(run_local(mode, path, exp))

    if not name or not re.fullmatch(r'[A-Za-z0-9._-]{1,120}', name):
        die(f'invalid ASSET={name!r}', RC_ARG)
    if requests is None:
        die('requests not installed and no --file/--path given', RC_ARG)

    rel = dst_release()
    assets = dst_assets(rel['id'])
    print(f'[INFO] release id={rel["id"]} assets={len(assets)}')
    idx = {a['name']: a for a in assets}
    if name not in idx:
        print(f'[MISSING] {name} not present in {DST_REPO}:{DST_TAG}')
        sys.exit(RC_ARG)
    a = idx[name]

    rc = mode_sample(name, a) if mode == 'sample' else mode_structure(name, a)
    sys.exit(rc)


if __name__ == '__main__':
    main()
