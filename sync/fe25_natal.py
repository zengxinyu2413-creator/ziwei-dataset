"""Streaming natal-text discovery, stdlib only, no IO. Counts concern text, not people.

observe takes one segment; report partitions sentence units (overlong segments
count as one unknown). freeze seals the discovery model. load starts a fresh
review report. Both freeze and report return detached JSON-native dictionaries.
Frequent-frame support is a conservative stream estimate, not document frequency.
No chart/topic/row is used as a feature. A form match never implies meaning.
"""
from collections import Counter
from hashlib import blake2b
import re


# Sentence edges surround a variable-length slot; inner clause boundaries give
# a second view when the subject or the conclusion changes. No corpus lexicon.
_mask = re.compile(r'[\da-zA-Z_@./:+-]+')
_break = re.compile(r'[，,；;：:]')
_stop = re.compile(r'[。！!]+')
_exc = re.compile('除非|例外|除外|但是|但|不过|否则|然而')
_cond = re.compile('除非|如果|若|只要|只有|倘|前提|在[^，。\\n]{1,24}时')
_unsafe = re.compile('[“”‘’「」『』（）()【】《》？?"\']')
_CAP, _KEEP, _MAX = 4096, 1024, 2**31-1


def _frames(s):
    t = _mask.sub('#', s)
    chunks = [('s', t)]
    cut = _break.search(t)
    if cut and cut.start() and cut.end() < len(t):
        chunks.append(('j', t[max(0, cut.start()-6):cut.start()] + '|' + t[cut.end():cut.end()+6]))
    keys = set()
    for kind, chunk in chunks:
        for a, b in ((2, 3), (4, 2), (5, 5)):
            if len(chunk) >= a+b:
                key = (kind + chunk[:a] + '\0' + chunk[-b:]).encode('utf8', 'replace')
                keys.add(blake2b(key, digest_size=12).hexdigest())
    return keys


# Full-clause, typed readings. These are the only paths to a public gloss.
# Anchors used for discovery are intentionally not limited to this vocabulary.
_domains = {'做事': '行事', '处事': '行事', '办事': '行事', '性格': '性情', '个性': '性情',
            '为人': '性情', '思考': '思维', '表达': '表达方式', '沟通': '表达方式', '花钱': '消费'}
_traits = {'谨慎': '审慎', '小心': '审慎', '果断': '决断明确', '冲动': '易冲动', '细致': '注重细节',
           '细心': '注重细节', '独立': '自主', '温和': '温和', '内向': '内倾', '外向': '外倾',
           '敏捷': '敏捷', '直接': '直截了当', '节俭': '节制', '大方': '慷慨'}
_types = {'行事':'谨慎 小心 果断 冲动 细致 细心 独立', '性情':'谨慎 温和 内向 外向 独立 冲动',
          '思维':'敏捷 独立', '表达方式':'直接 温和', '消费':'谨慎 冲动 节俭 大方'}
_mod = {'': '陈述', '可能':'可能', '往往':'通常', '通常':'通常', '比较':'相对', '较':'相对', '很':'程度高'}
_guards = {'时间紧迫':'时间紧迫', '压力大':'压力较高', '独处':'独处'}

def _alt(d):
    return '|'.join(sorted(d, key=len, reverse=True))

_body = re.compile(r'(?:你|您|命主)?(?:的)?(' + _alt(_domains) + ')(' + _alt(_mod) + ')(并不|不)?(' + _alt(_traits) + ')')
_guard = re.compile('(除非|如果|若)(' + _alt(_guards) + ')[，,](否则|则)?')
_prefixes = [''] + [p + g + '时：' for g in _guards.values() for p in ('', '非')]
_allowed = {p+d+'：'+m+'·'+n+_traits[t] for p in _prefixes for d, ts in _types.items()
            for t in ts.split() for m in _mod.values() for n in ('', '不具备特征/')}


def _reading(s):
    guard = _guard.match(s)
    prefix = ''
    if guard:
        exc = guard[1] == '除非'
        if exc != (guard[3] == '否则'):
            return None
        prefix = ('非' if exc else '') + _guards[guard[2]] + '时：'
    m = _body.fullmatch(s, guard.end() if guard else 0)
    if m and m[4] in _types[_domains[m[1]]].split():
        return prefix + _domains[m[1]] + '：' + _mod[m[2]] + '·' + ('不具备特征/' if m[3] else '') + _traits[m[4]]


def _tick(table, key):
    table[key] = min(_MAX, table.get(key, 0) + 1)


def _learn(table, key):
    # Batched Misra-Gries cancellation: O(cap) storage, amortized O(1) update.
    if key not in table and len(table) >= _CAP:
        for old in list(table):
            table[old] -= 1
            if not table[old]:
                del table[old]
    else:
        _tick(table, key)


_pairs = dict(zip('“‘「『《（(【〔\"\'', '”’」』》）)】〕\"\''))
_edges = re.compile('[' + re.escape(''.join(_pairs) + ''.join(_pairs.values()) + '。！!；;\n？?') + ']')

def scoped_units(text):
    """Yield (original start, unit, adjacent unresolved scope). Keep islands opaque."""
    stack, units, start = [], [], 0
    for m in _edges.finditer(text):
        ch = m[0]
        if stack and stack[-1] == ch:
            stack.pop()
        elif ch in _pairs:
            stack.append(_pairs[ch])
        elif not stack and ch in '。！!；;\n？?':
            end = m.end() if ch in '？?' else m.start()
            if text[start:end].strip(): units.append((start, text[start:end]))
            start = m.end()
    if text[start:].strip(): units.append((start, text[start:]))
    for i, (off, raw) in enumerate(units):
        prev = units[i-1][1].strip() if i else ''
        nxt = units[i+1][1].strip() if i+1 < len(units) else ''
        blocked = bool(re.match('但|否则|不过|除外|例外|除非(?!.*[，,]否则)|并非如此|不一定如此', nxt)
                       or re.match('仅在|仅当|前提是|此说法不|这一点除', nxt)
                       or (nxt.startswith(('（','(')) and (_exc.search(nxt) or _cond.search(nxt)))
                       or re.match('(?:如果|若|只有|只要|除非|倘)[^，,]*$', prev)
                       or prev.endswith(('，', ',', '：', ':')))
        yield off + len(raw)-len(raw.lstrip()), raw.strip(), blocked


class Natal:
    def __init__(self):
        self._sealed = False
        self._forms = {}
        self._props = {}
        self._counts = dict.fromkeys(('segments', 'units', 'unknown', 'candidate', 'semantic', 'independent_success', 'frozen_hit', 'new_readable', 'condition', 'exception', 'oversize'), 0)
        self._readings = Counter()
        self._hits = Counter()

    def observe(self, topic, text, row_no):
        c = self._counts
        c['segments'] += 1
        if not isinstance(text, str) or len(text) > 32768:
            c['oversize'] += 1
            c['units'] += 1
            c['unknown'] += 1
            return
        for _, s, blocked in scoped_units(text):
            c['units'] += 1
            if len(s) > 1024:
                c['oversize'] += 1
                c['unknown'] += 1
                continue
            c['exception'] += bool(_exc.search(s))
            c['condition'] += bool(_cond.search(s))
            frames = _frames(s)
            label = None if blocked else _reading(s)
            frequent = any(self._forms.get(k, 0) >= 2 for k in frames)
            if self._sealed and frequent:
                for k in frames:
                    if k in self._forms:
                        _tick(self._hits, k)
            if label is not None:
                c['semantic'] += 1
                c['independent_success'] += 1
                if self._sealed:
                    c['frozen_hit' if label in self._props else 'new_readable'] += 1
                _tick(self._readings, label)
            else:
                c['candidate' if frequent else 'unknown'] += 1
            if not self._sealed:
                for k in sorted(frames):
                    _learn(self._forms, k)
                if label:
                    _learn(self._props, label)

    def report(self):
        return {**self._counts, 'propositions': dict(self._readings), 'frame_hits': dict(self._hits)}

    def freeze(self):
        def top(d):
            return dict(sorted(((k,v) for k,v in d.items() if v >= 2), key=lambda z: (-z[1], z[0]))[:_KEEP])
        if not self._sealed:
            self._forms, self._props = top(self._forms), top(self._props)
            self._sealed = True
        return {'version': 1, 'frames': dict(self._forms), 'propositions': dict(self._props)}

    def load(self, snapshot):
        def valid(d, is_form):
            return type(d) is dict and len(d) <= _KEEP and all(type(k) is str and
                (len(k) == 24 and re.fullmatch('[0-9a-f]+', k) if is_form else k in _allowed)
                and type(v) is int and 2 <= v <= _MAX for k, v in d.items())
        if not (type(snapshot) is dict and snapshot.keys() == {'version', 'frames', 'propositions'}
                and type(snapshot['version']) is int and snapshot['version'] == 1
                and valid(snapshot['frames'], True) and valid(snapshot['propositions'], False)):
            raise ValueError('invalid Natal snapshot')
        self.__init__()
        self._forms = dict(snapshot['frames'])
        self._props = dict(snapshot['propositions'])
        self._sealed = True
