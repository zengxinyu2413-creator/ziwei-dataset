"""Stage 1 only. Anonymous chart-disjoint, preregistered FE-00 experiment."""
import hashlib
import json
import os
import re
import resource
import sys
import time
from collections import Counter
from itertools import islice
from pathlib import Path

from fe_4g_audit import DIMS, HERE, digest, inspect_record, manifest, require, rv
from fe_4g_native import STAR, native

TOPICS = tuple(json.loads(DIMS.read_bytes()))
SEED = 'fe23-stage1-v1'
CAP = 256 << 20
MAX_LINE = 16 << 20
LAYERS = ('natal','daxian','liunian')
PALACE = dict(overview='命宫', personality='命宫', career='官禄', wealth='财帛', love='夫妻', health='疾厄', children='子女', move='迁移', friends='仆役', home='田宅', spirit='福德', parents='父母')
AUX = set('左辅 右弼 天魁 天钺 文昌 文曲 禄存 天马 擎羊 陀罗 火星 铃星 地空 地劫'.split())


def rank(domain, values):
    return sorted(values, key=lambda x: hashlib.sha256(f'{SEED}/{domain}/{x}'.encode()).digest())


def plan():
    ids=rank('rows', range(481,rv.EXPECT_CHARTS+1))[:128]
    return {n:('discovery' if i<96 else 'holdout',i) for i,n in enumerate(ids)}


def indexed(record, probe, layer, key):
    result={}
    for _,item in rv._seq_items(record[probe[layer+'_key']])[0]:
        body,meta=rv._unwrap_step(item)
        require(type(meta[key]) is int and meta[key] not in result)
        result[meta[key]]=(body,meta)
    return result


def normalize(name):
    return name if name.endswith('宫') else name+'宫'


def facts(r, ps, layer, topic, meta, dxmeta):
    # Use natal physical branches only; never re-label natal stars as annual stars.
    f=set(); known=set(); name=PALACE.get(topic); by={p['name']:p for p in ps or []}
    # Keep the origin in the token. An age's tai-sui palace is not its natal topic.
    for scope,m,field in [('daxian',dxmeta,'palace'),('liunian',meta if layer=='liunian' else {},'taisuiPalace')]:
        value=m.get(field); b=m.get('taisuiBranch' if scope=='liunian' else 'b')
        if type(b) is int and value in by and by[value]['branch']==b:
            known.add(scope)
            f.add(scope+':palace:'+normalize(value))
            majors=by[value]['majorStars']
            if majors is not None:
                known.add(scope+'_major'); prefix=scope+':major:'+normalize(value)+':'
                f.update(prefix+s for s in majors)
                if len(majors)==2: f.add(prefix+'+'.join(sorted(majors)))
    p=by.get(name); stars=p and p['majorStars']; palace=normalize(name) if name else None
    if stars is not None:
        known.update(('major','sihua'))
        if not stars: f.add(palace+':空宫')
        f.update(palace+':'+s for s in stars)
        if len(stars)==2: f.add(palace+':'+ '+'.join(sorted(stars)))
        b=p['branch']; row=next(x for x in r['flow12'] if x['b']==b)
        for raw in row['major']:
            if raw[-2:] in ('化禄','化权','化科','化忌'): f.add(palace+':'+raw[-2:])
        for field in ('minor','aux','sha'):
            v=row.get(field)
            if isinstance(v,list) and all(isinstance(s,str) and s in AUX for s in v):
                known.add(field)
                prefix={'minor':'minor','aux':'star','sha':'has'}[field]
                f.update(palace+':'+prefix+':'+s for s in v)
        opp=next(x for x in ps if x['branch']==(b+6)%12)
        if not stars and type(p['borrowedFromBranch']) is int and p['borrowedFromBranch']==opp['branch'] and isinstance(p['borrowedMajorStars'],list) and opp['majorStars'] and sorted(p['borrowedMajorStars'])==sorted(opp['majorStars']):
            f.update(palace+':借入:'+s for s in opp['majorStars'])
            known.add('borrowed')
        elif stars: known.add('borrowed')
        for prefix,m,key,bkey in [('daxian',dxmeta,'palace','b'),('liunian',meta if layer=='liunian' else {},'taisuiPalace','taisuiBranch')]:
            branch=m.get(bkey); bound=next((x for x in by.values() if x['branch']==branch),None)
            if type(branch) is int and bound and bound['name']==m.get(key):
                rel={0:'同宫',6:'对宫',4:'三合',8:'三合'}.get((branch-b)%12)
                if rel: f.add(prefix+':'+palace+':'+rel)
    return f,known


def family(feature):
    a=feature.split(':')
    if a[0] in ('liunian','daxian'): return a[0]+'_major' if a[1]=='major' else a[0]
    return {'借入':'borrowed','minor':'minor','star':'aux','has':'sha'}.get(a[1], 'sihua' if a[1].startswith('化') else 'major')


def select(r,n,shard='00'):
    probe=rv.detect_schema(r); slot,_,_=inspect_record(r,probe,set(TOPICS),shard)
    dx=indexed(r,probe,'daxian','step'); ln=indexed(r,probe,'liunian','age')
    groups={j:[] for j in dx}
    for age,(_,m) in ln.items():
        step=m['dxStep']; require(type(step) is int)
        if step in dx: groups[step].append(age)
    eligible=rank(f'{n}/steps',[s for s,g in groups.items() if len(g)>=2]); require(len(eligible)>=2)
    first,second=eligible[:2]; ages=rank(f'{n}/ages',groups[first])[:2]+rank(f'{n}/ages',groups[second])[:1]
    sections=[('natal',0,rv._natal_topics(r,probe['natal_key']),{},{})]
    for s in (first,second):
        body,m=dx[s]; sections.append(('daxian',s,body,m,m))
    for a in ages:
        body,m=ln[a]; sections.append(('liunian',a,body,m,dx[m['dxStep']][1]))
    ps=native(r); rows=[]
    for layer,period,body,meta,dxmeta in sections:
        require(set(body)==set(TOPICS))
        rows.extend((layer,t,period,body[t],*facts(r,ps,layer,t,meta,dxmeta)) for t in TOPICS)
    require(len(rows)==len({r[:3] for r in rows})==78)
    return slot,rows


def unique(pairs):
    out=dict(pairs); require(len(out)==len(pairs)); return out


def study(lines,miner,emit):
    schedule=plan(); waiting={}; seen=set(); counts={s:Counter() for s in ('discovery','holdout')}; size=0
    emit('plan',dict(seed=SEED,one_based=True,exclude_first=480,discovery=96,holdout=32,rows_sha256=hashlib.sha256(json.dumps(list(schedule)).encode()).hexdigest()))
    pending={}; unknown=Counter(); text_bytes=0
    def stage(n,line):
        nonlocal text_bytes
        split,i=schedule[n]; r=json.loads(line,object_pairs_hook=unique); slot,rows=select(r,n)
        require(slot not in seen); seen.add(slot)
        pending[i]=rows
        for layer,t,p,text,features,known in rows:
            text_bytes+=len(text.encode()); require(text_bytes<=CAP)
            families={'major','sihua','borrowed','minor','aux','sha'}
            if layer!='natal': families.update(('daxian','daxian_major'))
            if layer=='liunian': families.update(('liunian','liunian_major'))
            for field in families-known: unknown[split,layer,t,field]+=1

    def submit(split):
        # Miner uses a binary inventory: only compare fully observed families.
        # Incomplete holdout controls are also suppressed in the public cards.
        for i in sorted(pending):
            for layer,t,p,text,features,_ in pending.pop(i):
                complete={f for f in features if not unknown[split,layer,t,family(f)]}
                miner.add(split,i,layer,t,p,text,complete); counts[split][layer]+=1
    for n,line in enumerate(islice(lines,max(schedule)),1):
        if n not in schedule: continue
        require(len(line)<=MAX_LINE)
        if schedule[n][0]=='holdout':
            size+=len(line); require(size<=CAP and len(waiting)<32); waiting[n]=line
        else: stage(n,line)
    submit('discovery')
    require(len(seen)==96 and len(waiting)==32 and sum(counts['discovery'].values())==7488 and not counts['holdout'])
    def inventory(report): return [{k:r[k] for k in ('layer','topic','feature','claim')} for r in report['candidates']]
    miner.freeze(); initial=inventory(miner.report())
    emit('freeze',dict(counts=counts['discovery'],holdout_calls=0,charts=len(seen),staged_bytes=size,candidates=initial))
    for n in sorted(waiting): stage(n,waiting.pop(n))
    submit('holdout')
    require(len(seen)==128 and sum(counts['holdout'].values())==2496)
    report=miner.report(); require(report['complete'] and initial==inventory(report))
    for card in report['candidates']:
        if unknown['holdout',card['layer'],card['topic'],family(card['feature'])]:
            card['holdout']={'status':'unknown_structure'}
    emit('unknown_structure',{'/'.join(k):v for k,v in unknown.items()}); emit('miner',report); emit('counts',counts)


def emit(kind,data):
    # ASCII-only JSONL envelope, reconstructed by concatenating payloads by part.
    payload=json.dumps(data,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)
    parts=[payload[i:i+1800] for i in range(0,len(payload),1800)]
    for i,p in enumerate(parts): print(json.dumps(dict(event=kind,part=i+1,parts=len(parts),payload=p)),flush=True)


def run(path):
    from fe23_semantics import Miner
    require(sys.platform=='linux' and os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('SHARD')=='00')
    start=time.monotonic(); state=HERE/'state/final-edition.json'; _,row,_=manifest(state,'00')
    require(path.stat().st_size==row['target_size'] and digest(path)==row['target_sha256'])
    emit('input',dict(release=488800568,sha256=row['target_sha256'],state_sha256=digest(state),dims_sha256=digest(DIMS),commit=os.environ['GITHUB_SHA']))
    study(rv.stream_lines_local(path),Miner(),emit)
    emit('stage1',dict(elapsed_s=round(time.monotonic()-start,3),peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,requires_manual_acceptance=True))

if __name__=='__main__':
    try: run(Path(sys.argv[1]))
    except Exception: sys.exit('FE23_STAGE1_FAILED')
