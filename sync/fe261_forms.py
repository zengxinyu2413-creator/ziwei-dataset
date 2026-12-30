"""Conservative diagnostic grammar. No chart argument, inferred topic, or reconstructed predicate."""
import re
from collections import Counter
from fe26_blind import GROUP

STOP=re.compile(r'[「」『』“”‘’"（）()？?]|例如|譬如|比方|假设|据说|上一|下一')
COND=re.compile(r'^(如果|若|只有)([^，,；;。]+)[，,](.+)$')
ATOM=re.compile(r'(本命|大限)(命宫|兄弟宫|夫妻宫|子女宫|财帛宫|疾厄宫|迁移宫|仆役宫|官禄宫|田宅宫|福德宫|父母宫)(?:实坐|坐守|有)('+'|'.join(sorted(GROUP))+')星?')
PRED=re.compile(r'(你|您|命主)(容易|可能|往往|应当|宜|不宜|建议)([\u4e00-\u9fff]{2,24})')
EX=re.compile(r'除非([^，,；;。]+)'); EXWORD=re.compile('除非|例外|除外|但是|不过|否则|然而')
NEG=re.compile('若|如果|只有|除非|但|否则|未必|并非|不一定|假设|可能|容易|建议|往往|才会|不宜')

def diagnose(text,layer,by,limit=None):
    # Work inside a paragraph only. Quoted or parenthesized context abstains;
    # adjacent qualifications prevent releasing an otherwise isolated claim.
    c=Counter();
    for para in text.splitlines():
        units=[s.strip() for s in re.split('[。；！？]',para) if s.strip()]; c['split_units']+=len(units)
        if STOP.search(para):continue
        for i,u in enumerate(units):
            if i and re.search('若|如果|只有|例如|除非',units[i-1]) or i+1<len(units) and EXWORD.search(units[i+1]): continue
            exc=None;parts=re.split('[，,](?=除非)',u)
            if len(parts)>2:continue
            if len(parts)==2:
                x=EX.fullmatch(parts[1]);exc=ATOM.fullmatch(x[1]) if x else None
                if not exc:continue
                c['exception_parsed']+=1
            main=parts[0];guard=COND.fullmatch(main);atom=None;kind='unconditional';body=main
            if guard:
                kind='necessary' if guard[1]=='只有' else 'sufficient';atom=ATOM.fullmatch(guard[2]);body=guard[3]
                if kind=='necessary':
                    n=re.fullmatch('(你|您|命主)才(容易|可能|应当|宜|不宜)(.+)',body)
                    if not n:continue
                    body=''.join(n.groups())
                elif '才' in body:continue
                c['condition_syntax_'+kind]+=1
                if atom:c['condition_parsed']+=1
            p=PRED.fullmatch(body)
            if not p or NEG.search(p[3]) or EXWORD.search(body):continue
            c['predicate_parsed']+=1
            if guard and not atom:continue
            c['text_proposition_'+kind]+=1
            if not atom:continue
            def val(a):
                if a[1]!={'natal':'本命','daxian':'大限'}[layer]:return None
                # A named limit palace needs a translated period anchor, not natal lookup.
                if layer=='daxian':
                    import fe26_run as v
                    anchor=v.palace(limit or {},by);name=next((n for n in v.v25.PALACES if n.removesuffix('宫')==a[2].removesuffix('宫')),None)
                    if anchor is None or name is None or not v.interval(limit.get('age')):return None
                    seat=by.get((anchor-v.v25.PALACES.index(name))%12)
                    return v.seated(seat,a[3]) if seat else None
                hits=[s for s in by.values() if s['name'].removesuffix('宫')==a[2].removesuffix('宫')];
                if len(hits)!=1:return None
                from fe26_run import seated
                return seated(hits[0],a[3])
            vals=[val(a) for a in (atom,exc) if a];
            if None in vals:continue
            c['facts_bound']+=1;c['guard_decidable_'+kind]+=1
            # guard satisfaction does not establish the consequent (especially for ONLY IF).
            if vals[0] and not (exc and vals[1]):c['guard_met_'+kind]+=1
    return c
