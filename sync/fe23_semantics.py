"""FE 2.3: offline corpus association miner. report() returns a JSON-ready dict.

A feature set is a COMPLETE inventory for that observation (empty = known absent).
Do not submit missing structure as an empty inventory. One observation per chart,
layer, topic and period. The period is a public relative index, not a date/key.
No corpus access, logging, model calls, private examples or file IO.
"""
import hashlib
import re
from collections import Counter, defaultdict


TOPICS = frozenset('overview personality love career wealth health family children move friends home spirit parents'.split())
LAYERS = ('natal', 'daxian', 'liunian')
STARS = frozenset('紫微 天机 太阳 武曲 天同 廉贞 天府 太阴 贪狼 巨门 天相 天梁 七杀 破军 左辅 右弼 文昌 文曲 天魁 天钺 擎羊 陀罗 火星 铃星 地空 地劫 天马 禄存 红鸾 天喜 天姚 天刑 天哭 天虚'.split())
PALACES = set('命 身 兄弟 夫妻 子女 财帛 疾厄 迁移 仆役 交友 官禄 事业 田宅 福德 父母'.split())
PALACES |= {p+'宫' for p in PALACES}
REL = set('实坐 借入 同宫 对宫 三合 三方 会照 夹宫 空宫 化禄 化权 化科 化忌 star palace major minor same opposite trine borrowed empty has sits sihua natal daxian liunian'.split())
ATOMS = STARS | PALACES | REL


def _valid_feature(s):
    if type(s) is not str or not 1 <= len(s) <= 48:
        return False
    if s.startswith(('限主题:', '年主题:')):
        return s.split(':',1)[1] in ('同宫','对宫','三合')
    if s.startswith('借星:'): return s[3:] in STARS
    parts = re.split(r'[:.@=/+_\-]', s)
    return len(parts) <= 6 and all(x in ATOMS for x in parts) and any(x in STARS or x in PALACES for x in parts)


def _lex(rows):
    return {word: label for label, words in rows.items() for word in words.split()}


# Reusable lexical constituents, not feature->conclusion rules. No topic default
# for the grammatical object: even a career section must actually name it.
OBJECT = _lex({'workload':'工作量', 'work_pressure':'工作压力 职场压力', 'income':'收入 收益',
    'expenses':'开支 支出 花费', 'savings':'积蓄 储蓄', 'assets':'资产', 'debt':'债务 负债',
    'opportunities':'机会 机遇', 'job':'工作 职业 岗位', 'career':'事业', 'school':'学业 学习成绩',
    'residence':'住所 住处 居所', 'property':'房产 不动产', 'travel':'出行 外出',
    'cooperation':'合作', 'disputes':'纠纷 争执 争吵', 'social_contacts':'社交活动 人际往来',
    'family_relations':'家庭关系 家人关系', 'partner_relations':'夫妻关系 伴侣关系 感情',
    'health':'健康 健康状况', 'sleep':'睡眠 睡眠质量', 'mood':'情绪 心情', 'stress':'压力',
    'parent_relations':'亲子关系', 'friend_relations':'朋友关系 人际关系', 'support':'助力 支持',
    'responsibility':'责任 职责', 'risk':'风险', 'finances':'财务状况 财运', 'marriage':'婚姻',
    'team':'团队', 'resources':'资源', 'communication':'沟通', 'conflict':'矛盾 冲突'})
PRED = _lex({'increase':'增加 增多 上升 增长 提高', 'decrease':'减少 下降 降低 减轻',
    'improve':'改善 好转 转好', 'worsen':'恶化 转差', 'fluctuate':'波动 起伏',
    'stable':'稳定 平稳', 'change':'变动 变化 改变', 'blocked':'受阻 受挫', 'smooth':'顺利 顺畅',
    'tense':'紧张', 'harmonious':'和睦 融洽 和谐', 'frequent':'频繁', 'disrupted':'中断'})
# Event verbs carry their own grammatical object; never infer one from the topic.
EVENT = {'搬家':('relocate','residence'), '迁居':('relocate','residence'), '置业':('purchase','property'),
    '升职':('promotion','job'), '晋升':('promotion','job'), '转职':('change','job'), '换工作':('change','job'),
    '破财':('loss','assets'), '失眠':('disrupted','sleep'), '离职':('leave','job'), '结婚':('form','marriage')}
MOD = _lex({'possible':'可能 或许 有机会', 'tendency':'容易 易 往往 常常', 'advised':'适宜 宜 应当 应该', 'certain':'必然 必定'})
NEG = ('不会','没有','并未','并非','不','未')


def _alt(words):
    return '(?:'+'|'.join(map(re.escape, sorted(words,key=lambda x:(-len(x),x))))+')'


_mod = '(?P<mod>'+_alt(MOD)+')?(?P<neg>'+_alt(NEG)+')?'
_time = r'(?:本年|今年|此年|本限|此时|你|您)?'
DOMAIN = _lex({'household':'家庭', 'personal':'个人', 'work':'工作 职场', 'external':'外部', 'investment':'投资'})
ACTION = _lex({'limit':'控制 节制', 'adjust':'调整', 'maintain':'维持 保持', 'avoid':'避免 防范',
               'attend_to':'注意 关注 留意', 'strengthen':'加强', 'obtain':'获得 得到', 'face':'面临 面对'})
_object = '(?P<domain>'+_alt(DOMAIN)+')?(?P<obj>'+_alt(OBJECT)+')'
_NP = re.compile(_time+_object+_mod+'(?:有所)?(?P<pred>'+_alt(PRED)+')')
_ACTION = re.compile(_time+_mod+'(?P<verb>'+_alt(ACTION)+')'+_object)
_VP = re.compile(_time+_mod+'(?P<event>'+_alt(EVENT)+')')
_GUARD = re.compile('(?:若|当|如果)('+_alt(STARS)+')(?:入|坐守)('+_alt(PALACES)+')(?:时)?[,，](?:则)?')
_EXCEPTION = re.compile('除非|例外|但是|不过|否则|然而|除外|但')
_CONDITIONAL = re.compile('如果|若|倘|只要|只有|前提|视情况')


def _parse(sentence):
    if _EXCEPTION.search(sentence): return None, 'unresolved_exception'
    guard = _GUARD.match(sentence)
    condition = 'none'
    if guard:
        condition = 'sits:'+guard[1]+':'+guard[2]
        sentence = sentence[guard.end():]
    if _CONDITIONAL.search(sentence): return None, 'unresolved_condition'
    m = _NP.fullmatch(sentence) or _VP.fullmatch(sentence) or _ACTION.fullmatch(sentence)
    if not m:
        return None, 'unresolved_negation' if any(n in sentence for n in NEG) else 'unresolved_context'
    if 'event' in m.groupdict(): pred, obj = EVENT[m['event']]
    else:
        pred = ACTION[m['verb']] if 'verb' in m.groupdict() else PRED[m['pred']]
        obj = OBJECT[m['obj']]
        if m['domain']: obj = DOMAIN[m['domain']]+'.'+obj
    return (pred,obj,MOD.get(m['mod'],'asserted'),condition,bool(m['neg'])), 'classified'


class _Cell:
    def __init__(self):
        self.seen = 0
        self.features = defaultdict(int)
        self.claims = defaultdict(int)


class _Split:
    def __init__(self):
        self.ids = {}
        self.cells = defaultdict(dict)
        self.texts = set()
        self.classes = set()
        self.audit = Counter()


def _counts(masks):
    total, yes, no = masks
    return dict(total=total.bit_count(), support=(yes & ~no).bit_count(), opposed=(no & ~yes).bit_count(),
                mixed=(yes & no).bit_count(), unknown=(total & ~(yes|no)).bit_count())


def _evaluate(data, scope, feature, claim, detail):
    unions = [[0]*3 for _ in range(2)]
    periods = []
    contrary = (*claim[:-1],not claim[-1])
    opposites = {'increase':'decrease','decrease':'increase','improve':'worsen','worsen':'improve'}
    opposite = (opposites.get(claim[0]),*claim[1:]) if not claim[-1] else None
    local_mixed = 0
    for p,c in sorted(data.cells.get(scope,{}).items()):
        feature_mask = c.features.get(feature,0)
        row = {}
        for i,(name,mask) in enumerate((('present',feature_mask),('control',c.seen & ~feature_mask))):
            m = (mask, mask & c.claims.get(claim,0), mask & (c.claims.get(contrary,0) | c.claims.get(opposite,0)))
            if i==0: local_mixed |= m[1] & m[2]
            for j,v in enumerate(m): unions[i][j] |= v
            if detail: row[name] = _counts(m)
        if detail: periods.append(dict(period=p,**row))
    a,b = map(_counts,unions)
    return dict(present=a,control=b,periods=periods,not_applicable=(unions[1][0]&~unions[0][0]).bit_count(),
                same_period_mixed_charts=local_mixed.bit_count(),cross_period_only_mixed_charts=a['mixed']-local_mixed.bit_count(),
                unobserved=len(data.ids)-(unions[0][0]|unions[1][0]).bit_count(),
                present_and_control=(unions[0][0]&unions[1][0]).bit_count())


class Miner:
    def __init__(self):
        self._data = {s:_Split() for s in ('discovery','holdout')}
        self._rank = None

    def add(self,split,chart,layer,topic,period,text,features):
        if split not in self._data or (split=='holdout') != (self._rank is not None):
            raise ValueError('invalid split or phase')
        if (type(chart) is not int or type(period) is not int or not -1 <= period <= 120 or
                layer not in LAYERS or topic not in TOPICS or type(text) is not str or
                type(features) is not set or not all(map(_valid_feature,features))):
            raise ValueError('invalid observation or structure vocabulary')
        d = self._data[split]
        if chart not in d.ids and (len(d.ids) >= (96 if split=='discovery' else 32) or
                                   (split=='holdout' and chart in self._data['discovery'].ids)):
            raise ValueError('chart overlap or quota exceeded')
        bit = 1 << d.ids.setdefault(chart,len(d.ids))
        cells = d.cells[layer,topic]
        if period not in cells: cells[period] = _Cell()
        c = cells[period]
        if c.seen & bit: raise ValueError('duplicate chart observation')
        c.seen |= bit
        for f in features: c.features[f] |= bit
        # Keep punctuation within a sentence: do not detach consequents, quoted
        # speech, questions or contrast clauses. Cross-sentence exceptions veto
        # the adjacent sentence; antecedents with no consequent are not carried.
        sentences = [s.strip() for s in re.split(r'[。！!；;\n]+',text) if s.strip()]
        for i,s in enumerate(sentences):
            d.texts.add(hashlib.sha256(s.encode()).digest())
            claim,reason = _parse(s)
            if claim and ((i and (_CONDITIONAL.search(sentences[i-1]) or _EXCEPTION.search(sentences[i-1]))) or
                          (i+1<len(sentences) and _EXCEPTION.search(sentences[i+1]))):
                claim,reason = None,'unresolved_context'
            claims = [claim] if claim else []
            if reason=='unresolved_context' and not claim and not _CONDITIONAL.search(s) and not _EXCEPTION.search(s) and ',' in s.replace('，',',') and len(sentences)==1:
                # Only detach coordinated propositions when every part parses.
                parts = [_parse(part.strip())[0] for part in re.split('[，,]',s)]
                if all(parts): claims,reason = parts,'classified'
            d.audit[reason] += 1
            for claim in claims:
                c.claims[claim] |= bit
                d.classes.add((layer,topic,claim))
                d.audit['negated' if claim[-1] else 'affirmed'] += 1
        d.audit['sentence_occurrences'] += len(sentences)

    def freeze(self):
        d = self._data['discovery']
        if self._rank is not None or len(d.ids)!=96: raise ValueError('requires 96 discovery charts, once')
        rank = []
        for scope,cells in sorted(d.cells.items()):
            rows = []
            features = set().union(*(c.features for c in cells.values()))
            claims = set().union(*(c.claims for c in cells.values()))
            for f in features:
                for q in claims:
                    r = _evaluate(d,scope,f,q,False); a,b = r['present'],r['control']
                    if min(a['support'],b['total']) < 2: continue
                    # Unknowns stay in denominator. Rank textual enrichment, not
                    # probability of the predicted event. No holdout tuning.
                    gap = a['support']/a['total'] - b['support']/b['total']
                    if gap > 0 and a['support'] > a['opposed']+a['mixed']:
                        rows.append((-gap,-a['support'],scope,f,q))
            rank.extend(sorted(rows)[:32])  # separate budget per layer/topic
        self._rank = tuple(sorted(rank))

    def report(self):
        if self._rank is None: raise ValueError('freeze before reporting')
        cards = []
        for score,_,scope,f,q in self._rank:
            card = dict(layer=scope[0],topic=scope[1],feature=f,discovery_gap=-score,
                        claim=dict(predicate=q[0],object=q[1],modality=q[2],condition=q[3],
                                   polarity='negated' if q[4] else 'affirmed'))
            for s,d in self._data.items(): card[s] = _evaluate(d,scope,f,q,True)
            cards.append(card)
        return dict(version='2.3',complete=len(self._data['holdout'].ids)==32,candidates=cards,
                    period_counts_independent=False, scope='FE text associations only',
                    diversity_met=len({c['topic'] for c in cards})>=2 and any(c['layer']!='natal' for c in cards),
                    audit={s:dict(charts=len(d.ids),unique_trimmed_sentences=len(d.texts),
                                  semantic_classes=len(d.classes),**d.audit) for s,d in self._data.items()})
