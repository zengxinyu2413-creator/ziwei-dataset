"""Repository adapter regression. Never publish raw text, spans, keys or errors."""
import itertools
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
import fe25_run as v25
import fe26_sem as sem
from fe_4g_audit import require
r = v25.r
LAYERS = ('natal','daxian','liunian')


def interval(age):
    if isinstance(age,str):
        m=re.fullmatch(r'(\d{1,3})\s*[-–~至]\s*(\d{1,3})(?:岁)?',age)
        if m: age=list(map(int,m.groups()))
    if isinstance(age,(list,tuple)) and len(age)==2 and all(type(a) is int for a in age) and 0<age[0]<=age[1]: return tuple(age)


def palace(meta, by, branch='b', name='palace'):
    b=meta.get(branch)
    if type(b) is int and b in by and by[b]['name']==meta.get(name): return b


def period(dx,year):
    step=year.get('dxStep'); age=year['age']; require(type(step) is int)
    if step==-1: return None
    require(step in dx)
    meta=dx[step][1]; age_range=interval(meta.get('age'))
    if age_range and age_range[0]<=age<=age_range[1]: return meta


def variables(minor,taisui,annual,other,observed,history,counts):
    # Compare actual periods with different pointers, not two names for one palace.
    if minor is None or taisui is None or minor==taisui or annual is None: return
    for i,(active,fixed) in enumerate(((minor,taisui),(taisui,minor))):
        bucket=history.setdefault((other,i,fixed,annual),{})
        for prior,value in bucket.items():
            if prior!=active: counts[('minor_only','taisui_only')[i]+('_unknown' if not value or not observed else '_same' if value==observed else '_different')]+=1
        bucket[active]=observed


def scan(lines,n,shard):
    c=Counter(); seen=set(); legacy=Counter(); cards=r.cards()
    for seq,line in enumerate(lines,1):
        require(seq<=n); rec=json.loads(line,object_pairs_hook=r.old.unique); probe=r.rv.detect_schema(rec)
        slot,_,_=r.old.inspect_record(rec,probe,r.TOPICS,shard); require(slot not in seen); seen.add(slot)
        r.recheck(rec,seq,cards,legacy,shard)
        dx=r.old.indexed(rec,probe,'daxian','step'); years=r.old.indexed(rec,probe,'liunian','age'); by={p['branch']:p for p in r.native(rec) or ()}; history={}
        def visit(layer,body,limit=None,year=None):
            for topic,text in body.items():
                c[layer+'_segments']+=1
                if limit is not None:
                    target=r.old.PALACE.get(topic); lb=palace(limit,by); stem=limit.get('stemName',limit.get('stem')); ha=limit.get('sihua',limit.get('siHua'))
                    bound=(interval(limit.get('age')) is not None and type(limit.get('step')) is int and lb is not None and target in {p['name'] for p in by.values()})
                    c[layer+('_limit_coordinates_known' if bound else '_limit_coordinates_unknown')]+=1
                    if layer=='daxian':
                        full=bound and stem in tuple('甲乙丙丁戊己庚辛壬癸') and r.annual({'taisuiSihua':ha},r.v23.STARS) is not None
                        c['daxian_full' if full else 'daxian_incomplete']+=1
                observations=evaluate(rec,by,layer,topic,text,limit,year,c)
                if year and limit:
                    annual=r.annual(year,r.v23.STARS); variables(palace(year,by),palace(year,by,'taisuiBranch','taisuiPalace'),annual,(limit['step'],topic),observations,history,c)
        visit('natal',r.rv._natal_topics(rec,probe['natal_key']))
        for body,m in dx.values(): visit('daxian',body,m)
        for _,(body,m) in sorted(years.items()): visit('liunian',body,period(dx,m),m)
    require(len(seen)==n and legacy['rechecked']==n and all(c[l+'_segments']==n*k for l,k in zip(LAYERS,(13,156,1560))))
    c['charts']=n;c['v25_rechecked']=legacy['rechecked'];return c


def atom_value(atom,by,layer,topic,limit,year):
    scope=atom.get('layer'); typ=atom.get('type'); star=atom.get('star'); anchors={p['name']:b for b,p in by.items()}; ming=anchors.get('命宫')
    if ming is None or (scope!=layer and not (layer=='liunian' and scope in ('xiaoxian','taisui'))): return None
    if scope=='natal': anchor=ming
    elif scope=='daxian': anchor=palace(limit or {},by)
    elif scope=='xiaoxian': anchor=palace(year or {},by)
    elif scope=='taisui': anchor=palace(year or {},by,'taisuiBranch','taisuiPalace')
    else: anchor=None
    if typ=='sihua':
        # Never strip an explicit landing palace from a transformation guard.
        if atom.get('palace') is not None: return None
        if scope in ('liunian','taisui') and year:
            h=r.annual(year,r.v23.STARS)
        elif scope=='daxian' and limit and anchor is not None:
            h=r.annual({'taisuiSihua':limit.get('sihua')},r.v23.STARS) if limit.get('stem') in tuple('甲乙丙丁戊己庚辛壬癸') else None
        else: h=None
        return None if h is None else (star,'化'+atom['transform']) in h
    p=atom.get('palace'); p=p if p in anchors else (p[:-1] if p and p.endswith('宫') else None)
    if p not in anchors or anchor is None or star not in r.v23.STARS: return None
    b=(anchor+anchors[p]-ming)%12
    if typ=='borrowed_star':
        a=by[b]; src=by[(b+6)%12]['majorStars']; z=a.get('borrowedMajorStars');
        if a['majorStars']==[] and src and isinstance(z,list) and set(z)==set(src) and a.get('borrowedFromBranch')==(b+6)%12: return star in z
        return None
    if typ!='palace_star': return None
    stars=by[b]['majorStars'];return None if stars is None or star not in MAJORS else star in stars


MAJORS=set('紫微 天机 太阳 武曲 天同 廉贞 天府 太阴 贪狼 巨门 天相 天梁 七杀 破军'.split())

def evaluate(rec,by,layer,topic,text,limit,year,c):
    outcomes=set();
    for q in sem.parse(text,layer,topic):
        lo,hi=q['span'];require(0<=lo<hi<=len(text));conds=q['condition']; exc=q['exception'];
        outcomes.add((q['subject'],q['predicate'],q['polarity'],q['modality'],json.dumps([conds,exc,q['condition_kind'],q.get('qualifiers')],sort_keys=True)))
        c[layer+'_claims']+=1
        if not conds or not by or topic not in r.old.PALACE: continue
        if layer=='daxian' and (not interval(limit.get('age')) or palace(limit,by) is None): continue
        if layer=='liunian' and (not limit or None in (palace(year,by),palace(year,by,'taisuiBranch','taisuiPalace'))): continue
        vals=[atom_value(a,by,layer,topic,limit,year) for a in conds+exc];
        if None in vals: continue
        facts=[dict(a,present=v) for a,v in zip(conds+exc,vals)]; result=sem.match_facts(q,facts)
        if all(vals[:len(conds)]) and exc and all(vals[len(conds):]) and result is False: c['exception_block']+=1
        if not all(vals[:len(conds)]) and result is False: c['observed_reverse']+=1
        if result is not True: continue
        c[layer+'_bound']+=1
        if exc: c['exception_clear']+=1
        if q['polarity']=='negative': c['negative_bound']+=1
        # These probes are explicitly counterfactual on a real parsed guard;
        # neither is counted as observed reverse or exception evidence.
        if q['condition_kind']=='necessary' and all(sem.match_facts(q,[f for f in facts if any(f.get(k)!=v for k,v in a.items())]) is not True for a in conds): c['necessary_deletion']+=1
        if all(sem.match_facts(q,[dict(f,layer='natal' if layer!='natal' else 'liunian') for f in facts]) is not True for _ in (0,)): c['wrong_layer_withdrawal']+=1
    return frozenset(outcomes)


def gate(c):
    return (all(c[k]>0 for k in [*(l+'_bound' for l in LAYERS),'daxian_full','negative_bound','exception_clear','exception_block','observed_reverse','necessary_deletion','wrong_layer_withdrawal']) and all(c[s+'_same']+c[s+'_different']>0 for s in ('minor_only','taisui_only')))


def run():
    shard=os.environ['SHARD']; require(re.fullmatch(r'(?:01|1[2-9]|[2-4]\d|5[0-8])',shard) and sys.platform=='linux' and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ['GITHUB_REPOSITORY']==v25.REPO and os.environ['GITHUB_REF']=='refs/heads/main' and os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch')
    path=Path(os.environ['RUNNER_TEMP'])/'fe26'/(shard+'.zst'); repo,row,_=r.old.manifest(r.old.HERE/'state/final-edition.json',shard)
    require(repo==v25.REPO and path.is_file() and not path.is_symlink() and not (path.stat().st_mode&0o077) and path.stat().st_size==row['target_size'] and r.old.digest(path)==row['target_sha256'] and r.old.digest(r.old.DIMS)==r.frozen()['source']['dims_sha256'])
    n=32 if shard=='01' else 8640
    with __import__('contextlib').closing(r.lines(path)) as stream: c=scan(itertools.islice(stream,n) if shard=='01' else stream,n,shard)
    ok=gate(c);print('FE26_RECEIPT '+json.dumps(dict(shard=shard,commit=os.environ['GITHUB_SHA'],run=os.environ['GITHUB_RUN_ID'],attempt=os.environ['GITHUB_RUN_ATTEMPT'],real=dict(c),passed=ok),sort_keys=True),flush=True)
    return 0 if ok else 2


if __name__=='__main__':
    try: status=run()
    except Exception: sys.exit('FE26_FAILED verification_or_schema')
    sys.exit(status)
