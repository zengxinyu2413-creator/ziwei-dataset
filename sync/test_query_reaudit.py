import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import query_reaudit as audit


class Gates(unittest.TestCase):
    def test_job_must_be_exact_completed_success(self):
        job = dict(id=audit.batch()['30']['job'], run_id=51483568488, run_attempt=1, head_sha=audit.SHA, name='rest (30) / full', status='completed', conclusion='success')
        audit.ready('30', job)
        for k, v in [('status','in_progress'), ('conclusion','skipped'), ('run_attempt',2), ('name','edge01 / full'), ('run_id',1)]:
            with self.assertRaises(ValueError):
                audit.ready('30', {**job,k:v})

    def test_only_snapshot_candidates(self):
        rows = audit.batch()
        self.assertEqual(set(rows), {f'{i:02}' for i in range(30,59)})
        for shard, frozen in rows.items():
            self.assertIn('-'+shard+'-', frozen['source']['name'])
            self.assertEqual(len(frozen['draft']['assets']), 3)

    def test_receipt_exact(self):
        receipt = audit.batch()['30']['draft']
        live = dict(copy.deepcopy(receipt), draft=True)
        audit.bind(receipt,live)
        live['assets'][0]['id'] += 1
        with self.assertRaises(ValueError):
            audit.bind(receipt,live)

    def test_stream_length_and_digest(self):
        asset = dict(size=3, digest='sha256:'+hashlib.sha256(b'abc').hexdigest())
        with tempfile.TemporaryDirectory() as t:
            for i,data in enumerate([b'abc', b'ab', b'abd', b'abcd']):
                response = io.BytesIO(data); response.status = 200
                path = Path(t)/str(i)
                if i:
                    with self.assertRaises(ValueError):
                        audit.copy_verified(response,path,asset)
                else:
                    audit.copy_verified(response,path,asset)
                    self.assertEqual(path.read_bytes(),data)

if __name__ == '__main__':
    unittest.main()
