"""Positional diagnostics only. Disjoint segment and unit histograms; no labels emitted."""
import os,re
from collections import Counter
from fe262_b15 import B15Diagnostic
from fe26_scope import scoped_units
LABEL=re.compile('小限|太岁');RISK=re.compile('明年|去年|次年|翌年|如果|若|除非|否则|例外|但是|但|倘|并非|并不')
PAIRS=dict(zip('“‘「『《（(【','”’」』》）)】'))
def bucket(text):
    hits=list(LABEL.finditer(text)); kinds=set();stack=[];index=0
    for m in hits:
        for ch in text[index:m.start()]:
            if stack and ch==stack[-1]:stack.pop()
            elif ch in PAIRS:stack.append(PAIRS[ch])
        index=m.end();start=max([text.rfind(k,0,m.start()) for k in '\n。；！？'])+1;pre=text[start:m.start()].strip();tail=text[m.end():]
        if stack:k='quoted'
        elif RISK.search(text):k='condition_or_year'
        elif re.match(r'^(?:盘|宫)?\s*[:：]',tail) or re.match(r'^(?:[-•·]|\d+[.、])',pre):k='colon_list'
        elif (not pre or re.fullmatch(r'[#\s]*',pre)) and re.match(r'^(?:盘|篇|部分)?\s*(?:\n|$)',tail):k='heading'
        elif pre:k='inline'
        else:k='unclear'
        kinds.add(k)
    return next(iter(kinds)) if len(kinds)==1 else 'mixed' if kinds else 'unclear'
class Pos(B15Diagnostic):
    def __init__(self,*a,**kw):super().__init__(*a,**kw);self.pos=Counter();self.units=Counter()
    def score(self,text,p,year,chart):
        before=self.diag['scope_bin_no_explicit_prefix'];result=super().score(text,p,year,chart)
        if before!=self.diag['scope_bin_no_explicit_prefix']:
            self.pos[bucket(text)]+=1
            for _,unit,_ in scoped_units(text):self.units[bucket(unit) if LABEL.search(unit) else 'no_marker']+=1
        return result
    def result(self,n):
        out=super().result(n);assert sum(self.pos.values())==self.diag['scope_bin_no_explicit_prefix'];out['position_only']={'segments':dict(self.pos),'units':dict(self.units)};return out
if __name__=='__main__':
    if os.environ.get('SHARD')!='01':raise SystemExit('ONLY_01')
    import fe261_campaign,fe26_run
    fe261_campaign.Experiment=Pos
    try:rc=fe26_run.run()
    except Exception:raise SystemExit('B16_VERIFICATION_FAILED')
    raise SystemExit(rc)
