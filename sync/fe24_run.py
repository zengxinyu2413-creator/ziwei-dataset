"""FE-00 corpus associations only. No individual chart, prose or semantic key is emitted."""
import hashlib
import io
import json
import os
import resource
import sys
import time
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import islice
from pathlib import Path

import fe23_sample as old
import fe23_semantics as v23
from fe_4g_native import native, STAR
from fe_4g_audit import require, rv
import fe24_sem as sem
from fe24_sem import extract

# Public summary never copies arbitrary analyzer strings. New predicates remain
# analyzable for exact pair comparisons but have one bounded summary bucket.
PREDICATES=frozenset(sem.PRED.values()) | frozenset(v23.ACTION.values()) | {p for p,_ in sem.EVENT.values()}

PREDICATES |= {"additional_major_"+k for k in sem.SHIFTS.values()}|{"estrangement","many_obstacles"}
FROZEN = old.HERE/'state/fe24_frozen.json'
PIN = '2ee7049f8f237cf1854cc239222b1b5be6295917a56302b0a88fdebdc85aa0c3'
ARMS = ('present','control','unknown_structure')
OUT = ('unknown','support','opposed','mixed')
HUA = ('化禄','化权','化科','化忌')
TOPICS = frozenset(old.TOPICS)
N = rv.EXPECT_CHARTS


def frozen():
    raw=FROZEN.read_bytes(); require(hashlib.sha256(raw).hexdigest()==PIN)
    return json.loads(raw)


def cards():
    result=[]
    for r in frozen()['cards']:
        c=r['claim']; q=(c['predicate'],c['object'],c['modality'],c['condition'],c['polarity']=='negated')
        result.append((r['layer'],r['topic'],r['feature'],q))
    require(len(set(result))==len(result)==22)
    return result


def untouched():
    prev=old.plan(); require(hashlib.sha256(json.dumps(list(prev)).encode()).hexdigest()==frozen()['plan']['rows_sha256'])
    return set(range(481,N+1))-prev.keys()


def transforms(raw):
    if not isinstance(raw,list): return None
    names=set(); bound=set()
    for s in raw:
        m=STAR.fullmatch(s) if type(s) is str else None
        if not m or m[1] in names: return None
        names.add(m[1]); suffix=s[-2:]
        if suffix in HUA: bound.add((m[1],suffix))
    return bound


def annual(meta,stars):
    # Ordered tai-sui lu/quan/ke/ji belongs to four specific stars, not
    # four independent palace flags. An absent/ambiguous mapping is unknown.
    row=meta.get('taisuiSihua')
    if stars is None or not isinstance(row,list) or len(row)!=4 or not all(type(s) is str and s in v23.STARS for s in row) or len(set(row))!=4: return None
    return frozenset((s,h) for s,h in zip(row,HUA) if s in stars)


def checked_extract(text):
    a=set()
    for i,q in enumerate(extract(text)):
        require(i<8192 and type(q) is tuple and len(q)==5 and all(type(x) is str and len(x)<=80 for x in q[:4]) and type(q[-1]) is bool)
        a.add(q)
    return frozenset(a)

# Cache only short complete segments, never truncated text or unbounded keys.
short_extract=lru_cache(maxsize=4096)(checked_extract)
def semantic(text): return short_extract(text) if len(text)<=2048 else checked_extract(text)


def historical(text):
    # Reuse the unchanged parser, coordination and neighbouring-sentence veto.
    m=v23.Miner(); m.add('discovery',0,'liunian','love',1,text,set())
    return m._data['discovery'].cells['liunian','love'][1].claims.keys()


def feature_arm(f,features,known):
    if f in features: return 'present'
    parts=f.split(':'); family=old.family(f)
    if len(parts)==4 and parts[1]=='major' and parts[0] in known:
        if ':'.join((parts[0],'palace',parts[2])) not in features: return 'control'
    # V23 relation tokens were emitted only after BOTH ends had parsed majors.
    if parts[-1] in ('对宫','同宫','三合') and 'major' not in known: return 'unknown_structure'
    return 'control' if family in known else 'unknown_structure'


def recheck(record,n,inventory,counts,shard='00'):
    _,rows=old.select(record,n,shard)  # original hash ranking of actual steps and ages
    index=defaultdict(list)
    for i,(layer,t,f,q) in enumerate(inventory): index[layer,t].append((i,f,q))
    states=[{} for _ in inventory]
    for layer,t,_,text,features,known in rows:
        relevant=index.get((layer,t))
        if not relevant: continue
        hits=historical(text)
        for i,f,q in relevant:
            arm=feature_arm(f,features,known)
            direction=int(q in hits) | (2*((*q[:-1],not q[-1]) in hits))
            states[i][arm]=states[i].get(arm,0)|direction
    for i,d in enumerate(states):
        require(d); counts['membership',i,'present' if 'present' in d else 'unknown_structure' if 'unknown_structure' in d else 'control']+=1
        for arm,bits in d.items(): counts['card',i,arm,OUT[bits]]+=1
    counts['rechecked']+=1


def analyze(rec,n,recheck_it,parse,counts,inventory,shard='00',observe=None,contrast=None):
    probe=rv.detect_schema(rec); slot,_,_=old.inspect_record(rec,probe,TOPICS,shard)
    dx=old.indexed(rec,probe,'daxian','step'); years=old.indexed(rec,probe,'liunian','age')
    ps=native(rec); majors={p['name']:p['majorStars'] for p in ps or []}
    natal_bound={p['palace']:transforms(p.get('major')) for p in rec['flow12']} if ps else {}
    last={}; total=0
    compare=contrast(rec,ps,dx) if contrast else None
    def visit(layer,body,age=0,step=-1,meta=None):
        nonlocal total
        for t,text in body.items():
            require(type(text) is str and 0<len(text)<=1<<20)
            hits=parse(text); total+=1
            if observe and layer=='natal': observe(t,text,n)
            if compare and layer=='liunian': compare(t,age,step,meta,hits)
            if hits:
                counts['classified',layer,t]+=1
                counts['templates_in_segments',layer,t]+=len(hits)
                for p,obj,mode,cond,neg in hits:
                    counts["template",layer,t,p,obj,mode,cond,"neg" if neg else "pos"]+=1
                    counts['predicate',layer,p if p in PREDICATES else 'other','neg' if neg else 'pos']+=1
            if layer!='liunian' or step<0: continue
            palace=old.PALACE.get(t); bound=annual(meta,majors.get(palace)); key=step,t
            if key in last:
                oldage,prior,oldbound=last[key]; require(oldage<age)
                exposure='unbound' if oldbound is None or bound is None else 'changed' if oldbound!=bound else 'same'
                result='unparsed' if not prior or not hits else 'same' if prior==hits else 'different'
                counts['pair',t,exposure,result]+=1
            last[key]=age,hits,bound
            if hits and bound:
                # Same physical star, separately bound natal and annual transforms.
                for s,h in bound:
                    counts['annual',t,s,h]+=1
                    if (s,h) in (natal_bound.get(palace) or ()):
                        counts['same_transform',t,s,h]+=1
    visit('natal',rv._natal_topics(rec,probe['natal_key']))
    for body,_ in dx.values(): visit('daxian',body)
    for age,(body,m) in sorted(years.items()):
        step=m['dxStep']; require(type(step) is int and (step==-1 or step in dx))
        visit('liunian',body,age,step,m)
    require(total==rv.SEG_PER_CHART); counts['segments']+=total; counts['charts']+=1
    if recheck_it: recheck(rec,n,inventory,counts,shard)
    return slot


@lru_cache(maxsize=1)
def allowlist():
    keys={'charts','segments','rechecked','elapsed_s','peak_rss_kib','qualified'}
    keys.update((k,l,t) for k in ('classified','templates_in_segments') for l in old.LAYERS for t in TOPICS)
    keys.update(('predicate',l,p,n) for l in old.LAYERS for p in PREDICATES|{'other'} for n in ('neg','pos'))
    keys.update(('membership',i,a) for i in range(22) for a in ARMS)
    keys.update(('card',i,a,o) for i in range(22) for a in ARMS for o in OUT)
    keys.update(('qualifies',i) for i in range(22))
    keys.update(('pair',t,e,r) for t in TOPICS for e in ('unbound','same','changed') for r in ('unparsed','same','different'))
    keys.update((k,t,s,h) for k in ('annual','same_transform') for t in TOPICS for s in v23.STARS if STAR.fullmatch(s) for h in HUA)
    return keys


OBJECTS=set(sem.AREAS.values())|set(sem.KIN.values())|{o for _,o in sem.EVENT.values()}
OBJECTS |= {d+"."+o for d in v23.DOMAIN.values() for o in OBJECTS}
CONDITIONS={"none"}|{":".join((k,s,p)) for k in ("sits","not_sits") for s in v23.STARS for p in v23.PALACES}
def safe_template(k):
    return (type(k) is tuple and len(k)==8 and k[0]=="template" and k[1] in old.LAYERS and k[2] in TOPICS and k[3] in PREDICATES and k[4] in OBJECTS and k[5] in set(v23.MOD.values())|{"asserted"} and k[6] in CONDITIONS and k[7] in ("pos","neg"))

def public(counts):
    require(all((k in allowlist() or safe_template(k)) and type(v) is int and 0<=v<=2**48 for k,v in counts.items()))
    return {'/'.join(map(str,k)) if isinstance(k,tuple) else k:v for k,v in counts.items()}


def qualify(c):
    for i in range(22):
        a,b=([c['card',i,arm,o] for o in OUT] for arm in ARMS[:2]); na,nb=sum(a),sum(b)
        ok=min(a[1],nb)>=2 and a[1]*nb>b[1]*na and a[1]>a[2]+a[3]
        c['qualifies',i]=int(ok); c['qualified']+=int(ok)
        require(sum(c['membership',i,arm] for arm in ARMS)==c['rechecked'])


def lines(path):
    import zstandard as zstd
    with path.open('rb') as f, zstd.ZstdDecompressor(max_window_size=1<<27).stream_reader(f,read_across_frames=True) as z, io.BufferedReader(z) as buf:
        while line:=buf.readline(old.MAX_LINE+1):
            require(len(line)<=old.MAX_LINE); yield line


def run(path):
    require(sys.platform=='linux' and os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('GITHUB_REPOSITORY')=='zengxinyu2413-creator/ziwei-dataset' and os.getenv('GITHUB_REF')=='refs/heads/main' and os.getenv('SHARD')=='00')
    start=time.monotonic(); state=old.HERE/'state/final-edition.json'; pin=frozen()['source']; _,r,_=old.manifest(state,'00')
    private=Path(os.environ['RUNNER_TEMP']).resolve()/'fe24'
    require(path.resolve()==private/'00.zst' and not path.is_symlink() and path.is_file() and not (private.stat().st_mode & 0o077) and not (path.stat().st_mode & 0o077))
    require(old.digest(state)==pin['state_sha256'] and old.digest(old.DIMS)==pin['dims_sha256'] and path.stat().st_size==r['target_size'] and old.digest(path)==r['target_sha256']==pin['sha256'])
    inventory=cards(); eligible=untouched(); require(len(eligible)==8032)
    # First 32 untouched physical rows. The pilot is repeated, never added to the full totals.
    pilot=set(sorted(eligible)[:32]); elapsed=lambda:time.monotonic()-start
    for stage in ('pilot','full'):
        c=Counter(); seen=set(); began=None
        for n,line in enumerate(islice(lines(path),max(pilot) if stage=='pilot' else N+1),1):
            if stage=='pilot' and n not in pilot: continue
            if began is None: began=time.monotonic()
            require(n<=N and elapsed()<19400)
            slot=analyze(json.loads(line,object_pairs_hook=old.unique),n,n in eligible,semantic,c,inventory)
            require(slot not in seen); seen.add(slot)
            rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; require(rss<1200000)
            if c['charts']%128==0: old.emit('progress',public(Counter(charts=c['charts'],segments=c['segments'],peak_rss_kib=rss,elapsed_s=int(elapsed()))))
        expected=32 if stage=='pilot' else N
        require(len(seen)==c['charts']==expected and c['segments']==expected*1729 and c['rechecked']==(32 if stage=='pilot' else len(eligible)))
        qualify(c); c.update(elapsed_s=int(elapsed()),peak_rss_kib=rss); report=public(c)
        old.emit(stage,report)
        if stage=='pilot':
            require((time.monotonic()-began)*N/32*1.25+elapsed()<19400)
            require(any(k[0]=="template" and k[3]!="stable" for k in c if type(k) is tuple))
            short_extract.cache_clear()


if __name__=='__main__':
    try: run(Path(sys.argv[1]))
    except Exception: sys.exit('FE24_GATE_FAILED')
