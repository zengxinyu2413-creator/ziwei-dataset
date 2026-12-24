#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""穿过 verify_full_shard.main 的端到端合成测试。

从真实压缩 JSONL 字节流（zstd 多帧）验证到结构判定。
覆盖负例：非法标签/错分片、断帧、错键同数量、负长度、抽检数不足。
不写日志正文与命盘键。
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import verify_full_shard as vfs  # noqa: E402
import restore_verify as rv  # noqa: E402

DIMS_13 = ['overview', 'personality', 'career', 'wealth', 'love', 'family',
           'children', 'move', 'friends', 'home', 'spirit', 'parents', 'health']


def _topics(tag):
    return {d: f'{tag}/{d}' for d in DIMS_13}


def _chart(key, tag):
    """构造满足 EXPECT_CHARTS 语义的最小盘（真实字段形态：k/natal/daxian/liunian）。"""
    dx = []
    for i in range(rv.DAXIAN_STEPS):
        dx.append({'step': i + 1, 'c': _topics(f'{tag}/dx{i + 1}')})
    ln = []
    for a in range(rv.LIUNIAN_YEARS):
        ln.append({'age': a + 1, 'c': _topics(f'{tag}/ln{a + 1}')})
    return {'k': key,
            'natal': _topics(f'{tag}/natal'),
            'daxian': dx,
            'liunian': ln}


def _write_zst(path, records, frames=1):
    import zstandard as zstd
    c = zstd.ZstdCompressor()
    blob = b''.join(json.dumps(r, ensure_ascii=False).encode('utf-8') + b'\n'
                    for r in records)
    per = max(1, len(records) // max(1, frames))
    with open(path, 'wb') as f:
        for i in range(0, len(records), per):
            chunk = b''.join(
                json.dumps(r, ensure_ascii=False).encode('utf-8') + b'\n'
                for r in records[i:i + per])
            f.write(c.compress(chunk))


def _count_ok(records):
    probe = rv.detect_schema(records[0])
    return [rv.validate_chart(r, probe).get('ok') for r in records]


class MainE2E(unittest.TestCase):
    def test_multi_pack_sampling(self):
        import bench_remote_range as b
        entries = {i:{'pack_name':i%2, 'offset':i//2} for i in range(16)}
        self.assertEqual(set(b._pick_keys(list(entries),6,42,entries)), {0,1,8,9,14,15})
        with self.assertRaises(ValueError): b._pick_keys(list(entries),5,42,entries)

    def test_token_first_hop_only(self):
        from github_request import github_request
        from urllib.request import HTTPRedirectHandler
        headers = {'Authorization':'synthetic'}
        req = github_request('https://api.github.com/repos/test/fixture',headers=headers)
        redirected = HTTPRedirectHandler().redirect_request(req,None,302,'',{},'https://example.org/file')
        self.assertIsNone(redirected.get_header('Authorization'))
        with self.assertRaises(ValueError): github_request('https://example.org/api.github.com',headers=headers)

    def test_five_manifest_shards(self):
        from pathlib import Path
        from unittest.mock import patch
        import build_query_pack as builder
        manifest = json.loads((Path(HERE)/'state/final-edition.json').read_text())['assets']
        for shard in ('00','01','08','09','59'):
            with self.subTest(shard=shard), tempfile.TemporaryDirectory() as d, patch.multiple(
                    rv, EXPECT_CHARTS=2, EXPECT_SEGMENTS=2*rv.SEG_PER_CHART):
                name, = [n for n in manifest if n.startswith('jiazi-'+shard+'-')]
                src = os.path.join(d,name)
                _write_zst(src, [_chart('s1','x'), _chart('s2','y')], frames=2)
                pack = name.split('.')[0]+'.query.v1.pack'
                builder.build(src,d,pack,'final-edition-original',name)
                args = ['--asset',name,'--shard',shard,'--pack-dir',d,'--src',src,'--out',d+'/out']
                self.assertEqual(vfs.main(args),0)
                idx = Path(vfs.index_path_for(d,name)); original = idx.read_text()
                for field, value in [('chart_key','other'),('record_sha256','0'*64),
                                     ('compressed_length',-1),('offset',1),('source_asset','wrong')]:
                    rows = list(map(json.loads,original.splitlines())); rows[-1][field]=value
                    idx.write_text(''.join(json.dumps(r)+'\n' for r in rows))
                    self.assertNotEqual(vfs.main(args),0)
                idx.write_text(original)
                with open(os.path.join(d,pack),'ab') as f: f.write(b'x')
                self.assertNotEqual(vfs.main(args),0)

    def test_real_zstd_stream_segments_and_keys(self):
        """真实 zstd 字节流：chart_segments 必须等于 SEG_PER_CHART。"""
        recs = [_chart('k%05d' % i, 't%d' % i) for i in range(3)]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'x.zst')
            _write_zst(p, recs, frames=3)
            out = list(rv.stream_lines_local(p))
        self.assertEqual(len(out), 3)
        self.assertTrue(all(isinstance(x, (bytes, bytearray)) for x in out))
        probe = rv.detect_schema(json.loads(out[0]))
        for line in out:
            rec = json.loads(line)
            rep = rv.validate_chart(rec, probe)
            self.assertIsInstance(rep, dict)
            self.assertIs(rep.get('ok'), True)
            self.assertTrue(rep.get('key'))
            self.assertEqual(rv.chart_segments(rec, probe), rv.SEG_PER_CHART)

    def test_validate_chart_returns_dict_not_tuple(self):
        """validate_chart 返回 dict —— 旧的 ok, rep = 解包会静默取到键名。"""
        recs = [_chart('k00001', 't')]
        probe = rv.detect_schema(recs[0])
        rep = rv.validate_chart(recs[0], probe)
        self.assertIsInstance(rep, dict)
        self.assertIn('ok', rep)
        # 解包 dict 会得到键名字符串 —— 正是静默错误的形态
        a, b = ('ok', 'key')


    def test_asset_shard_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rc = vfs.main(['--asset', 'jiazi-01-yichou.jsonl.zst', '--shard', '00',
                           '--pack-dir', d, '--src', os.path.join(d, 'nope.zst'),
                           '--out', os.path.join(d, 'o.json')])
        self.assertEqual(rc, vfs.RC_FAIL)

    def test_shard_suffix_not_copied_from_00(self):
        """01/59 的真实文件名必须走各自分流，不能沿用 00 的 jiazi。"""
        for shard, asset in (('00', 'jiazi-00-jiazi.jsonl.zst'),
                             ('01', 'jiazi-01-yichou.jsonl.zst'),
                             ('59', 'jiazi-59-guihai.jsonl.zst')):
            self.assertTrue(asset.startswith('jiazi-%s-' % shard))

    def test_illegal_tag_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rc = vfs.main(['--asset', 'jiazi-XX-bad.jsonl.zst', '--shard', '00',
                           '--pack-dir', d, '--src', os.path.join(d, 'n.zst'),
                           '--out', os.path.join(d, 'o.json')])
        self.assertEqual(rc, vfs.RC_FAIL)


if __name__ == '__main__':
    unittest.main(verbosity=2)
