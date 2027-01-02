"""Annual attribution diagnostics. Text labels are not independent gold. No raw output."""
import re
from fe261_trial import Audit, differs, classify, CONFIG
from fe_b18_routes import observations_b18
from fe261_routes import RISK
from fe261_binding import inspect

LABEL=re.compile('小限|太岁')
SCOPE=re.compile(RISK.pattern+'|[（）()「」『』]|只有|除外|第.{1,4}年')
HEAD=re.compile(r'(?:小限|太岁)(?:命宫)?(?:的)?(?:本宫|对宫)?(?:实坐|坐守|坐|有|见|为|是|：|:)')

def ratio(n,d):return n/d if d else None

class Diagnostic(Audit):
    inspect=staticmethod(inspect)
    def add_chart(self,model,by,dx,years,slot):
        # Construct controls directly from FE seated lists, without reading prose or
        # classifier signatures. This tests adapter behaviour, not natural attribution.
        from fe261_routes import signatures
        from fe26_run import MAJORS
        ps={(a,m['dxStep']):signatures(model,by,dx,a,m) for a,(_,m) in years.items()}
        for (a,step),s in ps.items():
            m=years[a][1]; pair=[by.get(m.get(k),{}).get('majorStars') for k in ('b','taisuiBranch')];c=self.c
            if step<0 or not all(isinstance(x,list) for x in pair) or not differs(s,0):continue
            left,right=map(set,pair); keys=sorted(k for k in ps if k[1]==step); donor=ps[keys[(keys.index((a,step))+1)%len(keys)]] if len(keys)>1 else None
            for kind,opts,expect in [('minor',left-right,'minor_only'),('taisui',right-left,'taisui_only'),('absent',MAJORS-left-right,'neither')]:
                if not opts:continue
                rd=self.read_observations('本宫有'+min(opts))[0]; actual=classify(s,rd); c['ctrl_'+kind+'_n']+=1;c['ctrl_'+kind+'_ok']+=actual==expect
                if kind=='absent':continue
                c['ctrl_swap_n']+=1;c['ctrl_swap_ok']+=classify(s,rd,True)==('taisui_only' if kind=='minor' else 'minor_only')
                for arm,d in [('year',donor),('chart',self.prev.get((a,step)))]:
                    if not d or not differs(d,0) or d[0].groups==s[0].groups:continue
                    other=classify(d,rd)
                    if other!='unknown':c['ctrl_'+arm+'_n']+=1;c['ctrl_'+arm+'_changed']+=other!=actual
        super().add_chart(model,by,dx,years,slot)

    def score(self,text,p,year,chart):
        c=self.c; eligible=any(differs(p,i) for i in (0,1)); labelled=bool(LABEL.search(text)); c['label_present']+=labelled
        rd,_,ref=self.read_observations(text)
        reason=('missing_label' if not labelled else 'scope_unresolved' if SCOPE.search(text) and not ref else 'syntax_failed' if HEAD.search(text) and not rd else 'semantic_unbound' if not ref else 'facts_unavailable' if any(not differs(p,i) for i,_ in rd) else 'reference_bound')
        c['first_'+reason]+=1;c['eligible_with_any_label']+=eligible and labelled
        # Independent unlabelled assertions can test specificity, never accuracy.
        # Refuse multi-sentence context unless the historical grammar consumes it all.
        if rd and not SCOPE.search(text) and all(differs(p,i) for i,_ in rd):
            base=classify(p,rd); swap=classify(p,rd,True)
            flip={'minor_only':'taisui_only','taisui_only':'minor_only'}
            if base in flip:
                c['one_sided']+=1;c['swap_reversal']+=swap==flip[base]
                for name,d in [('wrong_year',year),('wrong_chart',chart)]:
                    if d and all(differs(d,i) for i,_ in rd) and any(p[i]!=d[i] for i,_ in rd):
                        k=classify(d,rd)
                        if k!='unknown':c[name+'_comparable']+=1;c[name+'_changed']+=k!=base
            c['positive_support']+=base in (*flip,'both');c['explicit_nonmatch']+=base=='neither'
        return super().score(text,p,year,chart)
    def result(self,n):
        out=super().result(n);c=self.c;e=c['eligible_segments']; upper=c['eligible_with_any_label'];need=max(CONFIG['min_scored'],(e*(100-CONFIG['max_abstention_pct'])+99)//100)
        assert sum(v for k,v in c.items() if k.startswith('first_'))==1560*n
        out.update(independent_gold=False,required_scored=need,label_upper_bound=upper,label_ceiling_rules_out_pass=upper<need,ratios={k:ratio(c[a],c[b]) for k,a,b in [('swap','swap_reversal','one_sided'),('wrong_year','wrong_year_changed','wrong_year_comparable'),('wrong_chart','wrong_chart_changed','wrong_chart_comparable')]})
        controls={k:ratio(c['ctrl_'+k+('_changed' if k in ('year','chart') else '_ok')],c['ctrl_'+k+'_n']) for k in ('minor','taisui','absent','swap','year','chart')};out['constructed_control_ratios']=controls
        out['passed'] &= all(controls[k]==1 for k in ('minor','taisui','absent','swap')) and all(controls[k] is not None and controls[k]>=.25 for k in ('year','chart'))
        return out

# Diagnostics on the original eligible segments only. A readable fragment
# never becomes a new reference. The existing reader and gates stay intact.
def _b21_bucket(text, reader, referenced):
    minor, annual = '小限' in text, '太岁' in text
    marker = 'both' if minor and annual else 'minor' if minor else 'taisui' if annual else 'none'
    if marker=='none':
        return marker,'no_label'
    if len(text)>32768:
        return marker,'too_long'
    if referenced:
        return marker,'referenced'
    # Presence in a quotation, an exception, or a separate year is possible.
    # Inspect syntax only, never release a fragment as externally valid.
    units=[s.strip() for s in re.split(r'[。；;！!\r\n]',text) if s.strip()]
    if len(units)>1 and any(LABEL.search(s) and reader(s)[2] for s in units):
        return marker,'partial_only'
    if SCOPE.search(text):
        return marker,'risk_marker'
    return marker,'other_syntax'

class B19Diagnostic(Diagnostic):
    """Use the same reader for diagnostic counters, controls and the real score."""
    route_version = 'b19-colon-positive-v1'
    read_observations = staticmethod(observations_b18)

    def score(self, text, p, year, chart):
        seen, refs = self.c["eligible_segments"], self.c["reference"]
        scored = super().score(text,p,year,chart)
        if self.c["eligible_segments"]>seen:
            marker,bucket = _b21_bucket(text,self.read_observations,self.c["reference"]>refs)
            self.c['b21_'+marker+'_marker']+=1
            self.c['b21_'+bucket]+=1
        return scored

    def result(self, n):
        result = super().result(n)
        result["route_version"] = self.route_version
        c = self.c
        kinds = ('no_label','too_long','referenced','partial_only','risk_marker','other_syntax')
        bins = {k:c['b21_'+k] for k in kinds}
        markers = {k:c['b21_'+k+'_marker'] for k in ('none','minor','taisui','both')}
        total = c['eligible_segments']
        if (sum(bins.values())!=total or sum(markers.values())!=total or
                bins['referenced']!=c['reference'] or
                total-markers['none']!=result['label_upper_bound']):
            raise ValueError('B21_DENOMINATOR')
        result['b21'] = dict(bins,segments=total,markers=markers,
                              minor_upper=markers['minor']+markers['both'],
                              taisui_upper=markers['taisui']+markers['both'])
        return result


if __name__=='__main__':
    import sys,fe261_campaign,fe26_run
    # Install only in this separate CLI process. Reuse frozen stream validation,
    # all four block gates and original exit codes without changing the old CLI.
    fe261_campaign.Experiment=B19Diagnostic
    try: status=fe26_run.run()
    except Exception: sys.exit('FE262_FAILED verification_or_schema')
    sys.exit(status)
