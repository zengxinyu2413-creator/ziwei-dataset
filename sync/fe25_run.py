"""Paired adjacent ages within chart, actual dxStep and topic. Descriptive only."""
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
import fe24_run as r
from fe25_natal import Natal
from fe_4g_native import PALACES
from fe_4g_audit import require

REPO='zengxinyu2413-creator/ziwei-dataset'
SCOPES=('minor_limit','taisui','natal','limit')
FIELDS=('branch','seated','borrowed','natal_hua','annual_hua','minor','aux','sha')

def contrast(counts):
    def bind(rec,ps,dx):
        by={p['branch']:p for p in ps or ()}; raw={p['b']:p for p in rec['flow12']} if ps else {}
        def branch(meta,b,p):
            v=meta.get(b)
            return v if type(v) is int and v in by and by[v]['name']==meta.get(p) else None
        def catalog(b):
            p=by[b]; row=raw[b]; s=p['majorStars']; opp=(b+6)%12
            borrowed=None
            if s: borrowed=()
            elif s==[] and type(p['borrowedFromBranch']) is int and p['borrowedFromBranch']==opp and isinstance(p['borrowedMajorStars'],list) and by[opp]['majorStars'] and set(p['borrowedMajorStars'])==set(by[opp]['majorStars']): borrowed=tuple(sorted(p['borrowedMajorStars']))
            def group(k):
                a=row.get(k); return tuple(sorted(a)) if isinstance(a,list) and all(type(x) is str and x in r.old.AUX for x in a) else None
            return (b,None if s is None else tuple(sorted(s)),borrowed,r.transforms(row.get('major')),group('minor'),group('aux'),group('sha'))
        cat={b:catalog(b) for b in by}; last={}; offsets={p:i for i,p in enumerate(PALACES)}
        def visit(t,age,step,m,hits):
            if step<0: return
            palace=r.old.PALACE.get(t); off=offsets.get(palace)
            # family has no validated topic-to-palace binding. Do not impute one.
            anchors=(branch(m,'b','palace'),branch(m,'taisuiBranch','taisuiPalace'),rec.get('mingBranch') if ps else None,branch(dx[step][1],'b','palace'))
            if t=='overview':  # once per observed age; enumerate all 12, including siblings
                for scope,anchor in zip(SCOPES,anchors):
                    for i,p in enumerate(PALACES):
                        physical=by[(anchor-i)%12]['name'] if anchor is not None else 'unknown'
                        counts['overlay',scope,p,physical]+=1
            data=[]
            for b in anchors:
                if b is None or off is None: data.append((None,)*len(FIELDS)); continue
                a,s,br,h,mi,au,sh=cat[(b-off)%12]; data.append((a,s,br,h,r.annual(m,s),mi,au,sh))
            key=step,t
            if key in last:
                prev,prior=last[key]; outcome='unparsed' if not hits or not prior else 'same' if prior==hits else 'different'
                for scope,left,right in zip(SCOPES,prev,data):
                    for f,x,y in zip(FIELDS,left,right):
                        state='unknown' if x is None or y is None else 'same' if x==y else 'changed'
                        counts[t,scope,f,state,outcome]+=1
                # Joint change vs isolated anchor variation, never a trigger.
                flags=[None if a[0] is None or b[0] is None else a[0]!=b[0] for a,b in zip(prev,data)]
                arm='unknown' if None in flags else 'joint' if sum(flags)>1 else SCOPES[flags.index(True)] if any(flags) else 'fixed'
                counts[t,'anchors',arm,outcome]+=1
            last[key]=data,hits
        return visit
    return bind

def study(lines,shard,natal,expected):
    require(shard in ('01','59')); c=Counter(); pairs=Counter(); seen=set(); inv=r.cards(); bind=contrast(pairs)
    for i,line in enumerate(lines,1):
        require(i<=expected); rec=json.loads(line,object_pairs_hook=r.old.unique)
        slot=r.analyze(rec,i,True,r.semantic,c,inv,shard,natal.observe,bind)
        require(slot not in seen); seen.add(slot)
        if i%256==0: r.old.emit('progress_'+shard,dict(charts=i,segments=c['segments']))
    require(len(seen)==c['charts']==c['rechecked']==expected and c['segments']==expected*r.rv.SEG_PER_CHART)
    r.qualify(c); nr=natal.report(); require(nr['segments']==expected*13 and nr['units']==sum(nr[k] for k in ('semantic','candidate','unknown')))
    return dict(semantic=r.public(c),natal=nr,paired={'/'.join(k):v for k,v in pairs.items()},interpretation='within_chart_step_associations_only')

def run(shard):
    require(sys.platform=='linux' and os.environ['GITHUB_ACTIONS']=='true' and os.environ['GITHUB_REF']=='refs/heads/main' and os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch' and os.environ['GITHUB_REPOSITORY']==REPO and shard in ('01','59'))
    d=Path(os.environ['RUNNER_TEMP'])/'fe25'; path=d/(shard+'.zst'); store=d/'freeze.json'; pin=r.frozen()['source']; state=r.old.HERE/'state/final-edition.json'; repo,row,_=r.old.manifest(state,shard)
    require(repo==REPO and r.old.digest(state)==pin['state_sha256'] and r.old.digest(r.old.DIMS)==pin['dims_sha256'] and path.stat().st_size==row['target_size'] and r.old.digest(path)==row['target_sha256'])
    natal=Natal()
    if shard=='59':
        snapshot=json.loads(store.read_bytes()); natal.load(snapshot)
    else: require(not store.exists())
    report=study(r.lines(path),shard,natal,8640); sealed=natal.freeze(); Natal().load(sealed)
    if shard=='59': require(sealed==snapshot)
    data=json.dumps(sealed,sort_keys=True,separators=(',',':')).encode(); sha=hashlib.sha256(data).hexdigest()
    report.update(shard=shard,commit=os.environ['GITHUB_SHA'],asset=row['target_asset_id'],source_sha256=row['target_sha256'],card_inventory_sha256=r.PIN,snapshot_sha256=sha)
    r.old.emit('receipt_'+shard,report)
    if shard=='01':
        with store.open('xb') as f: f.write(data)

if __name__=='__main__':
    try: run(os.environ['SHARD'])
    except Exception: sys.exit('FE25_GATE_FAILED')
