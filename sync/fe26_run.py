"""Repository adapter regression. Never publish raw text, spans, keys or errors."""
import itertools
import random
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


TOPIC_PALACE = {**r.old.PALACE, 'family':'兄弟'}

def topic_branch(topic,anchor,by):
    name=TOPIC_PALACE.get(topic)
    if anchor not in by or name not in v25.PALACES: return None
    branch=(anchor-v25.PALACES.index(name))%12
    return branch if branch in by else None

STEMS = '甲乙丙丁戊己庚辛壬癸'
# Renhuai123/ziwei-doushu@9789a8c63ca293c690792e5109df8c43b4f735e0:
# lib/ziwei/sihua.ts:49-67 selects the natal palace by actual branch;
# constants.ts:47-58 is ordered Lu/Quan/Ke/Ji. This is a version model,
# not an observed FE limit field or evidence of the FE writer's call graph.
ROWS = tuple(x.split() for x in ('廉贞 破军 武曲 太阳','天机 天梁 紫微 太阴','天同 天机 文昌 廉贞','太阴 天同 天机 巨门','贪狼 太阴 右弼 天机','武曲 贪狼 天梁 文曲','太阳 武曲 太阴 天同','巨门 太阳 文曲 文昌','天梁 紫微 左辅 武曲','破军 巨门 太阴 贪狼'))
UNKNOWN = (None,None,'unknown')

def verified_stems(years):
    """Cross-check tagged rows against independent, ordered FE annual metadata.
    This checks the table, not a claim that a limit contains an annual field.
    One contradiction invalidates the whole stem, regardless of later repeats.
    """
    ok=set(); bad=set()
    for m in years:
        name=m.get('taisuiStemName'); i=m.get('taisuiStem')
        if type(i) is not int or not 0<=i<10 or name!=STEMS[i]:
            if type(i) is int and 0<=i<10: bad.add(i)
            if name in tuple(STEMS): bad.add(STEMS.index(name))
        elif m.get('taisuiSihua')==ROWS[i]: ok.add(i)
        else: bad.add(i)
    return ok-bad

def limit_profile(rec,meta,by):
    j=rec.get('jz'); b=palace(meta,by)
    if rec.get('engine')!='ouranic-v3.2' or type(j) is not int or not 0<=j<60 or b is None: return UNKNOWN
    if 'jzName' in rec and rec['jzName']!=STEMS[j%10]+'子丑寅卯辰巳午未申酉戌亥'[j%12]: return UNKNOWN
    # Five Tigers starts at Yin (branch 2), not at Zi, or at step zero.
    i=(2*(j%5)+2+(b-2)%12)%10
    if i not in rec.get('verified_stems',()): return UNKNOWN
    for k in ('stem','stemName'):
        if k in meta and not (meta[k]==STEMS[i] or type(meta[k]) is int and meta[k]==i): return UNKNOWN
    for k in ('sihua','siHua'):
        if k in meta and meta[k]!=ROWS[i]: return UNKNOWN
    direct=any(k in meta for k in ('stem','stemName')) and any(k in meta for k in ('sihua','siHua'))
    return STEMS[i],r.annual({'taisuiSihua':ROWS[i]},r.v23.STARS),'observed' if direct else 'version_derived'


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


def scan(lines,n,shard,audit=None,prior=None,offset=0):
    c=Counter(); seen=set(); legacy=Counter(); cards=r.cards()
    frozen=frozenset((l,t,q) for l,t,_,q in cards)
    for seq,line in enumerate(lines,1):
        require(seq<=n); rec=json.loads(line,object_pairs_hook=r.old.unique); probe=r.rv.detect_schema(rec)
        slot,_,_=r.old.inspect_record(rec,probe,r.TOPICS,shard); require(slot not in seen); seen.add(slot)
        if prior is not None:
            require(slot not in prior); prior.add(slot)
        r.recheck(rec,offset+seq,cards,legacy,shard)
        dx=r.old.indexed(rec,probe,'daxian','step'); years=r.old.indexed(rec,probe,'liunian','age'); by={p['branch']:p for p in r.native(rec) or ()}; history={}
        for raw in rec.get('flow12',[]):
            if raw['b'] in by:
                for key in ('sha','lucky'): by[raw['b']][key]=star_group(raw.get(key))
        # Separate model inputs; never attach computed fields to FE records.
        model={k:rec[k] for k in ('engine','jz','jzName','refSolar') if k in rec}
        model['verified_stems']=verified_stems(m for _,m in years.values())
        profiles={k:limit_profile(model,m,by) for k,(_,m) in dx.items()}
        if audit is not None: audit.add_chart(model,by,dx,years,slot)
        rng=random.Random((offset+seq)*1009+int(shard))
        def visit(layer,body,limit=None,year=None):
            for topic,text in body.items():
                c[layer+'_segments']+=1
                anchor=(rec.get('mingBranch') if layer=='natal' else palace(limit or {},by) if layer=='daxian' else palace(year or {},by))
                target=topic_branch(topic,anchor,by)
                c[layer+('_topic_bound' if target is not None else '_topic_unknown')]+=1
                if limit is not None:
                    lb=palace(limit,by)
                    bound=(interval(limit.get('age')) is not None and type(limit.get('step')) is int and topic_branch(topic,lb,by) is not None)
                    c[layer+('_limit_coordinates_known' if bound else '_limit_coordinates_unknown')]+=1
                    if layer=='daxian':
                        source=profiles[limit['step']][2] if bound else 'unknown'
                        full=source!='unknown'; c['daxian_binding_'+source]+=1
                        c['daxian_full' if full else 'daxian_incomplete']+=1
                before=tuple(c[layer+'_'+k] for k in ('claims','chart_comparable_claims','bound'))
                if audit is not None and hasattr(audit,'inspect') and layer in ('natal','daxian'):
                    audit.inspect(text,layer,topic,model,by,limit,c)
                observations=evaluate(model,by,layer,topic,text,limit,year,c,frozen)
                category=next((tag for i,k,tag in ((2,'bound','bound'),(1,'chart_comparable_claims','guard_not_met'),(0,'claims','unbound_claim')) if c[layer+'_'+k]>before[i]),'unparsed')
                if rng.randrange(32)==0: c['random_'+layer+'_'+category]+=1
                if re.search('除非|例外|除外',text): c['exception_stratum_'+layer+'_'+category]+=1
                if year and limit:
                    annual=r.annual(year,r.v23.STARS); variables(palace(year,by),palace(year,by,'taisuiBranch','taisuiPalace'),annual,(limit['step'],topic),observations,history,c)
        visit('natal',r.rv._natal_topics(rec,probe['natal_key']))
        for body,m in dx.values(): visit('daxian',body,m)
        for _,(body,m) in sorted(years.items()): visit('liunian',body,period(dx,m),m)
    require(len(seen)==n and legacy['rechecked']==n and all(c[l+'_segments']==n*k for l,k in zip(LAYERS,(13,156,1560))))
    for layer in LAYERS:
        for key in ('independent_success','frozen_hit','new_readable','unknown_segments','behavior_premise_claims','chart_comparable_claims','behavior_chart_comparable'):
            c.setdefault(layer+'_'+key,0)
        require(c[layer+'_independent_success']==c[layer+'_frozen_hit']+c[layer+'_new_readable'])
    for key,v in legacy.items():
        if isinstance(key,tuple) and key[0]=='card': c['legacy_'+key[2]+'_'+key[3]]+=v
    c['charts']=n;c['v25_rechecked']=legacy['rechecked'];return c


SHA=set('擎羊 陀罗 火星 铃星 地空 地劫'.split())
NAME=re.compile(r'([^()（）]+)(?:\([庙旺得利平不陷闲]\)|（[庙旺得利平不陷闲]）)?')

def star_group(row):
    if not isinstance(row,list): return None
    names=[]
    for s in row:
        m=NAME.fullmatch(s) if isinstance(s,str) else None
        if not m or m[1] not in r.v23.STARS or m[1] in names: return None
        names.append(m[1])
    return names

def seated(p,star):
    group='majorStars' if star in MAJORS else 'sha' if star in SHA else 'lucky' if star in ('左辅','右弼','文昌','文曲','天魁','天钺','禄存','天马') else None
    stars=p.get(group)
    return None if stars is None else star in stars

PALACE_ALIASES = {'事业':'官禄','交友':'仆役'}

def atom_value(atom,by,layer,topic,limit,year,rec=None):
    scope=atom.get('layer'); typ=atom.get('type'); star=atom.get('star'); anchors={p['name']:b for b,p in by.items()}; ming=anchors.get('命宫')
    if ming is None or (scope!=layer and not (layer=='liunian' and scope in ('xiaoxian','taisui'))): return None
    if scope=='natal': anchor=ming
    elif scope=='daxian': anchor=palace(limit or {},by)
    elif scope in ('xiaoxian','liunian'): anchor=palace(year or {},by)
    elif scope=='taisui': anchor=palace(year or {},by,'taisuiBranch','taisuiPalace')
    else: anchor=None
    p=atom.get('palace'); name=p if p in anchors else (p[:-1] if p and p.endswith('宫') else None)
    name=PALACE_ALIASES.get(name,name)
    b=(anchor+anchors[name]-ming)%12 if name in anchors and anchor is not None else None
    if typ=='sihua':
        if scope in ('liunian','taisui') and year:
            h=r.annual(year,r.v23.STARS)
        elif scope=='daxian' and limit and anchor is not None:
            h=limit_profile(rec or {},limit,by)[1]
        elif scope=='natal' and (rec or {}).get('engine')=='ouranic-v3.2' and type(rec.get('jz')) is int and 0<=rec['jz']<60 and rec['jz']%10 in rec.get('verified_stems',()):
            h=r.annual({'taisuiSihua':ROWS[rec['jz']%10]},r.v23.STARS)
        else: h=None
        if h is None or p and b not in by: return None
        mapped=(star,'化'+atom['transform']) in h
        return mapped if not p or not mapped else seated(by[b],star)
    if b not in by: return None
    if typ=='palace_empty': return None if by[b]['majorStars'] is None else by[b]['majorStars']==[]
    if star not in r.v23.STARS: return None
    if typ=='borrowed_star':
        a=by[b]; opp=(b+6)%12; src=by.get(opp,{}).get('majorStars'); z=a.get('borrowedMajorStars')
        if atom.get('source')!='opposite': return None
        if a['majorStars'] and z is None and a.get('borrowedFromBranch') is None: return False
        if a['majorStars']==[] and src is not None:
            if isinstance(z,list) and sorted(z)==sorted(src) and type(a.get('borrowedFromBranch')) is int and a['borrowedFromBranch']==opp: return star in z
            # Tagged algorithm.ts:604-615. A projection, not an FE borrowed list.
            if z is None and a.get('borrowedFromBranch') is None and (rec or {}).get('engine')=='ouranic-v3.2': return star in src
        return None
    offsets={'palace_star':(0,), 'opposite_star':(6,), 'trine_star':(0,4,8),'sanfang_sizheng_star':(0,4,6,8)}.get(typ)
    if offsets is None: return None
    if any((b+i)%12 not in by for i in offsets): return None
    vals=[seated(by.get((b+i)%12,{}),star) for i in offsets]
    return True if True in vals else None if None in vals else False


MAJORS=set('紫微 天机 太阳 武曲 天同 廉贞 天府 太阴 贪狼 巨门 天相 天梁 七杀 破军'.split())

ORDINAL=re.compile(r'第([一二三四五六七八九十]+)年（(\d{4})\s*年）整体偏向[^。；！？\n]{0,64}，$')

def heading_bound(text,start,rec,year):
    # A forecast in year two of a multi-year paragraph is not evidence
    # about the record's indexed age. Never bind it by array position.
    heading=ORDINAL.search(text[max(0,start-100):start])
    if not heading: return True
    if heading[1]!='一' or not year: return False
    j=rec.get('jz'); age=year.get('age'); ref=rec.get('refSolar')
    if type(j) is not int or type(age) is not int or not isinstance(ref,str) or not re.match(r'^\d{4}-',ref): return False
    solar=int(ref[:4]); births=[y for y in (solar-1,solar) if (y-4)%60==j]
    return len(births)==1 and births[0]+age-1==int(heading[2])

def evaluate(rec,by,layer,topic,text,limit,year,c,frozen=frozenset()):
    outcomes=set(); parsed=False
    for q in sem.parse(text,layer,topic):
        lo,hi=q['span'];require(0<=lo<hi<=len(text));conds=q['condition']; exc=q['exception'];
        parsed=True; c[layer+'_claims']+=1; c[layer+'_independent_success']+=1
        key=(q['predicate'],q['subject'],q['modality'],'none',q['polarity']=='negative')
        hit=not (conds or exc or q.get('qualifiers')) and (layer,topic,key) in frozen
        c[layer+('_frozen_hit' if hit else '_new_readable')]+=1
        behavior=any(a.get('type')=='behavior' for a in conds+exc)
        if behavior: c[layer+'_behavior_premise_claims']+=1
        if not heading_bound(text,lo,rec,year):
            c[layer+'_ordinal_unbound']+=1; continue
        outcomes.add((q['subject'],q['predicate'],q['polarity'],q['modality'],json.dumps([conds,exc,q['condition_kind'],q.get('qualifiers')],sort_keys=True)))
        if not (conds or exc) or not by or topic not in TOPIC_PALACE: continue
        if re.search('例如|举例|示例|比如|假设|譬如|比方|打个比方',text): continue
        if layer=='daxian' and (not limit or not interval(limit.get('age')) or palace(limit,by) is None): continue
        if layer=='liunian' and (not limit or None in (palace(year,by),palace(year,by,'taisuiBranch','taisuiPalace'))): continue
        atoms=conds+exc
        vals=[atom_value(a,by,layer,topic,limit,year,rec) for a in atoms]
        # Supplemental accounting only. A default anchor is not a textual reference.
        if layer=='liunian':
            if any(a.get('layer')=='liunian' and a.get('palace') for a in atoms):
                c['b21_annual_default_anchor']+=1
            if any(a.get('layer') in ('xiaoxian','taisui') for a in atoms):
                c['b21_annual_explicit_route_atom']+=1
        if None in vals:
            c[layer+('_b21_nonchart_atom' if any(a['type'] in ('behavior','situation') for a in atoms)
                     else '_b21_fact_unresolved')]+=1
            continue
        # Re-evaluate without model inputs: separate relations supported by
        # FE structure alone from those that need the tagged version model.
        derived=any(atom_value(a,by,layer,topic,limit,year) is None and not
                    (a['type']=='sihua' and a['layer']=='daxian' and
                     limit_profile(rec,limit,by)[2]=='observed') for a in atoms)
        c[layer+('_version_derived_comparable' if derived else '_observable_comparable')]+=1
        c[layer+'_chart_comparable_claims']+=1
        if behavior: c[layer+'_behavior_chart_comparable']+=1
        facts=[dict(a,present=v) for a,v in zip(conds+exc,vals)]; result=sem.match_facts(q,facts)
        if not conds:
            c['exception_only_block' if result is False else 'exception_only_clear']+=1; continue
        if all(vals[:len(conds)]) and exc and all(vals[len(conds):]) and result is False: c['exception_block']+=1
        if not all(vals[:len(conds)]) and result is False:
            # Preserve legacy counters. Neither bucket observes the opposite outcome.
            c['version_derived_reverse' if derived else 'observed_reverse']+=1
            c[layer+('_b21_guard_false_exception_active' if exc and all(vals[len(conds):])
                     else '_b21_guard_false_other')]+=1
        if result is not True: continue
        c[layer+'_bound']+=1
        if layer=='natal': c['natal_form_'+q['condition_kind']]+=1
        if layer=='daxian' and type(limit.get('step')) is int and limit_profile(rec,limit,by)[2]!='unknown': c['daxian_step_condition']+=1
        if exc: c['exception_clear']+=1
        if q['polarity']=='negative': c['negative_bound']+=1
        # These probes are explicitly counterfactual on a real parsed guard;
        # neither is counted as observed reverse or exception evidence.
        if q['condition_kind']=='necessary' and all(sem.match_facts(q,[f for f in facts if any(f.get(k)!=v for k,v in a.items())]) is not True for a in conds): c['necessary_deletion']+=1
        if all(sem.match_facts(q,[dict(f,layer='natal' if a['layer']!='natal' else 'liunian') if {k:v for k,v in f.items() if k!='present'}==a else f for f in facts]) is not True for a in conds): c['wrong_layer_withdrawal']+=1
        if all(sem.match_facts(q,[{k:v for k,v in f.items() if k!='layer'} if {k:v for k,v in f.items() if k!='present'}==a else f for f in facts]) is not True for a in conds): c['scope_removal_withdrawal']+=1
    if not parsed: c[layer+'_unknown_segments']+=1
    return frozenset(outcomes)


def gate(c):
    return (all(c[k]>0 for k in [*(l+'_bound' for l in LAYERS),'daxian_full','negative_bound','exception_clear','exception_block','observed_reverse','necessary_deletion','wrong_layer_withdrawal','scope_removal_withdrawal']) and all(c[s+'_same']+c[s+'_different']>0 for s in ('minor_only','taisui_only')))


def run():
    shard=os.environ['SHARD']; require(re.fullmatch(r'(?:01|1[2-9]|[2-4]\d|5[0-8])',shard) and sys.platform=='linux' and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ['GITHUB_REPOSITORY']==v25.REPO and os.environ['GITHUB_REF']=='refs/heads/main' and os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch')
    path=Path(os.environ['RUNNER_TEMP'])/'fe26'/(shard+'.zst'); repo,row,_=r.old.manifest(r.old.HERE/'state/final-edition.json',shard)
    require(repo==v25.REPO and path.is_file() and not path.is_symlink() and not (path.stat().st_mode&0o077) and path.stat().st_size==row['target_size'] and r.old.digest(path)==row['target_sha256'] and r.old.digest(r.old.DIMS)==r.frozen()['source']['dims_sha256'])
    from fe261_campaign import execute
    with __import__('contextlib').closing(r.lines(path)) as stream: return execute(stream,shard,row['target_sha256'])


if __name__=='__main__':
    try: status=run()
    except Exception: sys.exit('FE26_FAILED verification_or_schema')
    sys.exit(status)
