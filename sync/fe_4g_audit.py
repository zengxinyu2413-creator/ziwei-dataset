"""4G: runner-only corpus audit. Never serialize records or exception messages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import time
from collections import Counter

import restore_verify as rv

HERE = Path(__file__).resolve().parent
DIMS = HERE / 'fe_dims.json'  # scripts/fe_extract_chart.py:DIMS
STEMS = 'jia yi bing ding wu ji geng xin ren gui'.split()
OUTCOMES = ('support', 'conflict', 'mixed', 'unknown')


def require(condition):
    if not condition:
        raise ValueError('audit gate')


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def manifest(path, shard):
    state = json.loads(path.read_bytes())
    baseline = json.loads((HERE / 'state/baseline-final-edition.json').read_bytes())
    rows = {}
    groups = {s: [] for s in STEMS}
    for name, row in state['assets'].items():
        if not name.startswith('jiazi-'):
            continue
        num, suffix = re.fullmatch(r'jiazi-(\d\d)-([a-z]+)\.jsonl\.zst', name).groups()
        stem = STEMS[int(num) % 10]
        require(suffix.startswith(stem) and num not in rows)
        if num not in ('00', '01', '59'):
            groups[stem].append(num)
        b = baseline['assets'][name]
        require(row['filename'] == b['filename'] == name and row['verification_status'] == 'HASH_VERIFIED'
                and row['target_state'] == 'uploaded' and row['target_asset_id'] > 0
                and row['source_sha256'] == row['target_sha256'] == b['sha256']
                and row['size_bytes'] == row['target_size'] == b['size'])
        rows[num] = row
    require(set(rows) == {f'{i:02d}' for i in range(60)})
    # Frozen before observing any outcomes: smallest eligible shard per stem.
    return state['target_repo'], rows[shard], {s: min(g) for s, g in groups.items()}


def b2(record):
    """Structural candidate only. Require explicit native AND borrowed major lists."""
    try:
        ps = record['palaces']
        wife, = [p for p in ps if p['name'] in ('夫妻', '夫妻宫')]
        opp, = [p for p in ps if p['name'] in ('官禄', '官禄宫')]
        a, b = wife['branch'], opp['branch']
        if not all(type(i) is int and 0 <= i < 12 for i in (a, b)) or (b-a)%12 != 6:
            return 'unknown'
        own, native, borrowed = (wife['majorStars'], opp['majorStars'], wife['borrowedMajorStars'])
        if not all(isinstance(v, list) and all(isinstance(s,str) and s for s in v) and len(set(v)) == len(v) for v in (own,native,borrowed)):
            return 'unknown'
        if own or not native:
            return 'excluded'
        if set(native) == set(borrowed):
            return 'support'
        return 'mixed' if set(native) & set(borrowed) else 'conflict'
    except (TypeError, KeyError, ValueError):
        return 'unknown'


def inspect_record(rec, probe, dims, shard):
    rep = rv.validate_chart(rec, probe)
    require(rep['ok'])
    key = rep['key']
    j, m, d, h, sex = key.split('-')
    require(j == shard and sex in ('male','female') and 1 <= int(m) <= 12 and 1 <= int(d) <= 30 and 0 <= int(h) < 12)
    require(key == f'{j}-{int(m):02d}-{int(d):02d}-{int(h)}-{sex}')
    require((rec['jz'],rec['lm'],rec['ld'],rec['h'],rec['g']) == (int(j),int(m),int(d),int(h),sex))
    natal = rv._natal_topics(rec, probe['natal_key'])
    require(set(natal) == dims)
    counts = {'natal':len(natal)}
    for layer, field, allowed in [('daxian','step',range(12)), ('liunian','age',range(1,121))]:
        by_id = {}
        for _, item in rv._seq_items(rec[probe[layer+'_key']])[0]:
            body, meta = rv._unwrap_step(item)
            ident = meta[field]
            require(type(ident) is int and ident not in by_id and set(body) == dims)
            by_id[ident] = len(body)
        require(set(by_id) == set(allowed))
        counts[layer] = sum(by_id[i] for i in allowed)
    require(sum(counts.values()) == rv.chart_segments(rec,probe) == rv.SEG_PER_CHART)
    # Two fixed combinatorial lattice slots, not user birth inputs or row offsets.
    slot = ((int(m)-1)*30 + int(d)-1)*24 + int(h)*2 + (sex == 'female')
    return slot, counts, b2(rec)


def audit(a):
    start = time.monotonic()
    _, row, holdout = manifest(a.state, a.shard)
    sha = digest(a.source)
    require(sha == row['target_sha256'] and a.source.stat().st_size == row['target_size'])
    dims = set(json.loads(a.dims.read_bytes()))
    require(len(dims) == 13 and dims == set(json.loads(DIMS.read_bytes())))
    seen, counts, results, fixed = set(), Counter(), Counter(), {}
    probe = None
    for line in rv.stream_lines_local(a.source):
        rec = json.loads(line)
        if probe is None:
            probe = rv.detect_schema(rec)
        slot, layers, result = inspect_record(rec, probe, dims, a.shard)
        require(slot not in seen)
        seen.add(slot)
        counts.update(layers)
        results[result] += 1
        if slot in (2713, 7032):
            fixed['F1' if slot == 2713 else 'F2'] = result
    require(len(seen) == rv.EXPECT_CHARTS and sum(counts.values()) == rv.EXPECT_SEGMENTS and len(fixed)==2)
    version = subprocess.check_output(['git','-C',str(HERE),'rev-parse','HEAD'],text=True).strip()
    require(re.fullmatch('[0-9a-f]{40}',version))
    eligible = len(seen)-results['excluded']
    require(sum(results[k] for k in OUTCOMES)==eligible)
    return dict(status='candidate_only', shard=a.shard, source_sha256=sha, state_sha256=digest(a.state), dims_sha256=digest(a.dims), commit=version, charts=len(seen), layers=dict(counts), segments=sum(counts.values()), validation_shards=holdout, fixed=fixed, b2=dict(total=len(seen),eligible=eligible,excluded=results['excluded'],withdrawn=results['conflict']+results['mixed'],**{k:results[k] for k in OUTCOMES}), elapsed_s=round(time.monotonic()-start,3), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, source_disk_bytes=a.source.stat().st_blocks*512, free_disk_bytes=shutil.disk_usage(a.source.parent).free)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--self-test',action='store_true')
    for name in ('source','state','dims','out'):
        p.add_argument('--'+name,type=Path)
    p.add_argument('--shard')
    a=p.parse_args()
    if a.self_test:
        import unittest, test_fe_4g
        return not unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(test_fe_4g)).wasSuccessful()
    require(all((a.source,a.state,a.dims,a.out,a.shard)))
    require(sys.platform=='linux' and os.environ.get('GITHUB_ACTIONS')=='true')
    data=json.dumps(audit(a),sort_keys=True,separators=(',',':'))
    a.out.write_text(data+'\n')
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit('FE_4G_AUDIT_FAILED')
