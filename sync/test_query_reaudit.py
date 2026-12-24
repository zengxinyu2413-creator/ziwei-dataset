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
        job = dict(id=159101818563, run_id=51483568488, run_attempt=1, head_sha=audit.SHA, name='start / full', status='completed', conclusion='success')
        audit.ready('00', job)
        for k, v in [('status','in_progress'), ('conclusion','skipped'), ('run_attempt',2), ('name','edge01 / full'), ('run_id',1)]:
            with self.assertRaises(ValueError):
                audit.ready('00', {**job,k:v})

    def test_receipt_exact(self):
        receipt = json.loads((audit.HERE/'state/query_4e3_ready.json').read_text())[0]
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
