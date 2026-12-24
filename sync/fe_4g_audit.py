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
from fe_4g_native import native, career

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


def palace_result(ps):
    """Structural candidate only. Require explicit native AND borrowed major lists."""
    try:
        wife, = [p for p in ps if p['name'] in ('夫妻', '夫妻宫')]
        opp, = [p for p in ps if p['name'] in ('官禄', '官禄宫')]
        a, b = wife['branch'], opp['branch']
        if not all(type(i) is int and 0 <= i < 12 for i in (a, b)) or (b-a)%12 != 6:
            return 'unknown'
        def stars(v):
            return isinstance(v, list) and all(isinstance(s,str) and s.strip() for s in v) and len(set(v)) == len(v)
        own, native = wife['majorStars'], opp['majorStars']
        if not stars(own) or not stars(native):
            return 'unknown'
        if own or not native:
            return 'excluded'
        borrowed = wife.get('borrowedMajorStars')
        if not stars(borrowed):
            return 'unknown'
        source = wife.get('borrowedFromBranch')
        if type(source) is not int or not 0 <= source < 12:
            return 'unknown'
        if source != b:
            return 'conflict'
        return 'support' if set(native) == set(borrowed) else 'conflict'
    except (TypeError, KeyError, ValueError):
        return 'unknown'


def b2(record):
    observations = []
    if 'palaces' in record:
        observations.append(palace_result(record['palaces']))
    if isinstance(record.get('flow12'), list):
        # Raw FE: native major list is not evidence of borrowing. Never construct
        # borrowedMajorStars by copying the opposite palace's own list.
        ps = native(record)
        observations.append(palace_result(ps))
    join = record.get('facts_bridge')
    if isinstance(join, dict):
        if not (join.get('ok') is True and isinstance(record.get('k'),str) and join.get('chart_key') == record['k']):
            return 'unknown'
        facts = join.get('facts')
        if isinstance(facts,dict):
            observations.append(palace_result(facts.get('palaces')))
    known = set(observations) - {'unknown'}
    if 'excluded' in known and len(known)>1:
        return 'unknown'  # sources disagree on applicability
    if known == {'support','conflict'}:
        return 'mixed'
    return next(iter(known), 'unknown')


def inspect_record(rec, probe, dims, shard, groups=None, fixed_checks=None):
    rep = rv.validate_chart(rec, probe)
    require(rep['ok'])
    key = rep['key']
    j, m, d, h, sex = key.split('-')
    require(j == shard and sex in ('male','female') and 1 <= int(m) <= 12 and 1 <= int(d) <= 30 and 0 <= int(h) < 12)
    require(key == f'{j}-{int(m):02d}-{int(d):02d}-{int(h)}-{sex}')
    require((rec['jz'],rec['lm'],rec['ld'],rec['h'],rec['g']) == (int(j),int(m),int(d),int(h),sex))
    natal = rv._natal_topics(rec, probe['natal_key'])
    require(set(natal) == dims)
    result = b2(rec)
    slot = ((int(m)-1)*30 + int(d)-1)*24 + int(h)*2 + (sex == 'female')
    label = {2713:'F1',7032:'F2'}.get(slot)
    counts = {'natal':len(natal)}
    if groups:
        for theme, text in natal.items():
            groups.add('natal',theme,text,result)
    for layer, field, allowed in [('daxian','step',range(12)), ('liunian','age',range(1,121))]:
        by_id = {}
        for _, item in rv._seq_items(rec[probe[layer+'_key']])[0]:
            body, meta = rv._unwrap_step(item)
            ident = meta[field]
            require(type(ident) is int and ident not in by_id and set(body) == dims)
            by_id[ident] = len(body)
            if groups:
                for theme, text in body.items():
                    groups.add(layer,theme,text,result)
        require(set(by_id) == set(allowed))
        if label and fixed_checks is not None:
            check = fixed_checks.setdefault(label, {'natal_topics':len(natal)})
            check[layer] = dict(ids=len(by_id), topics_per_id=len(dims),
                                out_of_order=list(by_id)!=list(allowed), validated_by=field)
        counts[layer] = sum(by_id[i] for i in allowed)
    require(sum(counts.values()) == rv.chart_segments(rec,probe) == rv.SEG_PER_CHART)
    return slot, counts, result


from fe_4g_groups import DB_BYTES, private_groups


from fe_4g_status import Progress


def audit(a, progress=None):
    progress = progress or Progress('SCRATCH')
    progress.stage = 'SCRATCH'
    with private_groups(a.source.parent) as groups:
        return scan(a, groups, progress)


def scan(a, groups, progress):
    start = time.monotonic()
    progress.stage = 'MANIFEST'
    _, row, holdout = manifest(a.state, a.shard)
    progress.stage = 'SOURCE_HASH'
    sha = digest(a.source)
    require(sha == row['target_sha256'] and a.source.stat().st_size == row['target_size'])
    dims = set(json.loads(a.dims.read_bytes()))
    require(len(dims) == 13 and dims == set(json.loads(DIMS.read_bytes())))
    seen, counts, results, fixed = set(), Counter(), Counter(), {}
    probe = None
    checks, fields = {}, Counter()
    career_counts = Counter()
    progress.stage = 'DECOMPRESS'
    for line in rv.stream_lines_local(a.source):
        progress.rows += 1
        progress.bytes += len(line)
        progress.stage = 'LIMIT'
        require(time.monotonic()-start < 75*60 and progress.rows <= rv.EXPECT_CHARTS)
        progress.stage = 'JSON'
        rec = json.loads(line)
        ps = native(rec)
        career_counts[career(ps)] += 1
        fields['natal_branch_map_bound'] += int(ps is not None)
        progress.stage = 'SCHEMA'
        if probe is None:
            probe = rv.detect_schema(rec)
        for field in ('palaces','flow12','facts_bridge'):
            fields[field] += int(field in rec)
        flow = rec.get('flow12') if isinstance(rec.get('flow12'), list) else []
        for field in ('major','borrowedMajorStars'):
            fields['flow12_has_'+field] += int(any(isinstance(p,dict) and field in p for p in flow))
        progress.stage = 'RECORD'
        slot, layers, result = inspect_record(rec, probe, dims, a.shard, groups, checks)
        progress.stage = 'DUPLICATE_SLOT'
        require(slot not in seen)
        seen.add(slot)
        progress.validated += 1
        progress.stage = 'DECOMPRESS'
        counts.update(layers)
        results[result] += 1
        if slot in (2713, 7032):
            fixed['F1' if slot == 2713 else 'F2'] = result
    progress.stage = 'TOTALS'
    require(len(seen) == rv.EXPECT_CHARTS and sum(counts.values()) == rv.EXPECT_SEGMENTS and len(fixed)==2)
    version = subprocess.check_output(['git','-C',str(HERE),'rev-parse','HEAD'],text=True).strip()
    require(re.fullmatch('[0-9a-f]{40}',version))
    eligible = len(seen)-results['excluded']
    require(sum(results[k] for k in OUTCOMES)==eligible)
    decided = results['support'] + results['conflict'] + results['mixed']
    card = dict(rule_id='B2', kind='structural_candidate', automatic_approval=False,
                location='natal.love / spouse vs opposite career native majors',
                source='FE structured fields; keyed facts bridge only if present',
                applicability='empty spouse opposite nonempty career, branches six apart',
                exclusion='native spouse major or empty opposite',
                counterexample='explicit borrowed set or source branch disagrees',
                unknown_reason='missing, malformed, unbound or inconsistent facts',
                total=len(seen), eligible=eligible, excluded=results['excluded'],
                adjudicated=decided, withdrawn=results['conflict']+results['mixed'],
                retained=results['support'], explicit_conflict_per_decided=results['conflict']/decided if decided else None, support_per_adjudicated=results['support']/decided if decided else None,
                adjudicated_per_eligible=decided/eligible if eligible else None,
                **{k:results[k] for k in OUTCOMES})
    return dict(career_native=dict(total=len(seen), **{k:career_counts[k] for k in ('support','absent','unknown')}), status='candidate_only', schema=fields, fixed_checks=checks, lexical=groups.report(), rows_read=progress.rows, grouping_limit_bytes=DB_BYTES, shard=a.shard, source_sha256=sha, state_sha256=digest(a.state), dims_sha256=digest(a.dims), commit=version, charts=len(seen), layers=dict(counts), segments=sum(counts.values()), validation_shards=holdout, fixed=fixed, b2=card, elapsed_s=round(time.monotonic()-start,3), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, source_disk_bytes=a.source.stat().st_blocks*512, free_disk_bytes=shutil.disk_usage(a.source.parent).free)


def main(progress=None):
    progress = progress or Progress('AUDIT_ENV')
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
    data=json.dumps(audit(a, progress),sort_keys=True,separators=(',',':'))
    progress.stage = 'REPORT_WRITE'
    a.out.write_text(data+'\n')
    return 0


if __name__=='__main__':
    progress = Progress('AUDIT_ENV')
    try:
        sys.exit(main(progress))
    except Exception:
        sys.exit(progress.message())
