#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_probe_plan.py — 读取 fe_schema_probe 输出，判定是否可以继续构建。

- chart_key 字段名必须已知（否则 build_query_pack 会报 no chart_key）。
- 每盘段数必须 > 0（说明结构被识别到了）。
失败以非零退出，并打印明确原因（不静默继续）。
"""
import json
import sys


def main(argv):
    if len(argv) != 2:
        print('usage: check_probe_plan.py <probe.json>', file=sys.stderr)
        return 2
    d = json.load(open(argv[1], encoding='utf-8'))
    a = d.get('analysis', {})
    if a.get('error'):
        print('PROBE_ERROR:', a['error'])
        return 3
    ck = a.get('chart_key', {})
    if not ck.get('path'):
        print('CHART_KEY_UNKNOWN: probe found no chart_key field; see', argv[1])
        print('top_keys_union:', a.get('top_keys_union'))
        return 2
    seg = a.get('segments_per_record_recursive_dicts', 0)
    if not seg:
        print('NO_SEGMENTS: probe found 0 dict segments; see', argv[1])
        return 2
    print(f"OK chart_key.path={ck['path']!r} segments={seg} "
          f"top_keys={a.get('top_keys_union')}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
