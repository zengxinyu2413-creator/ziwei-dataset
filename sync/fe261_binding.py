"""Conditional structural consequent experiment. No chart in parsing; no implicit facts."""
import re
from fe26_scope import scoped_units
import fe26_sem as sem

LEX=re.compile('若|如果|倘|只有|只要|除非|当.+时')
RISK=re.compile('例如|举例|示例|比如|假设|譬如|比方|打个比方|[？?]')

def inspect(text,layer,topic,model,by,limit,c):
    from fe26_run import atom_value
    prefix=layer+'_binding_'; tick=lambda k: c.update([prefix+k]);tick('visited')
    units=list(scoped_units(text)); example=bool(RISK.search(text))
    for i,(offset,u,blocked) in enumerate(units):
        tick('units'); lexical=LEX.search(u)
        if lexical:tick('condition_word')
        if example or blocked or len(u)>1024 or i+1<len(units) and units[i+1][1].startswith(('（','(','仅在','只有在')):
            tick('blocked');continue
        if not lexical:continue
        e=sem._except.fullmatch(u);exc=[]
        if e:
            exc=sem._atoms(e[2] or e[3],layer);u=e[1]
            if not exc:continue
        g=sem._guard.fullmatch(u)
        if not g or g[1]=='除非':continue
        guard=sem._atoms(g[2].removesuffix('时') if g[1]=='当' else g[2],layer);kind='necessary' if g[1]=='只有' else 'sufficient'
        if guard:tick('condition')
        # Share the semantic parser's object-aware linker. Preserve the object
        # in e.g. 事业才稳定. An affirmed guard is not proof of this outcome.
        body=g[3];link=sem._link.fullmatch(body)
        if (kind=='necessary')!=bool(link and link[2]=='才'):continue
        if link:body=(link[1] or '')+link[3]
        # Conserve negation as an operator on this exact structural predicate only.
        neg=body.startswith('并非'); body=body[2:] if neg else body
        outcome=sem._atoms(body,layer)
        if not outcome:
            # Reuse the versioned FE outcome frames (including 层/对象+没有额外的大变化),
            # not a chart-generated predicate. Only an explicit antecedent is testable.
            readings=list(sem._outcomes(body)) if not neg else []
            if not readings:continue
            tick('conclusion')
            if not guard:continue
            tick('complete_'+kind);tick('semantic_consequent');tick('negative' if any(q[2]=='negative' for q in readings) else 'affirmative')
            gv,ev=([atom_value(a,by,layer,topic,limit,None,model) for a in atoms] for atoms in (guard,exc))
            if None not in gv+ev:
                tick('semantic_guard_decidable');tick('semantic_guard_met_'+kind if all(gv) and not(exc and all(ev)) else 'semantic_guard_not_met')
            continue
        if any(a['type'] in ('behavior','situation') for a in outcome):continue
        tick('conclusion');
        if not guard:continue
        tick('complete_'+kind); tick('negative' if neg else 'affirmative'); tick('with_exception' if exc else 'no_exception')
        vals=lambda atoms:[atom_value(a,by,layer,topic,limit,None,model) for a in atoms]
        gv,ev,ov=map(vals,(guard,exc,outcome))
        if None in gv+ev+ov:continue
        tick('decidable');
        if exc and all(ev):tick('exception_block');continue
        # Guard and consequent may be the same canonical atoms in a
        # different order. Do not count a restatement as corroboration.
        premises, conclusions = (outcome, guard) if kind=='necessary' else (guard, outcome)
        if not neg and all(item in premises for item in conclusions):
            tick('restatement')
            continue
        # Necessary: outcome => guard. Sufficient: guard => outcome.
        o=all(ov)!=neg; ant,cons=(o,all(gv)) if kind=='necessary' else (all(gv),o)
        tick('conflict' if ant and not cons else 'corroborated' if ant else 'antecedent_false')
