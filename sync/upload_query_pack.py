#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""upload_query_pack.py — 把 pilot pack + 索引上传为**新的** Release tag（不覆盖原始层）。

安全约束：
  - 目标 tag 不得等于 final-edition-original（防止覆盖原始层）。
  - 只上传 pack + 索引 + summary（小文件），不上传原始分片。
"""
import argparse
import json
import os
import subprocess
import sys

FORBIDDEN_TAGS = {'final-edition-original'}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', required=True)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--pack-dir', required=True)
    ap.add_argument('--title', default='')
    args = ap.parse_args(argv)

    if args.tag in FORBIDDEN_TAGS:
        raise SystemExit(f'refusing to upload derived pack over original layer tag: {args.tag}')

    files = []
    for name in os.listdir(args.pack_dir):
        p = os.path.join(args.pack_dir, name)
        if os.path.isfile(p) and (name.endswith('.pack') or name.startswith('query_index_')
                                  or name.startswith('summary_')):
            files.append(p)
    if not files:
        raise SystemExit(f'no pack/index files found in {args.pack_dir}')

    # 创建（或复用）release
    subprocess.run(['gh', 'release', 'view', args.tag, '--repo', args.repo],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    subprocess.run(['gh', 'release', 'create', args.tag, '--repo', args.repo,
                    '--title', args.title or f'query pilot {args.tag}',
                    '--notes', 'Derived query pack (independent zstd frames). Pilot only. '
                               'Not the original data layer.'],
                   check=False)
    for p in files:
        subprocess.run(['gh', 'release', 'upload', args.tag, p, '--repo', args.repo,
                        '--clobber'], check=True)
    print(json.dumps({'uploaded': [os.path.basename(x) for x in files], 'tag': args.tag},
                     ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
