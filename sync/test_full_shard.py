#!/usr/bin/env python3
"""Synthetic tests for verify_full_shard.check_index / check_acceptance gate."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import verify_full_shard as v  # noqa: E402
import check_acceptance as ca  # noqa: E402


def _write_index(d, rows, pack_sizes):
    for name, size in pack_sizes.items():
        with open(os.path.join(d, name), 'wb') as f:
            f.write(b'\0' * size)
    p = v.index_path_for(d, 'jiazi-00-jiazi.jsonl.zst')
    with open(p, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')
    return p


def _row(key, off, ln, pack='a.pack'):
    return {'chart_key': key, 'offset': off, 'compressed_length': ln,
            'pack_name': pack}


class IndexChecks(unittest.TestCase):
    def test_multi_pack_first_frame_zero(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 0, 10, 'a.pack'), _row('k2', 10, 10, 'a.pack'),
                    _row('k3', 0, 20, 'b.pack'), _row('k4', 20, 5, 'b.pack')]
            p = _write_index(d, rows, {'a.pack': 20, 'b.pack': 25})
            out = v.check_index(p, d)
            self.assertTrue(out['first_frame_zero_offset_ok'])
            self.assertEqual(out['unique_keys'], 4)
            self.assertEqual(sorted(out['packs']), ['a.pack', 'b.pack'])

    def test_nonzero_first_frame_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 5, 10, 'a.pack')]
            p = _write_index(d, rows, {'a.pack': 20})
            with self.assertRaises(ValueError):
                v.check_index(p, d)

    def test_overlap_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 0, 20, 'a.pack'), _row('k2', 10, 10, 'a.pack')]
            p = _write_index(d, rows, {'a.pack': 40})
            with self.assertRaises(ValueError):
                v.check_index(p, d)

    def test_out_of_bounds_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 0, 100, 'a.pack')]
            p = _write_index(d, rows, {'a.pack': 50})
            with self.assertRaises(ValueError):
                v.check_index(p, d)

    def test_duplicate_key_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 0, 10, 'a.pack'), _row('k1', 10, 10, 'a.pack')]
            p = _write_index(d, rows, {'a.pack': 20})
            with self.assertRaises(ValueError):
                v.check_index(p, d)

    def test_missing_pack_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [_row('k1', 0, 10, 'a.pack')]
            p = v.index_path_for(d, 'jiazi-00-jiazi.jsonl.zst')
            with open(p, 'w', encoding='utf-8') as f:
                f.write(json.dumps(rows[0]) + '\n')
            with self.assertRaises(ValueError):
                v.check_index(p, d)


class AcceptanceGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.good = {
            'status': 'PILOT_VERIFIED', 'run_id': 50975483559,
            'head_sha': '0' * 40, 'source_sha256': 'a' * 64,
            'release_tag': 'query-pilot-00-x', 'transport': 'github_release_https',
            'index_unique_keys': 2000, 'nonzero_offset_ok': True, 'error_count': 0,
            'first': {'requests': 100, 'unique_keys': 100, 'http_206_count': 100,
                      'http_200_count': 0, 'source_record_match': 100, 'verified': 100,
                      'error_count': 0, 'local_frame_hits': 0,
                      'expected_bytes': 1000, 'bytes_received': 1000,
                      'verified_zero_offset': 1, 'verified_positive_offset': 99,
                      'p50_ms': 12.0, 'p95_ms': 40.0},
            'repeat': {'requests': 100, 'unique_keys': 100, 'http_206_count': 100,
                       'http_200_count': 0, 'source_record_match': 100, 'verified': 100,
                       'error_count': 0, 'local_frame_hits': 0,
                       'expected_bytes': 1000, 'bytes_received': 1000,
                       'verified_zero_offset': 1, 'verified_positive_offset': 99,
                       'p50_ms': 11.0, 'p95_ms': 38.0},
        }

    def test_good_passes(self):
        self.assertTrue(ca.validate(json.loads(json.dumps(self.good))))

    def test_bad_variants_rejected(self):
        import copy
        bad = []
        for path, val in ((('first', 'verified'), 99),
                          (('repeat', 'verified'), 99),
                          (('first', 'http_206_count'), 99),
                          (('first', 'http_200_count'), 1),
                          (('first', 'local_frame_hits'), 1),
                          (('first', 'expected_bytes'), 0),
                          (('first', 'bytes_received'), 999),
                          (('index_unique_keys',), 1999),
                          (('nonzero_offset_ok',), False),
                          (('status',), 'DRAFT')):
            d = copy.deepcopy(self.good)
            cur = d
            for k in path[:-1]:
                cur = cur[k]
            cur[path[-1]] = val
            bad.append(d)
        for d in bad:
            with self.assertRaises(ValueError):
                ca.validate(d)

    def test_missing_phase_rejected(self):
        import copy
        d = copy.deepcopy(self.good)
        del d['repeat']
        with self.assertRaises(ValueError):
            ca.validate(d)


if __name__ == '__main__':
    unittest.main(verbosity=2)
