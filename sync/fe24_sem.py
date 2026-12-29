"""Offline FE clause extractor. Emits occurrences in order; no IO or text cache.

Conditions: none, sits:STAR:PALACE, not_sits:STAR:PALACE. The latter is a
restriction on applicability, not a claim about what happens in the exception.
"""
import re
import fe23_semantics as v

_alt = v._alt
OBJ = {**v.OBJECT, **v._lex({'cooperation_progress': '合作进度', 'cooperation_relations': '合作关系',
    'project': '项目 计划', 'funds': '资金', 'contacts': '人脉', 'skills': '技能 能力',
    'performance': '业绩 工作表现', 'duties': '任务', 'investment': '投资'})}
# Additional event verbs are lexical units with explicit built-in arguments.
EVENT = {**v.EVENT, '调岗': ('transfer', 'job'), '复职': ('resume', 'job'),
    '失业': ('lose_job', 'job'), '创业': ('start_business', 'career'), '退休': ('retire', 'job'),
    '购房': ('purchase', 'property'), '卖房': ('sell', 'property'), '迁宅': ('relocate', 'residence'),
    '订婚': ('engage', 'partner_relations'), '离婚': ('dissolve', 'marriage'),
    '复合': ('reconcile', 'partner_relations'), '负债累累': ('burdened', 'debt')}
# Restrict new relational senses to known argument classes (e.g. not 资产疏远).
FRAMES = {
    'ease': ('缓解 舒缓', 'stress work_pressure conflict'),
    'accelerate': ('加快 提速', 'cooperation_progress'),
    'stall': ('停滞', 'project cooperation_progress career'),
    'delay': ('延期 延后', 'project travel'),
    'recover': ('恢复', 'health sleep income communication'),
    'distance': ('疏远', 'friend_relations family_relations partner_relations cooperation_relations parent_relations'),
    'intensify': ('加剧 激化', 'conflict disputes stress work_pressure'),
    'accumulate': ('累积 积累', 'debt assets resources savings'),
    'expand': ('拓展 扩大', 'contacts team'),
    'shortage': ('短缺 不足', 'resources funds'),
    'arrive': ('出现 来临', 'opportunities risk conflict'),
    'resolve': ('化解', 'conflict disputes'),
}
PRED = {**v.PRED, **v._lex({k: a for k, (a, _) in FRAMES.items()})}
TYPES = {k: frozenset(b.split()) for k, (_, b) in FRAMES.items()}
_mod = '(?P<m>'+_alt(v.MOD)+')?(?P<n>'+_alt((*v.NEG, '并不', '并没有', '未曾'))+')?'
_obj = '(?P<d>'+_alt(v.DOMAIN)+')?(?P<o>'+_alt(OBJ)+')'
_np = re.compile(v._time + _obj + _mod + '(?:有所|逐渐|逐步|明显)?(?P<p>'+_alt(PRED)+')')
_vp = re.compile(v._time + _mod + '(?:(?P<e>'+_alt(EVENT)+')|(?P<a>'+_alt(v.ACTION)+')'+_obj+')')
_guard = re.compile('(除非|如果|若|当)('+_alt(v.STARS)+')(入|坐守)('+_alt(v.PALACES)+')(?:时)?[，,]\\s*(否则|则)?')
_frame = re.compile('(?:从整体来看|整体而言|总体来看|就事业而言|在工作方面|在财务方面)[,，]\\s*')
_join = re.compile(r'\s*(?:[,，]\s*(?:同时|并且|而且|且)?|同时|并且|而且)\s*')
_end = re.compile(r'[。！!；;\n]+')
# No Python-level loop over vocabulary per segment. Every derivation contains
# an entire object or lexical event, even under a modal or negation.
AREAS = {**OBJ, **v._lex({'mindset': '内心状态', 'home_property': '家宅与房产',
    'children_juniors': '子女与晚辈', 'parents_elders': '父母与长辈', 'siblings_cooperation': '手足与合作',
    'friends_contacts': '朋友与人际', 'travel_environment_change': '外出与环境变动'})}
SHIFTS = v._lex({'fluctuation': '起伏 波动 震荡', 'disruption': '折腾', 'setback': '波折',
                 'change': '变动', 'turn': '转折'})
KIN = v._lex({'self_child_relations': '孩子 子女', 'self_partner_relations': '另一半 伴侣',
              'self_sibling_relations': '兄弟姐妹'})
_shift = re.compile('(?:这一年|这十年)?('+_alt(AREAS)+')(?:这块|上)('+_alt(v.MOD)+')?(没有|不会有|有)额外的大('+_alt(SHIFTS)+')')
_kin = re.compile('(?:你|您)(?:与|和)('+_alt(KIN)+')之间('+_alt(v.MOD)+')?(没有|有)隔阂')
_rating = re.compile('('+_alt(AREAS)+')阻力多')
_period = re.compile(r'(?:\d{1,3}[–-]\d{1,3}\s*岁这十年|\d{4}\s*年你虚岁\s*\d{1,3})[,，]\s*')
_bold = re.compile(r'\*\*([^*\n]+)\*\*')
_hit = re.compile(_alt((*AREAS, *EVENT, *KIN)))
_unsafe = re.compile('[“”‘’「」『』《》"\'？?（）()：:]')
_scope = re.compile('若|当|如果|除|前提|只有|只要|倘|例外|但|否则|然而|不过|假设|据说|假如|未必|不一定|举例|例如|是否|传闻')
_exception = re.compile('除|例外|但|否则|然而|不过')


def _clause(s, condition):
    if m := _shift.fullmatch(s):
        return ('additional_major_' + SHIFTS[m[4]], AREAS[m[1]], v.MOD.get(m[2], 'asserted'), condition, m[3] != '有')
    if m := _kin.fullmatch(s):
        return ('estrangement', KIN[m[1]], v.MOD.get(m[2], 'asserted'), condition, m[3] == '没有')
    if m := _rating.fullmatch(s):
        return ('many_obstacles', AREAS[m[1]], 'asserted', condition, False)
    m = _np.fullmatch(s)
    if m:
        pred, obj = PRED[m['p']], OBJ[m['o']]
        if pred in TYPES and obj not in TYPES[pred]:
            return None
    else:
        m = _vp.fullmatch(s)
        if not m:
            return None
        if m['e']:
            pred, obj = EVENT[m['e']]
        else:
            pred, obj = v.ACTION[m['a']], OBJ[m['o']]
    if m['d']:
        obj = v.DOMAIN[m['d']] + '.' + obj
    return pred, obj, v.MOD.get(m['m'], 'asserted'), condition, bool(m['n'])


def _sentence(s):
    s = _bold.sub(r'\1', s)
    if _unsafe.search(s):
        return ()
    pos = _frame.match(s) or _period.match(s)
    start = pos.end() if pos else 0
    guard = _guard.match(s, start)
    cond = 'none'
    if guard:
        excepted = guard[1] == '除非'
        if excepted != (guard[5] == '否则'):
            return ()
        cond = ('not_sits:' if excepted else 'sits:') + guard[2] + ':' + guard[4]
        start = guard.end()
    body = s[start:]
    # A following independent favorable observation does not cancel the first
    # proposition. Don't strip an alternative, attribution or qualification.
    lead, sep, tail = re.split(r'([，,])', body, maxsplit=1) if re.search('[，,]', body) else (body, '', '')
    if sep and not _scope.search(tail) and not re.search('或|才|仅|只|不实|不准|不成立|说法|并非|不是|未必', tail):
        if tail.startswith('好在') and _shift.fullmatch(lead):
            return [_clause(lead, cond)]
        kin = _kin.fullmatch(lead)
        if kin and tail.startswith(kin[1]):
            return [_clause(lead, cond)]
    parts = _join.split(body, maxsplit=16)
    atoms = []
    for part in parts:
        atom = _clause(part, cond)
        if atom is None:
            return ()  # never salvage a claim from an unresolved construction
        atoms.append(atom)
    return atoms


_pairs = dict(zip('“‘「『《（(【〔\"\'', '”’」』》）)】〕\"\''))
_delim = re.compile('[' + re.escape(''.join(_pairs) + ''.join(_pairs.values())) + ']')


def _outside(text):
    # Shield internal stops; a sentinel prevents joining across an aside.
    stack = []
    start = 0
    for m in _delim.finditer(text):
        ch = m[0]
        if stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                start = m.end()
        elif ch in _pairs:
            if not stack:
                yield text[start:m.start()] + '：'
            stack.append(_pairs[ch])
    if not stack:
        yield text[start:]


def extract(text):
    """Yield bounded 5-tuples. Unknown material inside a coordination vetoes it."""
    if not _hit.search(text):
        return
    text = ''.join(_outside(text))
    sentences = [s.strip() for s in _end.split(text) if s.strip()]
    for i, s in enumerate(sentences):
        if len(s) > 768 or not _hit.search(s):
            continue
        atoms = _sentence(s)
        if not atoms:
            continue
        if i and atoms[0][3] == 'none' and _scope.search(sentences[i-1]):
            continue
        if i+1 < len(sentences) and _exception.search(sentences[i+1]):
            continue
        yield from atoms
