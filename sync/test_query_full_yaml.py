"""Run locally with PyYAML; exercise actual dispatch/worker YAML without FE data."""
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
import yaml

wf = Path('.github/workflows')
load = lambda name: yaml.load((wf / name).read_text(), Loader=yaml.BaseLoader)
jobs = load('query-full.yml')['jobs']
worker = load('query-full-shard.yml')
steps = worker['jobs']['full']['steps']
assert jobs['rest']['strategy']['matrix']['shard'] == [f'{i:02d}' for i in range(2, 59)]
for job in jobs.values():
    assert set(job['with']) <= worker['on']['workflow_call']['inputs'].keys()
for step in steps:
    if 'run' not in step:
        continue
    src = step['run']
    sp.run(['bash', '-n'], input=src, text=True, check=True)
    for script, opts in re.findall(r'python3 (sync/[\w_]+\.py)([^\n]*)', src.replace('\\\n', ' ')):
        if '--' in opts:
            help_text = sp.check_output(['python3', '-B', script, '--help'], text=True)
            assert all(f in help_text.split() or f in help_text for f in re.findall(r'--[a-z][-a-z]+', opts))
gate = next(s['run'] for s in steps if s.get('name', '').startswith('Gate 0'))
sha = sp.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
for shard, n, limit, ok in [('00','100','',True), ('01','10','',True), ('59','10','',True), ('08','5','',True), ('09','5','',True), ('01','9','',False), ('59','9','',False), ('00','99','',False), ('08','5','2',False), ('09','x','',False)]:
    with tempfile.NamedTemporaryFile() as f:
        r = sp.run(['bash','-c',gate], env=dict(os.environ, SHARD=shard, SAMPLE_N=n, LIMIT=limit, GITHUB_ENV=f.name, GITHUB_SHA=sha, QUERY_TAG='', ASSET=''), capture_output=True)
        assert (r.returncode == 0) == ok, (shard, n, r.stderr)
        if ok:
            assert f'ASSET=jiazi-{shard}-' in f.read().decode()
        else:
            assert b'OUT_OF_RANGE' in r.stderr or b'INVALID_FULL_REQUEST' in r.stderr
print('PASS real YAML, shell syntax, CLI options, matrix and input boundary cases')
