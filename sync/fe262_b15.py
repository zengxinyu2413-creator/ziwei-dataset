"""Non-promoting, shard-01-only diagnostic. No records or identifiers emitted."""
import os
import re
from fe262_diag import Diagnostic,SCOPE
from fe262_probe import ProbeAudit
from fe261_trial import observations
from fe26_scope import scoped_units

class B15Diagnostic(Diagnostic,ProbeAudit):
    def score(self,text,p,year,chart):
        prev=self.c['first_scope_unresolved']
        scored=super().score(text,p,year,chart)
        if self.c['first_scope_unresolved']==prev: return scored
        kind='no_explicit_prefix'
        if len(text)>32768: kind='oversize'
        else:
            found=False
            for _,unit,blocked in scoped_units(text):
                if not re.match('^(小限|太岁)',unit): continue
                found=True
                if blocked or SCOPE.search(unit): continue
                kind='clean_prefix_no_parse'
                if observations(unit)[2] in ('minor_only','taisui_only'):
                    kind='isolated_syntax_only';break
            if found and kind=='no_explicit_prefix':kind='local_scope_risk'
        self.diag['scope_bin_'+kind]+=1
        return scored
    def result(self,n):
        r=super().result(n);bins={k[10:]:v for k,v in self.diag.items() if k.startswith('scope_bin_')}
        if sum(bins.values())!=self.c['first_scope_unresolved']:raise ValueError('scope total mismatch')
        extra=self.summary({});del extra['binding_split'];extra['scope_bins_all_unresolved']=bins;r['b15_diagnostic_only']=extra
        return r

def main():
    if os.environ.get('SHARD')!='01':raise SystemExit('B15_ONLY_01')
    import fe261_campaign,fe26_run
    fe261_campaign.Experiment=B15Diagnostic
    try:return fe26_run.run()
    except Exception:raise SystemExit('B15_FAILED verification_or_schema')
if __name__=='__main__':raise SystemExit(main())
