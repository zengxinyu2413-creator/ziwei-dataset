"""Closed conditional contrasts. Never export captures or infer chart facts."""
import re
from collections import Counter

C = r'(?P<mode>如果|若|只要|只有)(?P<subject>本宫|对宫)?(?P<op>没有|不见|见|逢|遇到)(?P<object>化忌|煞星|吉星|禄存)(?:的话|时)?'
P = r'(?P<who>你)(?P<modal>不会|会|不容易|容易)(?P<event>得到协助|得到收入|破财|遇到阻碍|得到帮助)'
condition = re.compile(C)
outcome = re.compile(P)
marks = re.compile(r'如果|若|只要|只有|除非|否则|的话')

def signed(p):
    m = outcome.fullmatch(p)
    if m:
        modal = m['modal']
        return m['who'], modal.removeprefix('不'), m['event'], modal.startswith('不')

def scoped(text, counts):
    for s in re.split(r'[。！？!?\n]', text):
        if not marks.search(s): continue
        parts = re.split('[，,；;]', s.strip())
        g = condition.fullmatch(parts[0]); counts['marked'] += 1
        if not g:
            counts['unbound_guard'] += 1; continue
        if len(parts) not in (2,3):
            counts['unresolved_scope'] += 1; continue
        clause = parts[1].removeprefix('那么')
        link = re.match(r'你(才|就|则)', clause)
        if (g['mode']=='只有') != bool(link and link[1]=='才'):
            counts['unresolved_scope'] += 1; continue
        a = signed('你'+clause[link.end():] if link else clause); b = None
        if not a:
            counts['unresolved_outcome'] += 1; continue
        if len(parts)==3:
            if parts[2].startswith('否则'): b = signed(parts[2][2:])
            if not b or b[:3]!=a[:3] or b[-1]==a[-1]:
                counts['unresolved_alternative'] += 1; continue
        counts['bound'] += 1; counts['explicit_flip'] += bool(b)
        yield (g['mode'],g['subject'],g['op'],g['object']), b, False, '', (a,a[-1])

def identifiable(families, layers):
    return all(f['support']+f['conflict']+f['mixed'] for f in families) and all(layers[l]['explicit_flip'] for l in ('natal','daxian','liunian'))
