from fe_4g2 import parse

a=parse('若遇甲，您容易得到样品，除非库存不足'); b=parse('如果逢甲，你易获得样品，除非库存不足'); assert a and a==b
n=parse('若遇甲，你不易获得样品，除非库存不足'); assert n==(a[0],1) and a[1]==0
assert a!=parse('你容易得到样品') and a!=parse('若遇甲，你容易得到样品')
assert a!=parse('若遇乙，你容易得到样品，除非库存不足')
assert parse('得到样品，但不能使用') is None and parse('可能不适合写作') is None
assert parse('减少误差')[0][3]=='decrease'
print('GRAMMAR_CHECK_OK')
