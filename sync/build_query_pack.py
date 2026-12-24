#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_query_pack.py — B 线派生查询层构建（pilot：只处理 00 分片）

做什么
------
  流式读入一片原始分片（.jsonl.zst，例如 jiazi-00-jiazi.jsonl.zst，约 640MB），
  每行 = 一张命盘的一条 JSON 记录。对**每盘**：
    1) record_bytes = 原始行字节（去掉行尾 \\n）
    2) 独立压缩成 zstd 帧（ZstdCompressor().compress，未知长度单帧）
    3) 顺序写入「查询包」(pack) —— 一个文件，按盘顺序拼接的独立帧
  同时产出索引（JSONL，一盘一行）和水印 summary.json。

为什么是「独立帧」而不是「整个文件一个长帧」的未压缩偏移
-----------------------------------------------------------
  独立帧在 pack 里有**压缩字节偏移**（offset + compressed_length）。
  HTTP Range 读到这段字节 = 一个完整 zstd 帧，解压即得该盘原始记录。
  这是合法的按帧随机读（不是被禁止的「对单长帧用未压缩偏移」）。

关键字段（索引每条）
--------------------
  chart_key, source_version, source_asset, source_sha256, pack_name,
  offset, compressed_length, compressed_sha256, uncompressed_length,
  record_sha256, schema_version, index_version

硬约束
------
  - 不改 .zst 原始附件，只读。
  - 派生层是独立版本：pack 名 / 索引名带 pilot 版本前缀，不覆盖 final-edition-original。
  - 所有大文件读写都在 runner 临时目录内（默认 RUNNER_TEMP），不落到个人电脑。
  - 可分片（--resume）：若已存在检查点则跳过已完成部分；本脚本幂等可重入。

用法
----
  python3 sync/build_query_pack.py \
      --src /path/on/runner/jiazi-00-jiazi.jsonl.zst \
      --pack-dir /path/on/runner/out \
      --pack-name jiazi-00-jiazi.query.v1.pack \
      --source-version final-edition-original \
      --source-asset jiazi-00-jiazi.jsonl.zst \
      --source-sha256 e6d4fd22... \
      --schema-version fe-schema-v1 --index-version qidx-v1
"""
import argparse
import hashlib
import json
import os
import sys
import time

import zstandard as zstd

SCHEMA_VERSION = 'fe-schema-v1'
INDEX_VERSION = 'qidx-v1'
INDEX_JSON_LINES = 'query_index.jsonl'
SUMMARY_JSON = 'summary.json'
FORMAT_VERSION = 'b-pack-v1'

# 索引字段（顺序固定，便于 diff）
INDEX_FIELDS = [
    'chart_key', 'source_version', 'source_asset', 'source_sha256', 'pack_name',
    'offset', 'compressed_length', 'compressed_sha256', 'uncompressed_length',
    'record_sha256', 'schema_version', 'index_version',
]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# chart_key 提取顺序（由 fe_schema_probe.py 云端探测后确认；此处按优先级兜底）
CHART_KEY_TOP = ('chart_key', 'chartKey', 'key', 'k')
CHART_KEY_NESTED = ('meta', 'chart', 'header', 'info')


def extract_chart_key(record):
    """按优先级从一条记录提取 chart_key 字符串。找不到返回 None。"""
    for k in CHART_KEY_TOP:
        v = record.get(k)
        if isinstance(v, str) and v:
            return v
    for container in CHART_KEY_NESTED:
        sub = record.get(container)
        if isinstance(sub, dict):
            for kk in CHART_KEY_TOP:
                v = sub.get(kk)
                if isinstance(v, str) and v:
                    return v
    return None


def iter_lines_from_zst(path):
    """流式逐行读 .jsonl.zst（不会把整片读进内存）。

    用 stream_reader 处理未知 content size 的多帧文件。
    """
    f = open(path, 'rb')
    dctx = zstd.ZstdDecompressor()
    reader = dctx.stream_reader(f)
    buf = bytearray()
    try:
        while True:
            chunk = reader.read(1 << 20)
            if not chunk:
                break
            buf.extend(chunk)
            while True:
                idx = buf.find(b'\n')
                if idx < 0:
                    break
                line = bytes(buf[:idx])
                del buf[:idx + 1]
                if line.strip():
                    yield line
    finally:
        try:
            reader.close()
        except Exception:
            pass
        f.close()


def pack_name_for(source_asset, query_version='v1'):
    """pack 名由 source_asset 的 stem 推导：<stem>.query.<ver>.pack。

    例：jiazi-00-jiazi.jsonl.zst -> jiazi-00-jiazi.query.v1.pack
    这正是 pilot 约定，也让客户端/bench 能从 index 条目里的 pack_name 自洽。
    """
    stem = source_asset.split('.')[0]
    return f'{stem}.query.{query_version}.pack'


def index_filename_for(source_asset):
    """索引文件名由 source_asset 的 stem 决定，便于客户端按索引发现 pack。"""
    stem = source_asset.split('.')[0]
    return f'query_index_{stem}.jsonl'


def summary_filename_for(source_asset):
    stem = source_asset.split('.')[0]
    return f'summary_{stem}.json'


def build(src, pack_dir, pack_name, source_version, source_asset,
          schema_version=SCHEMA_VERSION, index_version=INDEX_VERSION,
          limit=None, resume=False):
    os.makedirs(pack_dir, exist_ok=True)
    pack_path = os.path.join(pack_dir, pack_name)
    idx_path = os.path.join(pack_dir, index_filename_for(source_asset))
    summary_path = os.path.join(pack_dir, summary_filename_for(source_asset))

    # resume：已有 pack 和索引则不重做（幂等）
    if resume and os.path.exists(pack_path) and os.path.exists(idx_path):
        log(f'[resume] pack exists, skip: {pack_path}')
        return load_summary(summary_path)

    log(f'[compute] source_sha256 for {src} ...')
    source_sha256 = sha256_file(src) if os.path.exists(src) else ''
    log(f'[compute] source_sha256={source_sha256}')

    cctx = zstd.ZstdCompressor(level=3)

    offset = 0                        # 压缩字节偏移（pack 内）
    n_records = 0
    n_total_uncompressed = 0
    seen_keys = set()                 # 本 build 内的 chart_key 去重
    t0 = time.time()
    last_log = t0

    with open(pack_path, 'wb') as pack, open(idx_path, 'w', encoding='utf-8') as idxf:
        for raw_line in iter_lines_from_zst(src):
            if limit is not None and n_records >= limit:
                break
            try:
                rec = json.loads(raw_line.decode('utf-8'))
            except Exception as e:
                raise RuntimeError(f'line {n_records} json parse failed: {e}')
            chart_key = extract_chart_key(rec)
            if not chart_key:
                raise RuntimeError(f'line {n_records} has no chart_key; '
                                   f'top keys={sorted(rec.keys())[:12]} '
                                   f'(run fe_schema_probe.py on an older copy first)')

            # 独立 zstd 帧
            frame = cctx.compress(raw_line)
            frame_len = len(frame)

            if chart_key in seen_keys:
                raise RuntimeError(f'duplicate chart_key at row {n_records}')
            seen_keys.add(chart_key)

            pack.write(frame)

            entry = {
                'chart_key': chart_key,
                'source_version': source_version,
                'source_asset': source_asset,
                'source_sha256': source_sha256,
                'pack_name': pack_name,
                'offset': offset,
                'compressed_length': frame_len,
                'compressed_sha256': sha256_bytes(frame),
                'uncompressed_length': len(raw_line),
                'record_sha256': sha256_bytes(raw_line),
                'schema_version': schema_version,
                'index_version': index_version,
            }
            idxf.write(json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n')

            offset += frame_len
            n_records += 1
            n_total_uncompressed += len(raw_line)

            now = time.time()
            if now - last_log > 20:
                log(f'[build] records={n_records} pack_bytes={offset} '
                    f'elapsed={now - t0:.1f}s')
                last_log = now

    pack_sha256 = sha256_file(pack_path)
    elapsed = time.time() - t0
    summary = {
        'format_version': FORMAT_VERSION,
        'pack_name': pack_name,
        'pack_path': pack_path,
        'pack_sha256': pack_sha256,
        'pack_bytes': offset,
        'index_name': os.path.basename(idx_path),
        'index_sha256': sha256_file(idx_path),
        'index_bytes': os.path.getsize(idx_path),
        'records': n_records,
        'total_uncompressed_bytes': n_total_uncompressed,
        'source_version': source_version,
        'source_asset': source_asset,
        'source_sha256': source_sha256,
        'schema_version': schema_version,
        'index_version': index_version,
        'elapsed_sec': round(elapsed, 2),
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    return summary


def load_summary(summary_path):
    if os.path.exists(summary_path):
        with open(summary_path, encoding='utf-8') as f:
            return json.load(f)
    return {}


def main(argv=None):
    ap = argparse.ArgumentParser(description='build_query_pack: 构建派生查询层（独立帧 pack + 索引）')
    ap.add_argument('--src', required=True, help='原始分片路径（runner 内）')
    ap.add_argument('--pack-dir', required=True, help='输出目录（runner 临时目录）')
    ap.add_argument('--pack-name', default='jiazi-00-jiazi.query.v1.pack', help='pack 文件名')
    ap.add_argument('--source-version', default='final-edition-original')
    ap.add_argument('--source-asset', default='jiazi-00-jiazi.jsonl.zst')
    ap.add_argument('--schema-version', default=SCHEMA_VERSION)
    ap.add_argument('--index-version', default=INDEX_VERSION)
    ap.add_argument('--limit', type=int, default=None, help='只处理前 N 盘（pilot 可缩小验证）')
    ap.add_argument('--resume', action='store_true')
    args = ap.parse_args(argv)

    if args.limit is not None and args.limit <= 0:
        args.limit = None

    summary = build(
        src=args.src, pack_dir=args.pack_dir, pack_name=args.pack_name,
        source_version=args.source_version, source_asset=args.source_asset,
        schema_version=args.schema_version, index_version=args.index_version,
        limit=args.limit, resume=args.resume,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
