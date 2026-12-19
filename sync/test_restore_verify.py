#!/usr/bin/env python3
"""
test_restore_verify.py — 合成测试（不打网络、不下载、不写 /data）

构造 8640 盘 × 1729 段（本命13 + 大限12×13 + 流年120×13）的合成 JSONL+zstd，
验证：
  * 正例：结构断言通过（退出码 0）
  * 反例：缺一段 / 重键 / 空正文 / 只有元数据没有 c / 主题数不足 / 段数不符
          → 必须非零退出（RC_FAIL=3）且不能伪装通过
  * wrapper 兼容：sections["natal.x"] / daxian[i].raw.c / liunian[i].raw.c
  * v2 缺陷回归：age/palace/dxStep/taisuiSihua 等元数据不得被计成正文
  * 参数校验：非法 MODE/ASSET → RC_ARG=2

用法： python3 sync/test_restore_verify.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import restore_verify as rv

RC_OK, RC_ARG, RC_FAIL = 0, 2, 3
PASS = FAIL = 0


def ck(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  PASS {name}')
    else:
        FAIL += 1
        print(f'  FAIL {name}')


# --------------------------------------------------------------------------
# 合成数据
# --------------------------------------------------------------------------
TOPICS = ['overview', 'personality', 'love', 'career', 'wealth', 'health',
          'family', 'children', 'move', 'friends', 'home', 'spirit', 'parents']


def _c_obj(base):
    return {t: f'{base}:{t} 正文 paras 长短不一 {t*3}' for t in TOPICS}


def chart_key(idx):
    """合成命盘键：模拟真实 jiazi 分片键（唯一，8640 个都不一样）"""
    jz = idx % 60                      # 甲子索引 00-59
    return (f'{jz:02d}-{idx % 100:02d}-{idx % 12:02d}-'
            f'{(idx // 60) % 12:02d}-{"male" if idx % 2 else "female"}-{idx:05d}')


def synth_chart(idx, wrapper=False, mutate=None):
    """一盘：13 本命 + 12 大限(每步13) + 120 流年(每年13)"""
    k = chart_key(idx)
    natal = {t: f'natal-{idx}-{t} 正文内容' for t in TOPICS}
    daxian = []
    for s in range(12):
        body = _c_obj(f'dx{idx}-{s}')
        daxian.append({
            'step': s,
            'age': [6 + s * 10, 15 + s * 10],
            'b': (idx + s) % 12,
            'palace': f'命宫{s}',
            'c': body,
        })
    liunian = []
    for y in range(120):
        body = _c_obj(f'ln{idx}-{y}')
        liunian.append({
            'age': y + 1,
            'b': (idx + y) % 12,
            'palace': f'流年{y}',
            'dxStep': (y // 10) - 1,
            'taisuiBranch': y % 12,
            'taisuiBranchName': f'子{y % 12}',
            'taisuiPalace': f'宫{y % 12}',
            'taisuiStem': y % 10,
            'taisuiStemName': f'干{y % 10}',
            'taisuiSihua': ['禄', '权', '科', '忌'],
            'c': body,
        })
    rec = {
        'k': k, 'engine': 'ouranic-v3.2', 'jz': 0, 'jzName': '甲子',
        'lm': 1, 'ld': 1, 'h': 0, 'g': 'male', 'refSolar': '1984-02-02',
        'wxj': '火六局', 'mingBranch': 2, 'shenBranch': 2, 'ms': None,
        'natal': natal, 'daxian': daxian, 'liunian': liunian,
        'flow12': [{'b': i, 'branch': i, 'palace': f'p{i}', 'major': ['紫微']}
                   for i in range(12)],
    }
    if wrapper:
        # queries 形态：sections["natal.xxx"] + daxian[i].raw.c + liunian[i].raw.c
        sec = {f'natal.{t}': {'chars': len(v), 'text': v} for t, v in natal.items()}
        rec = {
            'k': k,
            'sections': sec,
            'daxian': [{'index': i, 'age': d['age'], 'raw': d} for i, d in enumerate(daxian)],
            'liunian': [{'index': i, 'age': d['age'], 'raw': d} for i, d in enumerate(liunian)],
        }
    if mutate:
        mutate(rec)
    return rec


def mutate_missing_segment(rec):
    """少一段：liunian[57].c.career 缺键（该年只剩 12 个真实主题）。
    注意：'palace' 属于 META_KEYS（宫位名），删它不算缺段——
    旧测试删的是 palace，所以缺段检测看起来失效，实为测试本身写错。"""
    rec['liunian'][57]['c'].pop('career', None)


def mutate_empty_body(rec):
    """空正文：daxian[3].c.overview = '   '（只有空白）"""
    rec['daxian'][3]['c']['overview'] = '   \n  '


def mutate_dup_key(rec):
    """重键：把 k 改成与另一盘相同的值"""
    rec['k'] = chart_key(0)


def mutate_meta_only(rec):
    """只有元数据没有 c：某一步整个 c 被删掉，只剩 age/palace"""
    rec['daxian'][5].pop('c', None)


def mutate_natal_short(rec):
    """本命主题不足 13"""
    rec['natal'].pop('parents', None)


def mutate_numeric_body(rec):
    """用数字冒充正文（v2 的 norm() 会当成 True）"""
    rec['daxian'][0]['c']['wealth'] = 12345


def mutate_missing_step(rec):
    """大限只有 11 步（少一整步）"""
    rec['daxian'] = rec['daxian'][:11]


def mutate_missing_year(rec):
    """流年只有 119 年"""
    rec['liunian'] = rec['liunian'][:119]


def mutate_empty_step_age(rec):
    """age 元数据被塞满但仍无 c（防止 age 被当正文）"""
    rec['daxian'][2]['age'] = [1] * 100
    rec['daxian'][2].pop('c', None)


def build_fixture(tmpdir, n_charts=8640, wrapper=False, mutate=None,
                  per_chart_mutate_at=None):
    """写出一个合成分片 jiazi-00-jiazi.jsonl.zst，返回路径"""
    import zstandard as zstd
    path = os.path.join(tmpdir, 'jiazi-00-jiazi.jsonl.zst')
    cctx = zstd.ZstdCompressor(level=1)
    with open(path, 'wb') as f:
        with cctx.stream_writer(f, closefd=False) as w:
            for i in range(n_charts):
                m = mutate if (mutate and (per_chart_mutate_at is None or i == per_chart_mutate_at)) else None
                rec = synth_chart(i, wrapper=wrapper, mutate=m)
                w.write(json.dumps(rec, ensure_ascii=False).encode('utf-8'))
                w.write(b'\n')
    return path


def run_script(mode, path, expect=8640):
    env = dict(os.environ)
    env.update({'MODE': mode, 'FILE': path, 'EXPECT_CHARTS': str(expect)})
    env.pop('TOKEN', None)
    p = subprocess.run([sys.executable, os.path.join(HERE, 'restore_verify.py')],
                       env=env, capture_output=True, text=True, timeout=3600)
    return p.returncode, p.stdout + p.stderr


def write_fixture(path, charts):
    """把 list[dict] 写成一条 zst 分片（streaming，level=1 求快）"""
    import zstandard as zstd
    cctx = zstd.ZstdCompressor(level=1)
    with open(path, 'wb') as f:
        with cctx.stream_writer(f, closefd=False) as w:
            for rec in charts:
                w.write(json.dumps(rec, ensure_ascii=False).encode('utf-8'))
                w.write(b'\n')
    return path


# --------------------------------------------------------------------------
# 每类反例只需「一小片」验证判定逻辑（expect_charts 调小 → 每片只要 1 盘即可
# 触发结构断言；正例才跑整片 8640 盘）
# --------------------------------------------------------------------------
NEG_N = 3          # 反例片：3 盘（+1 盘被 mutate）就足以让结构断言失败
NEG_EXPECT = 4


def neg_case(tmp, mutate, label, name_filter=None):
    """构造 NEG_N+1 盘的小片，其中第 0 盘被 mutate；断言必须非零退出。"""
    charts = [synth_chart(i) for i in range(NEG_EXPECT)]
    mutate(charts[0])
    # 重键需要第 1 盘也改成同一个 k
    if mutate is mutate_dup_key:
        charts[1]['k'] = charts[0]['k']
    p = write_fixture(os.path.join(tmp, f'neg_{label}.jsonl.zst'), charts)
    rc, out = run_script('structure', p, expect=NEG_EXPECT)
    ok = rc != RC_OK and rc == RC_FAIL
    ck(f'neg:{label} -> nonzero rc={rc}', ok)
    return out


# --------------------------------------------------------------------------
# 单元测试：norm / count_dims
# --------------------------------------------------------------------------
def t_norm():
    ck('norm empty str False', rv.norm('') is False)
    ck('norm whitespace False', rv.norm('   \n') is False)
    ck('norm text True', rv.norm('正文') is True)
    ck('norm number False', rv.norm(123) is False)
    ck('norm zero False', rv.norm(0) is False)
    ck('norm None False', rv.norm(None) is False)
    ck('norm dict with empty values False', rv.norm({'a': '', 'b': '  '}) is False)
    ck('norm dict all text True', rv.norm({'a': 'x', 'b': 'y'}) is True)
    ck('norm list with text True', rv.norm(['', 'x']) is True)
    ck('norm list empty False', rv.norm(['', ' ']) is False)


def t_count_dims():
    d = {'overview': 'x', 'personality': ' ', 'age': [1, 2], 'palace': '命宫'}
    ck('count_dims ignores meta+empty', rv.count_dims(d) == 1)
    ck('count_dims numeric not text', rv.count_dims({'a': 12345}) == 0)
    ck('count_dims non-dict 0', rv.count_dims(['a', 'b']) == 0)
    ck('count_dims dict-of-dict not text', rv.count_dims({'c': {'a': 'x'}}) == 0)


def t_detect_schema():
    rec = synth_chart(0)
    p = rv.detect_schema(rec)
    ck('detect key_field=k', p['key_field'] == 'k')
    ck('detect natal_key=natal', p['natal_key'] == 'natal')
    ck('detect daxian_key=daxian', p['daxian_key'] == 'daxian')
    ck('detect liunian_key=liunian', p['liunian_key'] == 'liunian')
    ck('detect step_shape=c', p['step_shape'] == 'c')
    ck('detect wrapper none', p['wrapper'] is None)

    w = synth_chart(0, wrapper=True)
    pw = rv.detect_schema(w)
    ck('wrapper key_field=k', pw['key_field'] == 'k')
    ck('wrapper step_shape=raw.c', pw['step_shape'] == 'raw.c')
    ck('wrapper detected', pw['wrapper'] == 'raw')

    # 探测不到：无 key
    p2 = rv.detect_schema({'natal': {}, 'daxian': [], 'liunian': []})
    ck('no key -> None', p2['key_field'] is None)


def t_validate_chart():
    rec = synth_chart(1)
    p = rv.detect_schema(rec)
    r = rv.validate_chart(rec, p)
    ck('validate ok chart', r['ok'] is True)
    ck('validate natal=13', r['natal'] == 13)
    ck('segments per chart=1729', rv.chart_segments(rec, p) == 1729)
    ck('SEG_PER_CHART const=1729', rv.SEG_PER_CHART == 1729)
    ck('EXPECT_SEGMENTS=14938560', rv.EXPECT_SEGMENTS == 14938560)

    # 缺一段
    rec2 = synth_chart(2, mutate=mutate_missing_segment)
    r2 = rv.validate_chart(rec2, rv.detect_schema(rec2))
    ck('missing segment detected', r2['ok'] is False)
    ck('missing segment count 1728', rv.chart_segments(rec2, rv.detect_schema(rec2)) == 1728)

    # 空正文
    rec3 = synth_chart(3, mutate=mutate_empty_body)
    r3 = rv.validate_chart(rec3, rv.detect_schema(rec3))
    ck('empty body detected', r3['ok'] is False)

    # 数字冒充正文
    rec4 = synth_chart(4, mutate=mutate_numeric_body)
    r4 = rv.validate_chart(rec4, rv.detect_schema(rec4))
    ck('numeric body detected', r4['ok'] is False)

    # 只有元数据
    rec5 = synth_chart(5, mutate=mutate_meta_only)
    r5 = rv.validate_chart(rec5, rv.detect_schema(rec5))
    ck('meta-only step detected', r5['ok'] is False)
    ck('meta-only step count drops', rv.chart_segments(rec5, rv.detect_schema(rec5)) == 1729 - 13)

    # 大限 11 步
    rec6 = synth_chart(6, mutate=mutate_missing_step)
    ck('11 steps detected', rv.validate_chart(rec6, rv.detect_schema(rec6))['ok'] is False)
    # 流年 119
    rec7 = synth_chart(7, mutate=mutate_missing_year)
    ck('119 years detected', rv.validate_chart(rec7, rv.detect_schema(rec7))['ok'] is False)
    # 本命 12 主题
    rec8 = synth_chart(8, mutate=mutate_natal_short)
    ck('natal 12 detected', rv.validate_chart(rec8, rv.detect_schema(rec8))['ok'] is False)

    # wrapper 形态
    recw = synth_chart(9, wrapper=True)
    pw = rv.detect_schema(recw)
    ck('wrapper validate ok', rv.validate_chart(recw, pw)['ok'] is True)
    ck('wrapper segments 1729', rv.chart_segments(recw, pw) == 1729)


def t_v2_regression():
    """回归：v2 会把 age/palace/dxStep/taisuiSihua 当成正文。
    这里断言 v3 不会。"""
    rec = synth_chart(0)
    dx = rec['daxian'][0]
    # v2 的 count_dims(dx) 会数到 step/age/b/palace/c 等
    v2_like = sum(1 for v in dx.values() if v not in (None, '', [], {}))
    ck('v2 overcounts daxian step (regression premise)', v2_like > 1)
    body, _ = rv._unwrap_step(dx)
    ck('v3 counts only c topics=13', rv.count_dims(rv._topics_of(body)) == 13)
    ln = rec['liunian'][0]
    body2, _ = rv._unwrap_step(ln)
    ck('v3 liunian counts only c topics=13', rv.count_dims(rv._topics_of(body2)) == 13)
    # 元数据键被排除
    ck('taisuiSihua not counted', 'taisuiSihua' in rv.META_KEYS)
    ck('dxStep not counted', 'dxStep' in rv.META_KEYS)
    ck('palace not counted', 'palace' in rv.META_KEYS)
    ck('age not counted', 'age' in rv.META_KEYS)


def t_arg_validation():
    # 非法 MODE → RC_ARG
    p = subprocess.run([sys.executable, os.path.join(HERE, 'restore_verify.py'),
                        'bogus', 'x.zst'],
                       env={**os.environ, 'TOKEN': ''},
                       capture_output=True, text=True)
    ck(f'invalid MODE -> rc={p.returncode} (want {RC_ARG})', p.returncode == RC_ARG)
    # 本地文件不存在 → RC_ARG
    p2 = subprocess.run([sys.executable, os.path.join(HERE, 'restore_verify.py'),
                         'sample', '/nonexistent/nope.zst'],
                        env={**os.environ, 'TOKEN': ''},
                        capture_output=True, text=True)
    ck(f'missing file -> rc={p2.returncode} (want {RC_ARG})', p2.returncode == RC_ARG)


# --------------------------------------------------------------------------
# 端到端：8640 盘整片
# --------------------------------------------------------------------------
def t_e2e():
    tmp = tempfile.mkdtemp(prefix='rv_test_')
    print(f'[INFO] fixture dir {tmp}')

    # ---- 正例 ----
    path = build_fixture(tmp, n_charts=8640)
    print(f'[INFO] positive fixture size = {os.path.getsize(path)/1e6:.1f} MB (decompressed ~2.6GB)')
    rc, out = run_script('structure', path, expect=8640)
    ck('positive 8640x1729 -> rc=0', rc == RC_OK)
    ck('positive output STRUCTURE_VERIFIED', 'STRUCTURE_VERIFIED' in out)
    ck('positive segments_total=14938560', '"segments_total": 14938560' in out)
    ck('positive unique_keys=8640', '"unique_keys": 8640' in out)
    ck('positive duplicate_keys=0', '"duplicate_keys": 0' in out)
    if rc != RC_OK:
        print(out[-3000:])

    # ---- 反例 1：缺一段（在 index 4321 上删一个主题键）----
    p1 = build_fixture(tmp, n_charts=8640, mutate=mutate_missing_segment,
                       per_chart_mutate_at=4321)
    rc1, out1 = run_script('structure', p1, expect=8640)
    ck('missing one segment -> nonzero', rc1 != RC_OK and rc1 == RC_FAIL)
    ck('missing one segment reports segments mismatch',
       '14938559' in out1 or 'segments_total' in out1)

    # ---- 反例 2：重键 ----
    p2 = build_fixture(tmp, n_charts=8640, mutate=mutate_dup_key,
                       per_chart_mutate_at=100)
    rc2, out2 = run_script('structure', p2, expect=8640)
    ck('duplicate key -> nonzero', rc2 != RC_OK)
    ck('duplicate key reported', 'duplicate_keys=1' in out2 or 'unique_keys' in out2)

    # ---- 反例 3：空正文 ----
    p3 = build_fixture(tmp, n_charts=8640, mutate=mutate_empty_body,
                       per_chart_mutate_at=7)
    rc3, out3 = run_script('structure', p3, expect=8640)
    ck('empty body -> nonzero', rc3 != RC_OK)

    # ---- 反例 4：只有元数据没有 c ----
    p4 = build_fixture(tmp, n_charts=8640, mutate=mutate_meta_only,
                       per_chart_mutate_at=11)
    rc4, out4 = run_script('structure', p4, expect=8640)
    ck('meta-only step -> nonzero', rc4 != RC_OK)

    # ---- 反例 5：大限少一步 ----
    p5 = build_fixture(tmp, n_charts=8640, mutate=mutate_missing_step,
                       per_chart_mutate_at=12)
    rc5, out5 = run_script('structure', p5, expect=8640)
    ck('11 daxian steps -> nonzero', rc5 != RC_OK)

    # ---- 反例 6：流年少一年 ----
    p6 = build_fixture(tmp, n_charts=8640, mutate=mutate_missing_year,
                       per_chart_mutate_at=13)
    rc6, out6 = run_script('structure', p6, expect=8640)
    ck('119 liunian years -> nonzero', rc6 != RC_OK)

    # ---- 反例 7：本命少一个主题 ----
    p7 = build_fixture(tmp, n_charts=8640, mutate=mutate_natal_short,
                       per_chart_mutate_at=14)
    rc7, out7 = run_script('structure', p7, expect=8640)
    ck('12 natal topics -> nonzero', rc7 != RC_OK)

    # ---- 反例 8：数字冒充正文 ----
    p8 = build_fixture(tmp, n_charts=8640, mutate=mutate_numeric_body,
                       per_chart_mutate_at=15)
    rc8, out8 = run_script('structure', p8, expect=8640)
    ck('numeric body -> nonzero', rc8 != RC_OK)

    # ---- wrapper 形态正例 ----
    pw = build_fixture(tmp, n_charts=8640, wrapper=True)
    rcw, outw = run_script('structure', pw, expect=8640)
    ck('wrapper positive -> rc=0', rcw == RC_OK)
    ck('wrapper positive 14938560', '"segments_total": 14938560' in outw)

    # ---- sample 模式（首条记录校验）----
    rcs, outs = run_script('sample', path, expect=8640)
    ck('sample positive -> rc=0', rcs == RC_OK)
    ck('sample says SAMPLE_RESTORE_PASS', 'SAMPLE_RESTORE_PASS' in outs)

    # ---- 盘数不足（8640 期望，给 100 盘）----
    p_small = build_fixture(tmp, n_charts=100)
    rcs2, outs2 = run_script('structure', p_small, expect=8640)
    ck('100 charts != 8640 -> nonzero', rcs2 != RC_OK)

    return tmp


def main():
    print('== unit: norm ==')
    t_norm()
    print('== unit: count_dims ==')
    t_count_dims()
    print('== unit: detect_schema ==')
    t_detect_schema()
    print('== unit: validate_chart ==')
    t_validate_chart()
    print('== unit: v2 regression ==')
    t_v2_regression()
    print('== unit: arg validation ==')
    t_arg_validation()
    print('== e2e: 8640 charts ==')
    t_e2e()

    print(f'\nTOTAL pass={PASS} fail={FAIL}')
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == '__main__':
    main()
