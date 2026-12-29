"""00-only bounded C1 study. Output only ordinal replay locators and closed labels."""
import json, re, sys, resource, time
from collections import Counter
from itertools import islice
from pathlib import Path
import fe_4g2_v2 as old

MENTION=re.compile('合作|合伙|协作|搭档|联手|团队|单干|共事|独自工作')
ACT=r'(?:(?:与|和|跟)(?:他人|别人|同事|人|伙伴|他人一起))?(?:合作|协作|合伙)'
START=r'(?:你|您|命主)?(?:在工作中|工作中|事业上|工作上)?(?:你|您)?'
FREQ=r'(?:经常|常常|往往|时常|常)(?:会|需要)?'
POS=START+FREQ+ACT
NEG=START+r'(?:很少|不常|不经常|极少|几乎不)'+ACT
CATEGORIES='support conflict mixed unmentioned unknown not_applicable'.split()

def reason(s):
    for k,rx in [('conditional','只有|如果|前提|除非|否则|才会'),('advice','建议|最好|应该|务必|说清'),('outcome','利益|获利|收益'),('negative','不|没|少'),('coordination','[，；：、]'),('frequency',FREQ)]:
        if re.search(rx,s): return k
    return 'other_form'

def analyze(text,extended):
    units=[s.strip() for s in re.split('[。！？!?\n]+',text) if s.strip()]; labels=[]
    for i,s in enumerate(units):
        if not MENTION.search(s): continue
        label='unknown:'+reason(s)
        prev=units[i-1] if i else ''; nxt=units[i+1] if i+1<len(units) else ''
        if re.search('如果|只有|除非|前提|否则|并非如此|但也有例外',prev) or re.match('但|不过|除非|否则|前提|例外|并非|不是|不总是|这不|实际并不|只有|除外',nxt): label='unknown:cross_scope'
        elif re.fullmatch(POS,s): label='support'
        elif re.fullmatch(NEG,s): label='conflict'
        elif extended:
            if re.fullmatch(POS+r'[，,](?:但|不过)?(?:未必|不一定)(?:能)?(?:获利|盈利|赚钱)',s): label='support:profit_not_asserted'
            elif re.fullmatch(START+ACT+r'前(?:应|要|最好|建议)?(?:先)?(?:把)?条件说清楚?',s): label='advice'
            elif re.fullmatch(START+r'只有(?:条件成熟|条件谈妥|分工明确)[，,]?才(?:会)?'+ACT,s): label='conditional_only'
        # Post-run repair for the dominant real abstention bucket. Never turn
        # negotiation advice into an observation of frequency. Unconsumed
        # clauses/guards and cross-sentence qualifications remain unknown.
        if extended and label=='unknown:advice':
            timing=r'(?:在)?(?:与(?:别人|他人|同事))?(?:合作|合伙)(?:之前|以前|前|的时候|时)'
            modal=r'(?:你|您)?(?:最好|务必|应该|建议|要|应)(?:先|事先|提前)?'
            terms=r'(?:把|将)(?:合作条件|条件|分工|利益分配)(?:说清楚|讲清楚|谈清楚|明确下来)'
            if re.fullmatch(timing+r'[，,]?'+modal+terms,s): label='advice'
        labels.append((i+1,label))
    kinds={v.split(':')[0] for _,v in labels}; dirs=kinds&{'support','conflict'}
    state='mixed' if len(dirs)==2 else 'unknown' if 'unknown' in kinds else next(iter(dirs)) if dirs else 'unknown' if kinds else 'unmentioned'
    return state,labels

def run(path):
    t=time.monotonic(); v=old.v1; req=v.require
    try: old.run(path)
    except SystemExit as e: req(str(e)=='V21_NOT_IDENTIFIABLE')
    else: raise RuntimeError('baseline drift')
    t2=time.monotonic(); dims=set(json.loads(v.DIMS.read_text())); groups={'target':[],'near':[]}; ids=set(); structs=Counter()
    for n,line in enumerate(islice(v.rv.stream_lines_local(path),480),1):
        r=json.loads(line); key=r['k']; req(key not in ids); ids.add(key)
        if n<=16: continue
        ps=old.native(r); ok=old.sample(ps,0); arm=None
        if ok is None: structs['unknown']+=1; continue
        if ok: arm='target'
        elif len(set(next(p for p in ps if p['name']=='官禄')['majorStars'])&{'廉贞','贪狼'})==1: arm='near'
        structs[arm or 'excluded']+=1
        if arm and len(groups[arm])<12:
            probe=v.rv.detect_schema(r); v.inspect_record(r,probe,dims,'00'); groups[arm].append(v.rv._natal_topics(r,probe['natal_key'])['career'])
        if all(len(g)==12 for g in groups.values()): break
    result={}; diagnostics=Counter(); replay={}
    for arm,g in groups.items():
        tally=dict.fromkeys(CATEGORIES,0); fe=Counter()
        for j,text in enumerate(g,1):
            pre,rows=analyze(text,False); diagnostics.update(x for _,x in rows if x.startswith('unknown:')); post,rows=analyze(text,True); fe[post]+=1; tally[post if arm=='target' else 'not_applicable']+=1
            replay[f'{arm}-{j:02}']=[post,rows]
        req(sum(tally.values())==len(g)); result[arm]=dict(ledger=tally,fe=dict(fe),segments=len(g),directional=sum(tally[x] for x in ('support','conflict','mixed')))
    rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; req(rss<1000000); print('C1_RESULT',json.dumps(dict(checked=n,structures=structs,arms=result,pre_unknown=diagnostics,replay=replay,seconds=round(time.monotonic()-t,3),c1_seconds=round(time.monotonic()-t2,3),rss_kib=rss)),flush=True)
    # No automatic promotion based on parser output or structural eligibility.
    sys.exit('C1_REVIEW_REQUIRED' if result['target']['directional'] else 'C1_NOT_IDENTIFIABLE')

if __name__=='__main__':
    try: run(Path(sys.argv[1]))
    except Exception: sys.exit('C1_INTEGRITY_OR_RUNTIME_FAILURE')
