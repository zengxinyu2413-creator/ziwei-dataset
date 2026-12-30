"""Same-year, anonymous route matching. Coordinates are from the record, never prose."""
import re
from dataclasses import replace
from fe26_blind import ATOM,BRANCHES,LANDING,LAYERS,Pair,Reading,compare,structure

# The adapter already constructs opposite palaces. Validate original pointers,
# then shift both to resolve the seated signatures at their anchor instead.
def signatures(model,by,dx,age,year):
    import fe26_run as v
    opp=structure(model,by,dx,age,year)
    if opp.reason not in ('ok','equivalent'):return (opp,opp)
    keys=(('b','palace'),('taisuiBranch','taisuiPalace')); y=dict(year)
    for bk,nk in keys:
        b=v.palace(year,by,bk,nk)
        if b is None or (b+6)%12 not in by:return (Pair('anchor_unknown'),opp)
        y[bk]=(b+6)%12;y[nk]=by[y[bk]]['name']
    return (structure(model,by,dx,age,y),opp)

CLAUSE=re.compile(r'(本宫|对宫)(?:[（(]('+LANDING+r')宫[）)])?(?:实坐|坐守|坐|有|见|为|是|：|:)(.+)')
MASK=re.compile(r'(?:小限|太岁)(?:命宫)?(?:的)?')
RISK=re.compile(r'若|如果|除非|否则|例外|但是|不过|然而|假设|比如|例如|明年|去年|次年|上年|[「『“”』」？?]|\d+\s*[年岁]')

def extract(text):
    if not isinstance(text,str) or len(text)>32768:return None
    text=MASK.sub('※',text);atoms=[]
    for line in text.splitlines():
        if not re.search('对宫|本宫|※',line):continue
        if RISK.search(line):return None
        for s in re.split('[。；;！!]',line):
            if not re.search('对宫|本宫|※',s):continue
            s=re.sub(r'^※(?=本宫|对宫)','',s.strip());s=re.sub(r'^※','本宫',s)
            m=CLAUSE.fullmatch(s)
            if not m:return None
            clause=[]
            for tok in re.split('[、与及和]',m[3]):
                a=ATOM.fullmatch(tok.strip())
                if not a:return None
                star,layer,eff=a.groups()
                if eff and not layer:return None
                clause.append(('',star,LAYERS.get(layer,'star'),eff[-1:] if eff else '',m[2],0))
            atoms.append((int(m[1]=='对宫'),Reading('parsed',tuple(clause))))
    return tuple(atoms) or None

CLASSES=('minor_only','taisui_only','both','mixed','neither')
def classify(sig,reading,swap=False):
    if sig is None or not reading:return 'unknown'
    results=[]
    for i,clause in reading:
        p=sig[i];p=replace(p,groups=p.groups[::-1],maps=p.maps[::-1],landings=p.landings[::-1]) if swap else p
        out,_=compare(p,clause)
        if out not in CLASSES:return 'unknown'
        results.append(out)
    if 'neither' in results:return 'neither'
    a=all(x in ('minor_only','both') for x in results);b=all(x in ('taisui_only','both') for x in results)
    return 'both' if a and b else 'minor_only' if a else 'taisui_only' if b else 'mixed'
