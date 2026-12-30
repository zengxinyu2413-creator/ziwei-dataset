"""FE26 blind runner contract (no I/O). Instantiate BlindAudit() once per sample.
Call audit.add_chart(model, by, dx, years, chart_id) once per validated unique 01
chart. Arguments follow fe26_run.scan: model includes verified_stems; by includes
normalized majorStars, sha, lucky; dx/years are indexed {step/age:(body,meta)}.
chart_id private, used only to prevent same-chart controls. audit.report() returns
cumulative JSON-safe counts at any checkpoint. No keys, hashes or excerpts.
"""
from collections import Counter
from dataclasses import dataclass
import re

# Parser vocabulary is fixed: never seeded by candidate stars, age, topic or chart.
GROUPS = tuple(frozenset(s.split()) for s in (
    '紫微 天机 太阳 武曲 天同 廉贞 天府 太阴 贪狼 巨门 天相 天梁 七杀 破军',
    '擎羊 陀罗 火星 铃星 地空 地劫', '左辅 右弼 文昌 文曲 天魁 天钺 禄存 天马'))
GROUP = {s:i for i,g in enumerate(GROUPS) for s in g}
LAYERS = {'生年':'natal','本命':'natal','大限':'daxian','流年':'annual','年':'annual'}
LABEL = re.compile(r'(?:小限|太岁)(?:命宫)?(?:的)?(?=对宫)')
ATOM = re.compile('('+'|'.join(sorted(GROUP))+r')(?:星)?(?:(生年|本命|大限|流年|年)?(化?[禄权科忌]))?')
BRANCHES='子丑寅卯辰巳午未申酉戌亥'
LANDING='命|兄弟|夫妻|子女|财帛|疾厄|迁移|仆役|官禄|田宅|福德|父母|['+BRANCHES+']'
CLAUSE = re.compile(r'(?:(小限|太岁)(?:命宫)?(?:的)?)?对宫(?:（('+LANDING+r')宫）)?(?:实坐|坐守|坐|有|见|为|是|：|:)?(.+)')


@dataclass(frozen=True)
class Reading:
    reason: str
    atoms: tuple = ()  # (route, star, transform layer, effect, landing, clause index)

    @property
    def variable(self):
        layers={a[2] for a in self.atoms}
        return next(iter(layers)) if len(layers)==1 else 'multi' if layers else 'unknown'


def extract(text, masked=True):
    """Positive, present-period, route-anchor opposite statements only. No topic inference.
    An unsupported opposite statement invalidates the segment rather than being dropped.
    """
    if not isinstance(text,str) or len(text)>32768: return Reading('text_unknown')
    if '对宫' not in text: return Reading('no_opposite')
    if masked: text=LABEL.sub('',text)
    # Cross-sentence exceptions, quoted/hypothetical assertions and period headings
    # cannot establish this year's positive signature without a scope resolver.
    if re.search(r'[「」『』“”‘’"？?]|若|假设|倘|如果|除非|例外|但|否则|明年|去年|第.{1,5}年|\d+\s*[年岁]',text):
        return Reading('scope_unknown')
    atoms=[]
    for ci,unit in enumerate(re.split(r'[。；;！!\n]',text)):
        if '对宫' not in unit: continue
        m=CLAUSE.fullmatch(unit.strip())
        if not m: return Reading('scope_unknown')
        for token in re.split(r'[、与及和]',m[3]):
            a=ATOM.fullmatch(token.strip())
            if not a: return Reading('unbound_star_or_scope')
            star,layer,effect=a.groups()
            if effect and not layer: return Reading('layer_unknown')
            atoms.append((m[1] or '',star,LAYERS.get(layer,'star'),effect[-1:] if effect else '',m[2],ci))
    return Reading('parsed',tuple(dict.fromkeys(atoms))) if atoms else Reading('scope_unknown')


@dataclass(frozen=True)
class Pair:
    reason: str
    groups: tuple = ()
    # Each route has its own natal, limit, annual effects on observed seated stars.
    maps: tuple = ()
    landings: tuple = ()


def structure(model,by,dx,age,year):
    """Only structured fields. dx tuples' body elements never read. None != empty."""
    import fe26_run as v  # lazy: runner may import this module itself
    step=year.get('dxStep')
    if type(age) is not int or not 1<=age<=120 or type(year.get('age')) is not int or year['age']!=age or type(step) is not int or step<0 or step not in dx:
        return Pair('period_unknown')
    meta=dx[step][1]; span=v.interval(meta.get('age'))
    if type(meta.get('step')) is not int or meta['step']!=step or not span or not span[0]<=age<=span[1]: return Pair('period_unknown')
    branches=(v.palace(year,by),v.palace(year,by,'taisuiBranch','taisuiPalace'))
    if any(b not in range(12) for b in branches): return Pair('anchor_unknown')
    if branches[0]==branches[1]: return Pair('equivalent')
    groups=[]
    for b in branches:
        p=by.get((b+6)%12,{})
        def known(key,vocab):
            raw=p.get(key)
            if isinstance(raw,(list,tuple)) and all(isinstance(x,str) and x in vocab for x in raw) and len(set(raw))==len(raw): return frozenset(raw)
        groups.append(tuple(known(k,g) for k,g in zip(('majorStars','sha','lucky'),GROUPS)))
    if groups[0]==groups[1] and None not in groups[0]: return Pair('equivalent')
    j=model.get('jz'); natal=None
    if model.get('engine')=='ouranic-v3.2' and type(j) is int and 0<=j<60 and j%10 in model.get('verified_stems',()):
        natal=v.r.annual({'taisuiSihua':v.ROWS[j%10]},v.r.v23.STARS)
    limit=v.limit_profile(model,meta,by)[1]
    landings=tuple((BRANCHES[(b+6)%12],by.get((b+6)%12,{}).get('name')) for b in branches)
    annual=v.r.annual(year,v.r.v23.STARS)
    maps=[]
    for seat_groups in groups:
        seated=frozenset().union(*(g for g in seat_groups if g is not None))
        maps.append(tuple(None if row is None else frozenset((s,h) for s,h in row if s in seated)
                          for row in (natal,limit,annual)))
    return Pair('ok',tuple(groups),tuple(maps),landings)


def compare(pair,reading):
    var=reading.variable
    if pair.reason!='ok': return pair.reason,var
    if reading.reason!='parsed': return reading.reason,var
    clauses={}
    for route,star,layer,effect,landing,ci in reading.atoms:
        present=[]
        for i,g in enumerate(pair.groups):
            seats=g[GROUP[star]]
            if route and route!=('小限','太岁')[i]: present.append(False); continue
            if landing:
                branch,name=pair.landings[i]
                if landing not in BRANCHES and not name: return 'structure_unknown',var
                if landing not in (branch,(name or '').removesuffix('宫')): present.append(False); continue
            if seats is None: return 'structure_unknown',var
            hit=star in seats
            if effect and hit:
                mapping=pair.maps[i][('natal','daxian','annual').index(layer)]
                if mapping is None: return 'structure_unknown',var
                hit=(star,'化'+effect) in mapping
            present.append(hit)
        prev=clauses.get(ci,(True,True))
        clauses[ci]=tuple(a and b for a,b in zip(prev,present))
    support=clauses.values()
    a,b=(all(x[i] for x in support) for i in (0,1))
    mixed=(not a and not b and all(any(x) for x in support))
    return ('both' if a and b else 'minor_only' if a else 'taisui_only' if b else 'mixed' if mixed else 'neither'),var


class BlindAudit:
    """At most one previous chart's 120 signatures; no retained prose. Counts per segment.
    Controls: cyclic next eligible age within actual step; previous chart at same age/step.
    Donors chosen before parsing, not optimized for mismatch. Missing/equivalent counted.
    Optional on_progress(report) every `every` completed charts; no files or stdout.
    """
    def __init__(self,every=16,on_progress=None):
        if type(every) is not int or every<1: raise ValueError('invalid checkpoint interval')
        self._prev={}; self._id=None; self._counts=Counter(); self._n=0
        self.every=every; self.on_progress=on_progress

    def add_chart(self,model,by,dx,years,chart_id):
        from fe26_run import r
        if chart_id is None or len(years)>120: raise ValueError('invalid chart input')
        pairs={}; steps={}; neighbors={}
        for age,(_,meta) in years.items():
            pair=structure(model,by,dx,age,meta); step=meta.get('dxStep')
            pairs[age]=(step,pair)
            if pair.reason=='ok': steps.setdefault(step,[]).append(age)
        for ages in steps.values():
            ages.sort()
            if len(ages)>1: neighbors.update(zip(ages,ages[1:]+ages[:1]))
        for age,(body,_) in years.items():
            step,pair=pairs[age]; peer=self._prev.get(age) if self._id!=chart_id else None
            donors=(pairs[neighbors[age]][1] if age in neighbors else None,peer[1] if peer and peer[0]==step else None)
            for topic,text in body.items():
                if topic not in r.TOPICS: continue
                reading=extract(text)
                def add(arm,out,var): self._counts['/'.join((arm,topic,var,out))]+=1
                add('blind',*compare(pair,reading)); add('unmasked',*compare(pair,extract(text,False)))
                for arm,donor in zip(('wrong_year','wrong_chart'),donors):
                    if pair.reason!='ok': add(arm,pair.reason,reading.variable)
                    elif donor is None: add(arm,'no_control',reading.variable)
                    elif donor==pair: add(arm,'control_equivalent',reading.variable)
                    else: add(arm,*compare(donor,reading))
        self._id=chart_id; self._prev=pairs; self._n+=1
        if self.on_progress and self._n%self.every==0: self.on_progress(self.report())

    def report(self):
        return {'schema':'fe26-blind-v1','charts':self._n,'unit':'annual_topic_segment','counts':dict(self._counts)}
