#!/usr/bin/env python3
"""Gate for 4E.2: 4E.1 试点验收记录必须存在且合格。

只读校验本地 state 文件（由受信 commit 带入仓库）。CLI 布尔开关不作放行依据。
"""
import argparse
import json
import sys

REQUIRED_PARTS = ('first', 'repeat')


def _int(v):
    return type(v) is int


def validate(d):
    def need(cond, name):
        if not cond:
            raise ValueError('acceptance gate failed: ' + name)

    need(isinstance(d, dict), 'record is object')
    need(d.get('status') == 'PILOT_VERIFIED', 'status=PILOT_VERIFIED')
    need(_int(d.get('run_id')) and d['run_id'] > 0, 'run_id')
    need(isinstance(d.get('head_sha'), str) and len(d['head_sha']) == 40, 'head_sha')
    need(isinstance(d.get('source_sha256'), str) and len(d['source_sha256']) == 64,
         'source_sha256')
    need(isinstance(d.get('release_tag'), str) and d['release_tag'], 'release_tag')
    need(d.get('transport') == 'github_release_https', 'transport')
    need(d.get('index_unique_keys') == 2000, 'index_unique_keys')
    need(d.get('nonzero_offset_ok') is True, 'nonzero_offset_ok')
    need(d.get('error_count') == 0, 'error_count')
    keys = None
    for ph in REQUIRED_PARTS:
        r = d.get(ph)
        need(isinstance(r, dict), ph + ' is object')
        for k in ('requests', 'unique_keys', 'http_206_count',
                  'source_record_match', 'verified'):
            need(_int(r.get(k)) and r[k] == 100, f'{ph}.{k}')
        for k in ('http_200_count', 'error_count', 'local_frame_hits'):
            need(_int(r.get(k)) and r[k] == 0, f'{ph}.{k}')
        need(_int(r.get('expected_bytes')) and r['expected_bytes'] > 0,
             ph + '.expected_bytes')
        need(r.get('bytes_received') == r.get('expected_bytes'),
             ph + '.bytes_received')
        need(r.get('http_206_count') == 100, ph + ' expected 100 206')
        if 'verified_zero_offset' in r:
            need(r['verified_zero_offset'] == 1, ph + '.verified_zero_offset')
            need(r['verified_positive_offset'] == 99, ph + '.verified_positive_offset')
        for k in ('p50_ms', 'p95_ms'):
            need(k in r, ph + '.' + k)
    need(d['first']['bytes_received'] == d['repeat']['bytes_received'],
         'repeat byte expectation')
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--state', required=True)
    ap.add_argument('--require', action='append', default=[])
    a = ap.parse_args(argv)
    try:
        d = json.load(open(a.state, encoding='utf-8'))
        for f in a.require:
            if f not in d:
                raise ValueError('missing required field ' + f)
        validate(d)
    except Exception as e:
        print('ACCEPTANCE_GATE_FAIL: ' + str(e), file=sys.stderr)
        return 1
    print('ACCEPTANCE_GATE_OK run_id=%s shard_gate=open' % d['run_id'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
