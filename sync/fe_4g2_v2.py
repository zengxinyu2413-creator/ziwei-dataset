"""Bounded real semantic gate. No text or chart identifiers leave the runner."""
import json, os, re, resource, sys
from collections import Counter, defaultdict
from itertools import islice
from pathlib import Path
import fe_4g2 as v1
import fe_scope21 as scope21
from fe_4g_native import native, STAR
from fe_4g_audit import palace_result

# Full propositions, not co-occurrence. Missing explicit borrowing is unknown.
RULES = [('官禄','career',('廉贞','贪狼')),('命宫','overview',('紫微','破军')),('财帛','wealth',('武曲','七杀')),('夫妻','love',())]
GUARD = re.compile(r'(?:若是|如果|若|当)(?P<x>(?:遇到|遇|见|逢)(?:化忌|吉星|煞星|禄存))(?:时)?')
EX = re.compile(r'除非((?:遇到|遇|见|逢)(?:化忌|吉星|煞星|禄存))')

def guard(x): return re.sub(r'^(遇到|遇|见|逢)','encounter:',x)

def propositions(text):
    pending=None
    for s in re.split(r'[。！？!?\n]',text):
        s=s.strip(); prior,pending=pending,None
        if not s: continue
        g=GUARD.fullmatch(s)
        if g: pending=guard(g['x']); continue
        parts=re.split('[，,；;]',s); cond=None; cross=False; exc=None
        g=GUARD.fullmatch(parts[0]);
        if g: cond=guard(g['x']); parts.pop(0)
        elif prior and re.match('此时|那么|则',parts[0]): cond=prior; cross=True
        elif prior: continue
        if not parts: continue
        if cond: parts[0]=re.sub('^(?:此时|那么|则|就)','',parts[0])
        e=EX.fullmatch(parts[-1]);
        if e: exc=guard(e[1]); parts.pop()
        clauses=[]
        for i,p in enumerate(parts):
            link=re.match('但是|然而|并且|而且|但|且',p) if i else None
            if i and not link: break
            a=v1.parse(p[link.end():] if link else p)
            if not a or a[0][0]!=('implicit_section',) or a[0][-1] or re.search('若|则|且|反而|除外|也会|亦会',a[0][4]): break
            clauses.append((cond,exc,cross,link[0] if link else '',a))
        else: yield from clauses

def sample(ps,i):
    if not ps or any(p['majorStars'] is None for p in ps): return None
    stars=[x for p in ps for x in p['majorStars']];
    if len(stars)!=14 or len(set(stars))!=14: return None
    palace,_,pair=RULES[i]; p=next(p for p in ps if p['name']==palace)
    if pair: return pair if set(pair)==set(p['majorStars']) else False
    state=palace_result(ps)
    if state=='excluded': return False
    if state!='support': return None
    return tuple(sorted(p['borrowedMajorStars']))

def vote(text,i,want):
    if want is False: return 'not_applicable',set()
    if want is None: return 'unknown',set()
    palace=RULES[i][0].removesuffix('宫')+'宫'; pred='借对宫(?:官禄宫?)?' if i==3 else '(?:坐守|坐|有|主星为)'; star='('+STAR.pattern[1:STAR.pattern.index(')')]+')'
    rx=re.compile(palace+'(并非|不是|没有)?'+pred+star+'(?:、|与|和)?'+star+'(?:同宫|同坐)?'); seen=set()
    for s in re.split(r'[。！？!?\n]',text):
        m=rx.fullmatch(s.strip());
        if m and m[2]!=m[3]:
            same=set(m.groups()[1:])==set(want)
            if same or not m[1]: seen.add((tuple(sorted(m.groups()[1:])),bool(m[1]),same!=bool(m[1])))
    dirs={k[-1] for k in seen}; return ('mixed' if len(dirs)==2 else 'support' if True in dirs else 'conflict' if False in dirs else 'unknown'),seen

def run(path):
    req=v1.require; req(sys.platform=='linux' and os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('SHARD')=='00'); _,row,_=v1.manifest(v1.HERE/'state/final-edition.json','00'); req(path.stat().st_size==row['target_size'] and v1.digest(path)==row['target_sha256']); dims=set(json.loads(v1.DIMS.read_text())); seen=set(); base=Counter(); cells=defaultdict(Counter); templates=set(); families=[Counter() for _ in RULES]; ft=set(); complete=set()
    for line in islice(v1.rv.stream_lines_local(path),16):
        r=json.loads(line); probe=v1.rv.detect_schema(r); ps=native(r); grid=[sample(ps,i) for i in range(4)]; slot,_,_=v1.inspect_record(r,probe,dims,'00'); req(slot not in seen); seen.add(slot); natal=v1.rv._natal_topics(r,probe['natal_key']);
        for i,(_,theme,_) in enumerate(RULES):
            label,t=vote(natal[theme],i,grid[i]); families[i][label]+=1; base[i,'eligible']+=isinstance(grid[i],tuple); ft.update((i,k) for k in t)
        def sections():
            yield 'natal',natal
            for layer in ('daxian','liunian'):
                for _,it in v1.rv._seq_items(r[probe[layer+'_key']])[0]: yield layer,v1.rv._unwrap_step(it)[0]
        phase=int(len(seen)>4)
        for layer,body in sections():
            c=cells[layer];
            for theme,text in body.items():
                base[phase,'segments']+=1
                for s in re.split(r'[。！？!?\n]+',text):
                    if s.strip(): base[phase,'units']+=1; base[phase,'parsed']+=v1.scoped(s) is not None
                c['segments']+=1
                for row21 in scope21.scoped(text,c):
                    templates.add((layer,theme,'closed_scope21',row21)); complete.add(slot)
                for cond,exc,cross,link,a in propositions(text):
                    c['parsed']+=1; c['guard']+=bool(cond); c['exception']+=bool(exc); c['cross']+=cross; c['negated']+=a[1]; c['linked']+=bool(link); templates.add((layer,theme,cond,exc,link,a));
                    if cond or exc: complete.add(slot)
        req(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss<1000000)
    req(len(seen)==16); actual=[[base[p,k] for k in ('segments','units','parsed')] for p in range(2)]; print('V1_REGRESSION',actual,flush=True); req(actual==[[6916,202868,2167],[20748,605748,6458]])
    print('V2_GATE_COUNTS',json.dumps(dict(charts=len(seen),layers=cells,conditional_charts=len(complete),signed_templates=len(templates),family_rules=len(RULES),family_charts=families,condition_sources=[dict(rule_required=len(seen),structure_confirmed=base[i,'eligible'],fe_explicit_comparable=sum(f[k] for k in ('support','conflict','mixed'))) for i,f in enumerate(families)],family_templates=len(ft),counterexample_charts_by_rule=[f['conflict']+f['mixed'] for f in families],revised=0,ingested=0)),flush=True)
    if not scope21.identifiable(families,cells):
        sys.exit('V21_NOT_IDENTIFIABLE')
    req(all(c['parsed'] and c['guard'] and c['exception'] for c in cells.values()) and len(complete)>1 and all(sum(f[k] for k in ('support','mixed','conflict'))>0 for f in families))

if __name__=='__main__':
    try: run(Path(sys.argv[1]))
    except Exception: sys.exit('REAL_SEMANTIC_GATE_NOT_PASSED')
