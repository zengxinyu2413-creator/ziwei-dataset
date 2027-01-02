"""V26 local-only runner contract. parse(text, layer, topic) yields dicts.
subject,predicate,polarity,modality are normalized labels; span is [start,end)
(Unicode code points in the unmodified input). condition_kind is none,
sufficient or necessary. condition and exception are lists of typed atom dicts
(conjunction within each list); qualifiers preserves outcome qualifiers. No
condition is inferred from co-occurrence. match_facts(claim, facts) tests guard
applicability only, not truth of the consequent. facts is an iterable of atom
dicts for ONE chart/period, optionally with present=False for explicit absence.
Returns True/False/None (unknown); missing evidence is not absence. A matched
necessary guard does not entail the outcome. Never persist input or spans with
identifiers outside the local evaluation boundary. Atom types: palace_star,
borrowed_star (source=opposite), opposite_star, trine_star, sanfang_sizheng_star, sihua,
palace_empty, behavior and situation. Every atom includes layer. Behavior is
NOT a chart fact. A fact dict must have exactly the atom fields (+present).
Atoms do not carry source text. Rows sharing a span may have distinct subjects.
"""
import re
import fe24_sem as old
import fe25_natal as natal

S = '(?P<star>'+old._alt(old.v.STARS)+')'
P = '(?P<palace>'+old._alt(old.v.PALACES)+')'
LAYERS = {'本命':'natal','生年':'natal','大限':'daxian','流年':'liunian','太岁':'taisui','小限':'xiaoxian'}
TIME = re.compile(old._alt(LAYERS))
FULL_P = '(?P<palace>'+old._alt(p for p in old.v.PALACES if p.endswith('宫'))+')'
PAIR = re.compile('(?P<scope>'+old._alt(LAYERS)+')?'+S+'[与和]'+S.replace('<star>','<other>')+'同宫(?:在|于)'+FULL_P)
RULES = [(re.compile(expr), typ) for typ, expr in [
    ('opposite_star', FULL_P+'(?:的)?对宫(?:坐守|有|坐)'+S),
    ('sihua', FULL_P+S+'化(?P<transform>[禄权科忌])坐守'),
    ('palace_star', S+'(?:实坐|坐守|坐|入|在)'+P),('palace_star', P+'(?:实坐|坐守|有|坐)'+S),
    ('borrowed_star',P+'借(?:入)?对宫'+S), ('trine_star',P+'三方(?:会照|见|会|有)'+S),
    ('sanfang_sizheng_star',P+'三方四正(?:会照|见|会|有)'+S),
    ('sihua',S+'化(?P<transform>[禄权科忌])(?:入'+P+')?'),
    ('palace_empty',P+'(?:为空宫|无主星)')]]
ACTIONS = {'节奏':('放慢','pace','slow'), '脾气':('稳住','temper','control')}
RESOURCES = {'财运':'wealth_outlook','精力':'energy','进度':'progress'}
RESOURCE = old._alt(RESOURCES)
_hold = re.compile('('+RESOURCE+')(?:和('+RESOURCE+'))?(?:就)?(都)?能守住')
# Only the explicit report heading syntax may precede an embedded guard. The
# quoted rating is metadata, never a source of guards. No arbitrary prefix cut.
_header = re.compile(r'第[一二三四五六七八九十]+年（\d{4}\s*年）整体偏向「[稳慢防急偏好旺弱平顺]{1,8}」，(?:(?:暗耗|突发卡顿)(?:和(?:暗耗|突发卡顿))?偏多，)?')
_guard = re.compile(r'(只有|只要|如果|若|倘若|当|除非)([^，,]+)[，,]\s*(.*)')
_obj = old._alt(old.OBJ)
_link = re.compile('('+_obj+')?(才|就|则)(.*)')
_except = re.compile(r'(.*?)(?:[（(]([^（）()]+)除外[）)]|[，,]但([^，,]+)除外)')


def _atom(s, layer):
    if t := TIME.match(s):
        layer, s = LAYERS[t[0]], s[t.end():]
    for rx, typ in RULES:
        if m := rx.fullmatch(s):
            a = dict(type=typ, layer=layer, **{k:v for k,v in m.groupdict().items() if v})
            if 'palace' in a and not a['palace'].endswith('宫'): a['palace'] += '宫'
            if typ == 'borrowed_star': a['source'] = 'opposite'
            return a
    if s in natal._guards:
        return dict(type='situation', layer=layer, state=natal._guards[s])
    if m := re.fullmatch('(把)?(节奏|脾气)(放慢|稳住)', s):
        verb, obj, pred = ACTIONS[m[2]]
        if m[3] == verb: return dict(type='behavior', layer=layer, object=obj, action=pred)


def _atoms(s, layer):
    if m := PAIR.fullmatch(s):
        if m['star']==m['other']: return None
        return [dict(type='palace_star', layer=LAYERS.get(m['scope'],layer),
                     palace=m['palace'], star=m[key]) for key in ('star','other')]
    out = [_atom(part.strip(),layer) for part in re.split('并且|且|、',s)]
    return out if all(out) else None


_QUAL = {**dict.fromkeys(('逐渐','逐步'),('aspect','gradual')), '明显':('degree','marked'),
         '有所':('degree','some'), **dict.fromkeys(('今年','本年','此年','这一年'),('time','year')),
         '本限':('time','limit'), '这十年':('time','decade'), '此时':('time','current')}
_qrx = re.compile(old._alt(_QUAL))


def _outcomes(s, advice=False):
    if s.startswith('建议') and not advice:
        for obj,pred,pol,mod,quals in _outcomes(s[2:],True):
            if mod=='asserted': yield obj,pred,pol,'advised',quals
        return
    if m := _hold.fullmatch(s):
        if m[3] and not m[2]: return
        for name in m.groups()[:2]:
            if name: yield RESOURCES[name],'retain','positive','possible',[dict(type='modal_force',value='ability')]
        return
    if m := natal._body.fullmatch(s):
        domain = natal._domains[m[1]]
        if m[4] in natal._types[domain].split():
            yield domain,natal._traits[m[4]],'negative' if m[3] else 'positive',natal._mod[m[2]],[]
        return
    if x := old._clause(s,'none'):
        pred,obj,mod,_,neg = x
        qualifiers = [dict(type=_QUAL[t][0],value=_QUAL[t][1]) for t in _qrx.findall(s)]
        yield obj,pred,'negative' if neg else 'positive',mod,qualifiers


def parse(text, layer, topic):
    """Local span covers whole proposition, including explicit guards/exceptions."""
    if not isinstance(text,str) or len(text)>32768: return
    from fe26_scope import scoped_units
    units=list(scoped_units(text))
    for i,(start,s,blocked) in enumerate(units):
        if blocked or len(s)>1024: continue
        # A detached parenthesis can qualify the preceding sentence, even if
        # punctuated internally. Do not emit it without that qualification.
        if i+1<len(units) and units[i+1][1].startswith(('（','(','仅在','只有在')): continue
        end = start+len(s)
        if layer=='liunian' and (h := _header.match(s)) and _guard.match(s,h.end()):
            start += h.end(); s = s[h.end():]
        s = old._bold.sub(r'\1',s)
        kind,cond,exc = 'none',[],[]
        if e := _except.fullmatch(s):
            exc = _atoms(e[2] or e[3],layer)
            if not exc: continue
            s=e[1]
        if g := _guard.fullmatch(s):
            marker, guard, s = g.groups()
            if marker=='当' and guard.endswith('时'): guard=guard[:-1]
            bound=_atoms(guard,layer)
            if not bound: continue
            if marker=='除非':
                if exc or not s.startswith('否则'): continue
                exc=bound; s=s[2:]
            else:
                kind='necessary' if marker=='只有' else 'sufficient'
                l=_link.fullmatch(s)
                if kind=='necessary' and (not l or l[2]!='才'): continue
                if l:
                    if l[2]=='才' and kind!='necessary': continue
                    s=(l[1] or '')+l[3]
                cond=bound
        parts = [(start,end,s)]
        # A recommendation with its own overt modal is a separate speech act.
        # Do not distribute a guard, an exception, or a shared negative over it.
        if not cond and not exc and text[start:end]==s:
            pair = re.fullmatch('([^，,]+)[，,](建议[^，,]+)',s)
            if pair and all(list(_outcomes(v)) for v in pair.groups()):
                parts=[(start+pair.start(i),start+pair.end(i),pair[i]) for i in (1,2)]
        for lo,hi,part in parts:
            for obj,pred,pol,mod,quals in _outcomes(part):
                yield dict(subject=obj,predicate=pred,polarity=pol,modality=mod,
                           condition_kind=kind,condition=cond,exception=exc,qualifiers=quals,
                           span=[lo,hi],layer=layer,topic=topic)


def match_facts(claim, facts):
    """Open-world conjunction(cond) AND NOT conjunction(exc); conflict => unknown."""
    rows=list(facts)
    def value(atom):
        vals={r.get('present',True) for r in rows if isinstance(r,dict)
              and type(r.get('present',True)) is bool and {k:v for k,v in r.items() if k!='present'}==atom}
        return vals.pop() if len(vals)==1 else None
    def conjunction(atoms):
        vals=[value(a) for a in atoms]
        return False if False in vals else None if None in vals else True
    c=conjunction(claim['condition']); e=conjunction(claim['exception']) if claim['exception'] else False
    return False if c is False or e is True else None if c is None or e is None else True
