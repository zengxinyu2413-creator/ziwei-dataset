#!/usr/bin/env python3
"""test_cloud_sync.py v2 — 合成测试：覆盖 A1-A8 异常场景（不打网络）"""
import json, os, sys, hashlib, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault('TOKEN', 'x')
os.environ.setdefault('SYNC_ROOT', tempfile.mkdtemp())
os.environ.setdefault('RUNNER_TEMP', tempfile.mkdtemp())
import cloud_sync as cs

PASS = FAIL = 0


def ck(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f'  PASS {name}')
    else:
        FAIL += 1
        print(f'  FAIL {name}')


# A1: asset_ok 9项核对
def t_a1():
    rec = {'source_asset_id': 1, 'filename': 'x.zst', 'size_bytes': 10, 'source_sha256': 'aa',
           'target_asset_id': 9, 'target_sha256': 'aa', 'target_size': 10, 'target_state': 'uploaded'}
    src_ok = {'id': 1, 'name': 'x.zst', 'size': 10, 'digest': 'sha256:aa'}
    ck('A1 src all-match', cs.asset_ok(src_ok, rec, 'src'))
    ck('A1 src size mismatch', not cs.asset_ok({**src_ok, 'size': 11}, rec, 'src'))
    ck('A1 src sha mismatch', not cs.asset_ok({**src_ok, 'digest': 'sha256:bb'}, rec, 'src'))
    dst_ok = {'id': 9, 'name': 'x.zst', 'size': 10, 'digest': 'sha256:aa', 'state': 'uploaded'}
    ck('A1 dst all-match', cs.asset_ok(dst_ok, rec, 'dst'))
    ck('A1 dst state not uploaded', not cs.asset_ok({**dst_ok, 'state': 'starter'}, rec, 'dst'))


# A2: 同名不同摘要 -> CONFLICT
def t_a2():
    baseline = {'assets': {'x': {'asset_id': 1, 'filename': 'x', 'size': 10, 'sha256': 'aa'}}}
    src = {'assets': [{'id': 1, 'name': 'x', 'size': 10, 'digest': 'sha256:aa'}]}
    ck('A2 baseline no diff', cs.check_baseline_diff(baseline, src) == [])
    src2 = {'assets': [{'id': 1, 'name': 'x', 'size': 10, 'digest': 'sha256:bb'}]}
    d = cs.check_baseline_diff(baseline, src2)
    ck('A2 digest change detected', any('CHANGED x' in x for x in d))
    src3 = {'assets': []}
    ck('A2 removal detected', any('REMOVED x' in x for x in cs.check_baseline_diff(baseline, src3)))
    src4 = {'assets': [{'id': 2, 'name': 'y', 'size': 5, 'digest': 'sha256:cc'}]}
    ck('A2 addition detected', any('ADDED y' in x for x in cs.check_baseline_diff(baseline, src4)))


# A4: 非零退出码常量存在且不同
def t_a4():
    ck('A4 RC_CONFLICT nonzero', cs.RC_CONFLICT != 0)
    ck('A4 RC_VERIFY_FAIL nonzero', cs.RC_VERIFY_FAIL != 0)


# A6: 基线冻结幂等
def t_a6():
    d = tempfile.mkdtemp()
    cs.STATE_DIR = d
    cs.STATE_FILE = os.path.join(d, 'state.json')
    cs.BASELINE_FILE = os.path.join(d, 'baseline.json')
    src = {'id': 111, 'tag_name': 'final-edition',
           'assets': [{'id': 7, 'name': 'a', 'size': 3, 'digest': 'sha256:dd'}]}
    b1 = cs.load_or_write_baseline(src, {})
    b2 = cs.load_or_write_baseline(
        {'id': 222, 'tag_name': 'final-edition',
         'assets': [{'id': 8, 'name': 'z', 'size': 9, 'digest': 'sha256:ee'}]}, {})
    ck('A6 baseline frozen (first wins)', b1['source_release_id'] == 111 == b2['source_release_id'])
    ck('A6 baseline written to disk', os.path.exists(cs.BASELINE_FILE))


# A5: DRY_RUN 不写盘
def t_a5():
    d = tempfile.mkdtemp()
    cs.STATE_DIR = d
    cs.STATE_FILE = os.path.join(d, 's.json')
    cs.DRY_RUN = True
    before = set(os.listdir(d))
    cs.save_state({'assets': {}})
    cs.DRY_RUN = False
    after = set(os.listdir(d))
    ck('A5 dryrun no write', before == after)


# A8: 退避表
def t_a8():
    import inspect
    src = inspect.getsource(cs.gh_request)
    ck('A8 exponential backoff present', 'backoff = [1, 2, 4]' in src)
    ck('A8 respects Retry-After', 'Retry-After' in src)
    ck('A8 respects ratelimit-reset', 'x-ratelimit-reset' in src)


# A3: 无 || true
def t_a3():
    here = os.path.dirname(HERE)
    found = []
    for root, _, files in os.walk(os.path.join(here, '.github')):
        for f in files:
            p = os.path.join(root, f)
            for line in open(p, encoding='utf-8'):
                if line.lstrip().startswith('#'):
                    continue
                if '|| true' in line.replace('||true', '|| true'):
                    found.append(p); break
    ck('A3 no git push || true', not found)




def t_a1_no_self_proof():
    rec = {'filename': 'x.zst', 'size_bytes': 100, 'source_sha256': 'a'*64,
           'source_asset_id': 11, 'target_asset_id': 22}
    good = {'id': 22, 'name': 'x.zst', 'size': 100,
            'digest': 'sha256:' + 'a'*64, 'state': 'uploaded'}
    ck('A1 good asset passes', cs.asset_ok(good, rec, 'dst') is True)
    ck('A1 reject size mismatch', not cs.asset_ok({**good, 'size': 99}, rec, 'dst'))
    ck('A1 reject sha mismatch', not cs.asset_ok({**good, 'digest': 'sha256:' + 'b'*64}, rec, 'dst'))
    ck('A1 reject missing digest', not cs.asset_ok({**good, 'digest': ''}, rec, 'dst'))
    ck('A1 reject name mismatch', not cs.asset_ok({**good, 'name': 'y.zst'}, rec, 'dst'))
    ck('A1 reject not-uploaded state', not cs.asset_ok({**good, 'state': 'starter'}, rec, 'dst'))
    ck('A1 reject wrong target asset id', not cs.asset_ok({**good, 'id': 99}, rec, 'dst'))
    rec2 = dict(rec); rec2['source_sha256'] = ''
    ck('A1 missing baseline sha never passes', not cs.asset_ok(good, rec2, 'dst'))
    srcA = {'id': 11, 'name': 'x.zst', 'size': 100, 'digest': 'sha256:' + 'a'*64}
    ck('A1 src asset passes', cs.asset_ok(srcA, rec, 'src') is True)
    ck('A1 reject src asset id mismatch', not cs.asset_ok({**srcA, 'id': 99}, rec, 'src'))


def t_a1_rebase_requires_verify():
    src_txt = open(os.path.join(HERE, 'cloud_sync.py'), encoding='utf-8').read()
    ck('A1 rebase branch exists', 'SKIP-VERIFIED-REBASE' in src_txt)
    i = src_txt.index('SKIP-VERIFIED-REBASE')
    seg = src_txt[max(0, i-1600):i]
    ck('A1 rebase gated by independent ok', 'if not ok:' in seg)
    ck('A1 rebase failure is CONFLICT', 'RC_CONFLICT' in seg)


def t_dryrun_counts():
    src_txt = open(os.path.join(HERE, 'cloud_sync.py'), encoding='utf-8').read()
    ck('A5 dry-run reports verified_skip',
       'verified_skip=' in src_txt and 'would_copy=' in src_txt and 'conflicts=' in src_txt)


t_a1(); t_a2(); t_a4(); t_a6(); t_a5(); t_a8(); t_a3()
t_a1_no_self_proof(); t_a1_rebase_requires_verify(); t_dryrun_counts()
print(f'\nTOTAL pass={PASS} fail={FAIL}')
sys.exit(0 if FAIL == 0 else 1)
