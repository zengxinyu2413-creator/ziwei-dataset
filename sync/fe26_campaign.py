"""Frozen canary and same-run shard checkpoints. No corpus values in receipts."""
import hashlib,itertools,json,os
from collections import Counter
from pathlib import Path
from fe26_blind import BlindAudit
import fe26_run as v
from fe_4g_audit import require

PLAN=((16,16),(64,64)) # contiguous disjoint development/review halves; no tuning between looks
CLASSES=('minor_only','taisui_only','both','mixed','neither')

def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def freeze():
    _,row,_=v.r.old.manifest(v.r.old.HERE/'state/final-edition.json','01')
    return dict(algorithm=os.environ['GITHUB_SHA'],config=digest([PLAN,CLASSES,'dev-and-review-all-gates-v1']),input=row['target_sha256'])

def measure(lines,n,shard,seen,offset):
    audit=BlindAudit(); c=v.scan(lines,n,shard,audit,seen,offset); arms={}
    for key,num in audit.report()['counts'].items():
        arm,_,_,label=key.split('/'); arms.setdefault(arm,Counter())[label]+=num
    require(all(sum(arms[a].values())==n*1560 for a in ('blind','unmasked','wrong_year','wrong_chart')))
    b=arms['blind']; meaningful=lambda a: a['minor_only']+a['taisui_only']+a['mixed']
    # Compare rates among classified cases, never credit an unavailable control.
    total=lambda a: sum(a[k] for k in CLASSES)
    ok=all(b[k]>0 for k in CLASSES) and all(total(a)>0 and meaningful(b)*total(a)>meaningful(a)*total(b) for a in (arms['wrong_year'],arms['wrong_chart']))
    gates=dict(legacy=v.gate(c),natal_forms=c['natal_form_sufficient']>0 and c['natal_form_necessary']>0,daxian_step=c['daxian_step_condition']>0,blind_controls=ok)
    return dict(real=dict(c),blind=arms,gates=gates,passed=all(gates.values()))

def execute(stream,shard,asset):
    f=freeze(); signature=digest(f); prior=os.environ.get('FROZEN',''); seen=set(); offset=0
    require((not prior if shard=='01' else prior==signature))
    for stage,parts in enumerate(PLAN if shard=='01' else [(8640,)]):
        passed=True
        for role,n in zip(('dev','review') if shard=='01' else ('verification',),parts):
            rows=itertools.islice(stream,n) if shard=='01' else stream
            result=measure(rows,n,shard,seen,offset); offset+=n; passed &= result['passed']
            print('FE26_RECEIPT '+json.dumps(dict(shard=shard,stage=stage,role=role,fingerprint=f,asset=asset,checkpoint=digest([signature,asset,stage,role]),run=os.environ['GITHUB_RUN_ID'],**result),sort_keys=True),flush=True)
        if passed:
            if shard=='01':
                with open(os.environ['GITHUB_OUTPUT'],'a') as fp: print('frozen='+signature,file=fp)
            return 0
    return 2
