#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_source_sha.py — 校验 runner 内分片 sha256 == 冻结 state 中的 source_sha256。"""
import argparse
import hashlib
import json
import os
import sys


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--asset', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--state', required=True)
    args = ap.parse_args(argv)

    st = json.load(open(args.state, encoding='utf-8'))
    rec = st['assets'].get(args.asset)
    if not rec:
        print('SOURCE_NOT_IN_STATE:', args.asset)
        return 2
    exp = rec.get('source_sha256')
    path = os.path.join(args.dir, args.asset)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    got = h.hexdigest()
    print('expected', exp)
    print('got     ', got)
    if exp != got:
        print('SOURCE_SHA_MISMATCH')
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
