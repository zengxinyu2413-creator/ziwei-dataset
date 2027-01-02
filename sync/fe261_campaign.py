"""Precommitted development replay and same-run verification. No retry on null denominators."""
import itertools,json,os
import fe26_run as v
from fe_4g_audit import require
from fe26_campaign import digest
from fe261_trial import Audit,CONFIG
from fe261_binding import inspect

class Experiment(Audit):
    inspect=staticmethod(inspect)

def freeze():
    _,row,_=v.r.old.manifest(v.r.old.HERE/'state/final-edition.json','01')
    frozen=dict(algorithm=os.environ['GITHUB_SHA'],run=os.environ['GITHUB_RUN_ID'],config=CONFIG,pilot=row['target_sha256'])
    if getattr(Experiment, 'route_version', None):
        frozen['route_version']=Experiment.route_version
    return frozen

def measure(lines,n,shard,seen,offset):
    a=Experiment();c=v.scan(lines,n,shard,a,seen,offset);routes=a.result(n)
    gates=dict(routes=routes['passed'],structural=all(c[l+'_binding_corroborated']>0 and not c[l+'_binding_conflict'] for l in ('natal','daxian')),limit=c['daxian_full']>0)
    gates['original_semantic_controls']=all(c[k]>0 for k in ('liunian_bound','negative_bound','exception_clear','exception_block','observed_reverse','necessary_deletion','wrong_layer_withdrawal','scope_removal_withdrawal'))
    return dict(real=dict(c),historical_gate=v.gate(c),routes=routes,gates=gates,passed=all(gates.values()))

def execute(stream,shard,asset):
    f=freeze();signature=digest(f); prior=os.environ.get('FROZEN','');pilot=shard=='01';require(not prior if pilot else prior==signature)
    offset=0;seen=set();passed=True
    for stage,parts in enumerate(CONFIG['plan'] if pilot else [[8640]]):
        for role,n in zip(('dev_replay','review_replay') if pilot else ('verification',),parts):
            result=measure(itertools.islice(stream,n) if pilot else stream,n,shard,seen,offset);offset+=n;passed &= result['passed']
            print('FE261_RECEIPT '+json.dumps(dict(shard=shard,stage=stage,role=role,fingerprint=f,asset=asset,freeze=signature,end=offset,**result),sort_keys=True),flush=True)
    if not passed:return 2
    if pilot:
        with open(os.environ['GITHUB_OUTPUT'],'a') as fp:print('frozen='+signature,file=fp)
    return 0
