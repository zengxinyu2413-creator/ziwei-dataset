"""Boundaries for the V26 adapter; V25 stays frozen."""
import re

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
                       or re.match('(?:如果|若|只有|只要|除非|倘)[^，,]*$', prev)
                       or prev.endswith(('，', ',', '：', ':')))
        yield off + len(raw)-len(raw.lstrip()), raw.strip(), blocked
