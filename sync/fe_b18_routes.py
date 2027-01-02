"""B18 conservative reader, no I/O or promotion. For use from the project's sync directory.
Return (blind, labelled, explicit_text_reference) with the existing contract.
Always pass the original string separately to scope checks, hashes and audit.
"""
import re
from fe261_trial import observations as _legacy

_STAR = r'(?:紫微|天机|太阳|武曲|天同|廉贞|天府|太阴|贪狼|巨门|天相|天梁|七杀|破军)'
_W = r'[ \t\u3000]*'
_ROW = re.compile(
    rf'(?:(?:[-•·]|[0-9]{{1,3}}[.、]){_W})?'
    rf'(?P<route>小限|太岁)(?:盘)?{_W}[:：]{_W}(?:本年|当年){_W}'
    rf'(?P<anchor>本宫|对宫){_W}实坐{_W}'
    rf'(?P<stars>{_STAR}(?:、{_STAR})?)'
)
_NO = ((), (), None)

def observations_b18(text):
    if not isinstance(text, str) or len(text)>32768:
        return _NO
    legacy = _legacy(text)
    if legacy[0] or not ('：' in text or ':' in text):
        return legacy
    rows=[]
    for fragment in re.split(r'[。；;\r\n]',text):
        unit=fragment.strip()
        if not unit:
            continue
        m=_ROW.fullmatch(unit)
        if not m:
            return _NO
        stars=m['stars'].split('、')
        if len(set(stars))!=len(stars):
            return _NO
        rows.append(m['route']+m['anchor']+'实坐'+m['stars'])
    if not rows:
        return _NO
    blind,labelled,reference=_legacy('。'.join(rows))
    if not reference or len(blind)!=len(rows) or len(labelled)!=len(rows):
        return _NO
    if any(atom[0] for _,rd in blind for atom in rd.atoms):
        return _NO
    return blind,labelled,reference
