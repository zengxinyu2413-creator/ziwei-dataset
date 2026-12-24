#!/usr/bin/env python3
"""4E.2 全量分片结构校验：按真实清单断言 8640 唯一键 / 每盘 1729 段。

复用 restore_verify.py 的 schema 探测与逐盘校验（不重写规则）：
  - detect_schema / validate_chart / chart_segments / stream_lines_local
  - 常量 EXPECT_CHARTS=8640, NATAL_DIMS=13, DAXIAN_STEPS=12,
    LIUNIAN_YEARS=120, TOPICS_PER_STEP=13, SEG_PER_CHART=1729

同时核对派生 pack 索引：
  - 每包首帧偏移必须为 0（多包合法，不用 pilot 的 1/99）
  - 偏移无重叠、不越界、键唯一
"""
import argparse
import hashlib
import re
from pathlib import Path
import zstandard as zstd
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import restore_verify as rv  # noqa: E402

RC_OK, RC_FAIL = 0, 1


def index_path_for(pack_dir, source_asset):
    stem = source_asset.split('.')[0]
    return os.path.join(pack_dir, 'query_index_%s.jsonl' % stem)


def check_index(idx_path, pack_dir, bindings=None):
    rows = []
    with open(idx_path, 'r', encoding='utf-8') as f:
        for ln, line in enumerate(f, 1):
            line = line.rstrip('\n')
            if not line:
                raise ValueError('empty index line %d' % ln)
            rows.append(json.loads(line))
    if not rows:
        raise ValueError('empty index')
    keys = [r['chart_key'] for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError('duplicate chart_key in index')
    packs = sorted({r['pack_name'] for r in rows})
    if set(packs) != {p.name for p in Path(pack_dir).glob('*.pack')}:
        raise ValueError('unindexed or missing pack')
    sizes = {}
    for p in packs:
        if not isinstance(p, str) or os.path.basename(p) != p or not p.endswith('.pack'):
            raise ValueError('invalid pack name')
        fp = os.path.join(pack_dir, p)
        if not os.path.exists(fp):
            raise ValueError('pack missing: %s' % p)
        sizes[p] = os.path.getsize(fp)
        if not 0 < sizes[p] < 2**31:
            raise ValueError('invalid pack size')
    by_pack = {}
    for r in rows:
        by_pack.setdefault(r['pack_name'], []).append(r)
    first_ok = True
    for p, rs in by_pack.items():
        rs.sort(key=lambda x: x['offset'])
        if rs[0]['offset'] != 0:
            first_ok = False
            raise ValueError('pack %s first frame offset %d != 0' % (p, rs[0]['offset']))
        prev_end = 0
        for x in rs:
            if (type(x['offset']) is not int or type(x['compressed_length']) is not int
                    or x['compressed_length'] <= 0 or x['offset'] != prev_end):
                raise ValueError('overlapping offsets in %s' % p)
            if x['offset'] + x['compressed_length'] > sizes[p]:
                raise ValueError('frame out of pack bounds in %s' % p)
            prev_end = x['offset'] + x['compressed_length']
        if prev_end != sizes[p]:
            raise ValueError('unindexed pack tail')
        if bindings is not None:
            with open(os.path.join(pack_dir, p), 'rb') as f:
                for row in rs:
                    frame = f.read(row['compressed_length'])
                    if hashlib.sha256(frame).hexdigest() != row['compressed_sha256']:
                        raise ValueError('compressed digest mismatch')
                    raw = zstd.ZstdDecompressor().decompress(frame, allow_extra_data=False)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest != row['record_sha256'] or len(raw) != row['uncompressed_length']:
                        raise ValueError('record digest or length mismatch')
                    bindings[row['chart_key']] = (digest, row['source_asset'], row['source_sha256'])
    return {'rows': len(rows), 'unique_keys': len(set(keys)), 'packs': packs,
            'pack_bytes': sizes, 'first_frame_zero_offset_ok': first_ok,
            'total_compressed_bytes': sum(r['compressed_length'] for r in rows)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--asset', required=True)
    ap.add_argument('--shard', required=True)
    ap.add_argument('--pack-dir', required=True)
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    try:
        manifest = json.loads((Path(HERE)/'state/final-edition.json').read_text())['assets']
        if not re.fullmatch('[0-5][0-9]', a.shard) or [name for name in manifest if
                re.fullmatch(f'jiazi-{a.shard}-[a-z]+[.]jsonl[.]zst', name)] != [a.asset] or manifest[a.asset]['filename'] != a.asset:
            raise ValueError('asset/shard mismatch')
        idx = index_path_for(a.pack_dir, a.asset)
        bindings = {}
        idxr = check_index(idx, a.pack_dir, bindings)
        with open(a.src, 'rb') as f:
            source_digest = hashlib.file_digest(f, 'sha256').hexdigest()

        # 逐条流式校验命盘结构（读本地已校验原始分片，到 EOF）
        it = rv.stream_lines_local(a.src)
        probe = None
        n = 0
        segs = 0
        keys = set()
        empties = 0
        for line_no, line in enumerate(it, 1):
            try:
                rec = json.loads(line)
            except Exception as e:
                raise ValueError(f'BAD_RECORD at {line_no}: {type(e).__name__}')
            if not isinstance(rec, dict):
                raise ValueError(f'BAD_RECORD at {line_no}')
            if probe is None:
                probe = rv.detect_schema(rec)
            rep = rv.validate_chart(rec, probe)
            if not isinstance(rep, dict) or rep.get('ok') is not True:
                raise ValueError(f'INVALID_CHART at {line_no}: '
                                 f'{(rep or {}).get("fail")}')
            key = rep['key']
            if not isinstance(key, str) or not key or key in keys:
                raise ValueError(f'BAD_KEY at {line_no}')
            keys.add(key)
            if bindings.pop(key, None) != (hashlib.sha256(line).hexdigest(), a.asset, source_digest):
                raise ValueError('source/index binding mismatch')
            segments = rv.chart_segments(rec, probe)
            if segments != rv.SEG_PER_CHART:
                raise ValueError(f'BAD_SEGMENTS at {line_no}: {segments}')
            segs += segments
            n += 1
        if n != rv.EXPECT_CHARTS:
            raise ValueError('chart count %d != %d' % (n, rv.EXPECT_CHARTS))
        if segs != rv.EXPECT_SEGMENTS:
            raise ValueError('segments %d != %d' % (segs, rv.EXPECT_SEGMENTS))
        if len(keys) != rv.EXPECT_CHARTS:
            raise ValueError('unique keys %d != %d' % (len(keys), rv.EXPECT_CHARTS))
        out = {
            'asset': a.asset, 'shard': a.shard,
            'charts': n, 'unique_keys': len(keys),
            'segments': segs,
            'target_charts': rv.EXPECT_CHARTS,
            'target_segments': rv.EXPECT_SEGMENTS,
            'segments_per_chart': rv.SEG_PER_CHART,
            'structure_ok': True,
            'index': idxr,
            'index_unique_keys_match': not bindings and idxr['unique_keys'] == n,
        }
        if not out['index_unique_keys_match']:
            raise ValueError('index keys %d != charts %d' % (idxr['unique_keys'], n))
        json.dump(out, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('FULL_SHARD_STRUCTURE_OK charts=%d segments=%d packs=%d'
              % (n, segs, len(idxr['packs'])))
        return RC_OK
    except Exception as e:
        print('FULL_SHARD_STRUCTURE_FAIL: %s' % e, file=sys.stderr)
        return RC_FAIL


if __name__ == '__main__':
    sys.exit(main())
