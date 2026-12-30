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
borrowed_star (source=opposite), trine_star, sanfang_sizheng_star, sihua,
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
RULES = [(re.compile(expr), typ) for typ, expr in [
    ('palace_star', S+'(?:坐守|坐|入|在)'+P),('palace_star', P+'(?:坐守|有|坐)'+S),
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
_header = re.compile(r'第[一二三四五六七八九十]+年（\d{4}\s*年）整体偏向「[稳慢防急偏好旺弱平顺]{1,8}」，(?:[多防暗耗突发和卡顿、]{1,16}，)?')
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
    out = [_atom(part.strip(),layer) for part in re.split('并且|且|、',s)]
    return out if all(out) else None


def _outcomes(s, advice=False):
    if s.startswith('建议') and not advice:
        for obj,pred,pol,mod,quals in _outcomes(s[2:],True):
            if mod=='asserted': yield obj,pred,pol,'advised',quals
        return
    if m := _hold.fullmatch(s):
        if m[3] and not m[2]: return
        for name in m.groups()[:2]:
            if name: yield RESOURCES[name],'retain','positive','possible',['ability']
        return
    if m := natal._body.fullmatch(s):
        domain = natal._domains[m[1]]
        if m[4] in natal._types[domain].split():
            yield domain,natal._traits[m[4]],'negative' if m[3] else 'positive',natal._mod[m[2]],[]
        return
    if x := old._clause(s,'none'):
        pred,obj,mod,_,neg = x
        qualifiers = re.findall('逐渐|逐步|明显|有所|本年|今年|此年|本限|此时|这一年|这十年',s)
        yield obj,pred,'negative' if neg else 'positive',mod,qualifiers


def parse(text, layer, topic):
    """Local span covers whole proposition, including explicit guards/exceptions."""
    if not isinstance(text,str) or len(text)>32768: return
    from fe26_scope import scoped_units
    for start,s,blocked in scoped_units(text):
        if blocked or len(s)>1024: continue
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
        for obj,pred,pol,mod,quals in _outcomes(s):
            yield dict(subject=obj,predicate=pred,polarity=pol,modality=mod,
                       condition_kind=kind,condition=cond,exception=exc,qualifiers=quals,
                       span=[start,end],layer=layer,topic=topic)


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
