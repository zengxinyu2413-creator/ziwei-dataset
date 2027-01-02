"""Frozen text-attribution experiment; labels are held out, not derived from candidates.
Not a test of prediction or FE generation. Only explicit route-labelled assertions
are referenceable. Never treat an unobservable donor as a successful rejection.
"""
import re
from collections import Counter
from dataclasses import replace
from fe261_routes import signatures, classify, CLASSES, CLAUSE
from fe26_blind import ATOM, Reading, LAYERS

ARMS=('masked','unmasked','swap','wrong_year','wrong_chart')
CONFIG={'unit':'annual topic segment','reference':'literal held-out route prefix on every clause','selection':'unequal complete seated major sets at observed anchor','min_scored':8,'min_charts':2,'max_error_pct':5,'max_abstention_pct':80,'min_paired_controls':4,'min_paired_gain_pct':25,'year':'next cyclic age in actual step','chart':'previous distinct chart at same age and step','plan':[[16,16],[64,64]],'gate':'all four original development blocks'}
SINGLE=('minor_only','taisui_only')
PREFIX=re.compile(r'^(小限|太岁)(?:命宫)?(?:的)?')

def observations(text):
    # Entire segment must consist of explicitly scoped assertions. A nearby
    # example, year shift, exception or quotation is not safe to discard.
    if not isinstance(text,str) or len(text)>32768:return (),(),None
    blind=[]; labelled=[]; labels=set(); complete=True
    for s in re.split('[。；;！!\n]',text):
        s=s.strip()
        if not s:continue
        m=PREFIX.match(s); route=m[1] if m else ''; complete &= bool(route)
        if route:
            labels.add(route); s=s[m.end():]; s=s if s.startswith(('本宫','对宫')) else '本宫'+s
        q=CLAUSE.fullmatch(s)
        if not q:return (),(),None
        a=[]
        for tok in re.split('[、与及和]',q[3]):
            x=ATOM.fullmatch(tok.strip())
            if not x or x[3] and not x[2]:return (),(),None
            a.append(('',x[1],LAYERS.get(x[2],'star'),x[3][-1:] if x[3] else '',q[2],0))
        i=int(q[1]=='对宫'); blind.append((i,Reading('parsed',tuple(a)))); labelled.append((i,Reading('parsed',tuple((route,*v[1:]) for v in a))))
    ref=('mixed' if len(labels)==2 else 'minor_only' if '小限' in labels else 'taisui_only') if labels and complete else None
    return blind,labelled,ref

def differs(sig,i):
    if not sig:return False
    p=sig[i];return p.reason=='ok' and all(g[0] is not None for g in p.groups) and p.groups[0][0]!=p.groups[1][0]

class Audit:
    read_observations=staticmethod(observations)
    def __init__(self):self.c=Counter();self.prev={};self.last=None
    def score(self,text,p,year,chart):
        c=self.c; rd,raw,ref=self.read_observations(text); outcome={}; eligible=any(differs(p,i) for i in (0,1)); c['eligible_segments']+=eligible
        for arm,s in zip(ARMS,(p,p,p,year,chart)):
            ok=rd and all(differs(p,i) and differs(s,i) for i,_ in rd)
            if arm.startswith('wrong') and ok and all(s[i]==p[i] for i,_ in rd):ok=False
            k=classify(s,raw if arm=='unmasked' else rd,arm=='swap') if ok else 'unknown';outcome[arm]=k;c[arm+'_'+k]+=1
        if not eligible or not ref:return False
        c['reference']+=1; k=outcome['masked'];good=k==ref
        if k=='unknown':return False
        c['scored']+=1;c['correct']+=good;c['natural_'+ref]+=1;c['natural_mismatch']+=not good
        swap={'minor_only':'taisui_only','taisui_only':'minor_only'}.get(k,k);c['swap_error']+=outcome['swap']!=swap;c['unmasked_error']+=outcome['unmasked']!=ref
        for arm in ARMS[-2:]:
            if outcome[arm]!='unknown':c[arm+'_paired']+=1;c[arm+'_gain']+=int(good)-int(outcome[arm]==ref)
        return True
    def add_chart(self,model,by,dx,years,slot):
        assert slot!=self.last; self.last=slot
        ps={(age,m['dxStep']):signatures(model,by,dx,age,m) for age,(_,m) in years.items()};hit=False
        for age,(body,m) in years.items():
            key=(age,m['dxStep']);neighbors=sorted(k for k in ps if k[1]==key[1]); donor=ps[neighbors[(neighbors.index(key)+1)%len(neighbors)]] if len(neighbors)>1 else None
            for text in body.values():hit |= self.score(text,ps[key],donor,self.prev.get(key))
        self.c['scored_charts']+=hit;self.prev=ps
    def result(self,n):
        c=self.c;s=c['scored'];e=c['eligible_segments'];cfg=CONFIG
        assert all(sum(c[a+'_'+k] for k in (*CLASSES,'unknown'))==n*1560 for a in ARMS)
        passed=(s>=cfg['min_scored'] and c['scored_charts']>=cfg['min_charts'] and 100*(s-c['correct'])<=cfg['max_error_pct']*s and 100*(e-s)<=cfg['max_abstention_pct']*e and not(c['swap_error'] or c['unmasked_error']) and all(c['natural_'+k]>0 for k in SINGLE) and all(c[a+'_paired']>=cfg['min_paired_controls'] and 100*c[a+'_gain']>=cfg['min_paired_gain_pct']*c[a+'_paired'] for a in ARMS[-2:]))
        return dict(counts=dict(c),text_reference_agreement=c['correct']/s if s else None,passed=bool(passed))
