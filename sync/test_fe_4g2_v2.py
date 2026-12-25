from fe_4g2_v2 import propositions,vote

def rows(s): return list(propositions(s))
a=rows('若见吉星。此时你会得到协助，但你不会得到收入，除非逢煞星。')
assert len(a)==2 and all(r[:3]==('encounter:吉星','encounter:煞星',True) for r in a)
assert a[0][-1][1]==0 and a[1][-1][1]==1
assert not rows('若见吉星。也许。此时你会得到协助。')
assert not rows('如果情况未知，你会得到协助。')
assert not rows('你会得到协助，但对象未定。')
assert len(rows('如果逢吉星，你会得到收入，并且你会得到协助。'))==2
for i,(p,stars) in enumerate([('官禄宫',('廉贞','贪狼')),('命宫',('紫微','破军')),('财帛宫',('武曲','七杀')),('夫妻宫',('廉贞','贪狼'))]):
    pred='借对宫' if i==3 else '坐'; t=pred+'与'.join(stars)
    assert vote(p+t,i,stars)[0]=='support'
    assert vote(p+'并非'+t,i,stars)[0]=='conflict'
    assert vote(p+t+'。'+p+'并非'+t,i,stars)[0]=='mixed'
    assert vote('研究'+p+t+'的说法',i,stars)[0]=='unknown'
    assert vote(p+t,i,False)[0]=='not_applicable' and vote(p+t,i,None)[0]=='unknown'
from fe_scope21 import scoped, identifiable
from collections import Counter

def check(s): return list(scoped(s, Counter()))
x = '如果本宫不见吉星，你会得到协助，否则你不会得到协助'
assert check(x) and check(x)[0][0][2]=='不见'
for bad in (x.replace('不会','会'),x.replace('不会得到协助','不会破财'),x+'，另有条件','有人说'+x,x.replace('如果','只有')):
    assert not check(bad)
assert check(x.replace('如果','只有').replace('，你','，你才',1))
assert not identifiable([Counter(unknown=16)]*4,{})
print('V2_SCOPE_AND_DIFFERENTIAL_OK')
