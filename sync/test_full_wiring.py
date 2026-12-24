"""Synthetic only. Run this file next to sync/bench_remote_range.py."""
import contextlib, hashlib, io, json, os, pathlib, tempfile, unittest
from unittest.mock import patch
import bench_remote_range as b

def sha(data):
    return hashlib.sha256(data).hexdigest()

class Wiring(unittest.TestCase):
    def test_main(self):
        manifest = json.loads((pathlib.Path(__file__).parent/'state/final-edition.json').read_text())['assets']
        for shard,n in [('00',100),('01',10),('08',5),('09',5),('59',10)]:
            name, = [name for name in manifest if name.startswith('jiazi-'+shard+'-')]
            with self.subTest(shard=shard): self.exercise(name.split('.')[0], n)

    def exercise(self,stem,n_samples):
        pack = stem + '.query.v1.pack'
        idx = 'query_index_' + stem + '.jsonl'
        lines, records, sizes, offset = [], {}, {}, 0
        for i in range(8640):
            k = f'synthetic-{i:04}'
            n = 21 + i % 37
            raw = json.dumps({'k': k}).encode()
            sizes[k], records[k] = n, sha(raw)
            row = dict(chart_key=k, offset=offset, compressed_length=n,
                       uncompressed_length=len(raw), pack_name=pack,
                       compressed_sha256=sha(b'x' * n), record_sha256=sha(raw),
                       source_version='test', schema_version='test', index_version='test')
            lines.append(json.dumps(row) + '\n')
            offset += n
        index = ''.join(lines)
        def asset(i, name, size, digest):
            return dict(id=i, name=name, size=size, state='uploaded',
                        url='https://api.github.com/repos/test/fixture/releases/assets/'+str(i),
                        digest='sha256:'+digest)
        assets = {idx: asset(1, idx, len(index.encode()), sha(index.encode())),
                  pack: asset(2, pack, offset, sha(b'x' * offset))}
        for bad in (True, False):
            with self.subTest(corrupt_repeat=bad), tempfile.TemporaryDirectory() as d:
                src = pathlib.Path(d, stem+'.jsonl.zst')
                src.write_bytes(b'synthetic-io-only')
                out = pathlib.Path(d, 'result.json')
                calls = []
                def read(k, *_args, **_kw):
                    calls.append(k)
                    digest = '0'*64 if bad and len(calls) == n_samples+1 else records[k]
                    return {'metrics': dict(http_status=206, bytes_transferred=sizes[k],
                            local_frame_hits=0, raw_record_sha256=digest, decompress_sec=0)}
                def lookup(_path, wanted):
                    return {k:records[k] for k in wanted}
                with contextlib.ExitStack() as stack:
                    use = stack.enter_context
                    use(patch.dict(os.environ, {'RUNNER_TEMP': d, 'GH_TOKEN':'', 'GITHUB_TOKEN':''}))
                    use(patch.object(b, '_assets', return_value=assets))
                    use(patch.object(b.qc.IndexStore, '_download', return_value=index))
                    use(patch.object(b, '_load_source_record_sha', side_effect=lookup))
                    use(patch.object(b.qc, 'query_chart', side_effect=read))
                    use(patch('socket.socket.connect', side_effect=AssertionError('no network')))
                    use(contextlib.redirect_stdout(io.StringIO()))
                    err = use(contextlib.redirect_stderr(io.StringIO()))
                    rc = b.main(['--repo','test/fixture','--tag','test','--release-id','17',
                        '--asset',src.name,'--sample-n',str(n_samples),'--full','--expect-index-keys','8640','--source-chunk',str(src),'--out',str(out)])
                r = json.loads(out.read_text())
                self.assertEqual(len(calls), 2*n_samples)
                self.assertEqual(len(set(calls[:n_samples])), n_samples)
                self.assertEqual(set(calls[:n_samples]), set(calls[n_samples:]))
                self.assertTrue({'synthetic-0000','synthetic-4320','synthetic-8639'} <= set(calls[:n_samples]))
                for p in ('first','repeat'):
                    x = r[p]
                    expected = sum(sizes[k] for k in calls[:n_samples])
                    self.assertEqual(x['http_206_count'], n_samples)
                    self.assertEqual((x['expected_bytes'], x['bytes_received']), (expected, expected))
                    self.assertEqual(x['verified'], n_samples-int(bad and p == 'repeat'))
                    if not bad:
                        self.assertEqual((x['verified_zero_offset'],x['verified_positive_offset']), (1,n_samples-1))
                if bad:
                    self.assertNotEqual(rc, 0)
                    self.assertIs(r['repeat_same_keys'], False)
                else:
                    self.assertEqual(rc, 0, err.getvalue()[-180:])
                    self.assertIs(r['nonzero_offset_ok'], True)
                    self.assertIs(r['repeat_same_keys'], True)

if __name__ == '__main__':
    unittest.main()
