"""Bind physical branch rows to the natal map; never inspect prose or flow-time notes."""
import re

PALACES = '命宫 兄弟 夫妻 子女 财帛 疾厄 迁移 仆役 官禄 田宅 福德 父母'.split()
BRANCHES = '子丑寅卯辰巳午未申酉戌亥'
STAR = re.compile(r'(紫微|天机|太阳|武曲|天同|廉贞|天府|太阴|贪狼|巨门|天相|天梁|七杀|破军)(?:\([庙旺得利平闲不陷]\))?(?:化[禄权科忌])?')


def native(record):
    try:
        ming = record['mingBranch']
        if type(ming) is not int or not 0 <= ming < 12:
            return None
        expected = {((ming-i)%12, p) for i,p in enumerate(PALACES)}
        for rows in (record['daxian'], record['flow12']):
            if not isinstance(rows,list) or len(rows)!=12 or not all(type(p['b']) is int for p in rows) or {(p['b'],p['palace']) for p in rows} != expected:
                return None
        out = []
        for p in record['flow12']:
            if p['branch'] != BRANCHES[p['b']]:
                return None
            stars=p['major']; parsed=None
            if isinstance(stars,list) and all(isinstance(s,str) and STAR.fullmatch(s) for s in stars):
                parsed=[STAR.fullmatch(s)[1] for s in stars]
                if len(parsed)!=len(set(parsed)):
                    parsed=None
            out.append(dict(name=p['palace'], branch=p['b'], majorStars=parsed, borrowedFromBranch=p.get('borrowedFromBranch'), borrowedMajorStars=p.get('borrowedMajorStars')))
        return out
    except (KeyError, TypeError, ValueError):
        return None


def career(ps):
    if ps is None:
        return 'unknown'
    stars=next(p['majorStars'] for p in ps if p['name']=='官禄')
    if stars is None or any(p['majorStars'] is None for p in ps):
        return 'unknown'
    flat=[s for p in ps for s in p['majorStars']]
    if len(flat)!=len(set(flat)):
        return 'unknown'
    return 'support' if {'廉贞','贪狼'} <= set(stars) else 'absent'
