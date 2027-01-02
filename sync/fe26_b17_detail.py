"""Additional diagnostics only: no attribution learned from route labels."""
import re,os
from collections import Counter
from fe26_b16_position import Pos,bucket
from fe26_scope import scoped_units
COL=re.compile(r'(小限|太岁)(?:盘|宫)?\s*[:：]');LS=re.compile(r'(?:^|[\n。；！？])\s*(?:[-•·]|\d+[.、])[^\n。；！？]*(?:小限|太岁)')
ATOM=re.compile(r'^\s*(?:[-•·]\s*)?(?:小限|太岁)(?:盘)?\s*[:：]\s*(?:本年|当年)(?:本宫|对宫)(?:实坐|不见)(?:紫微|天机|太阳|武曲|天同|廉贞|天府|太阴|贪狼|巨门|天相|天梁|七杀|破军)\s*$')
class Detail(Pos):
 def __init__(self,*a,**kw):super().__init__(*a,**kw);self.hist=Counter()
 def score(self,text,p,year,chart):
  old=self.pos['colon_list'];result=super().score(text,p,year,chart)
  if old!=self.pos['colon_list']:
   a,b=bool(COL.search(text)),bool(LS.search(text));self.hist['both' if a and b else 'literal' if a else 'list_only' if b else 'unclassified']+=1
   units=list(scoped_units(text));self.hist['units']+=len(units); self.hist['strict_local_syntax']+=sum(bool(not blocked and ATOM.fullmatch(unit)) for _,unit,blocked in units)
  return result
 def result(self,n):
  r=super().result(n);assert sum(self.hist[k] for k in ('both','literal','list_only','unclassified'))==self.pos['colon_list'];r['colon_detail']=dict(self.hist);return r
if __name__=='__main__':
 if os.environ.get('SHARD')!='01':raise SystemExit('ONLY_01')
 import fe261_campaign,fe26_run
 fe261_campaign.Experiment=Detail
 try:rc=fe26_run.run()
 except Exception:raise SystemExit('B17_VERIFY_FAIL')
 raise SystemExit(rc)
