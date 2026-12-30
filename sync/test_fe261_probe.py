import unittest
from fe261_forms import diagnose
from fe261_routes import Pair,extract,classify
from fe261_probe import model

class Adapter(unittest.TestCase):
    def test_model(self):self.assertEqual(model()['eligible'],0)
    def test_routes(self):
        a=(frozenset(('紫微','天府')),frozenset(),frozenset()); b=(frozenset(('太阳','天府')),frozenset(),frozenset());p=Pair('ok',(a,b),((None,None,None),)*2,(('子','命宫'),('午','迁移'))); sig=(p,p)
        for s,k in [('本宫有紫微','minor_only'),('太岁有太阳','taisui_only'),('本宫有天府','both'),('小限有紫微。对宫有太阳','mixed'),('本宫有天同','neither'),('若本宫有天府','unknown')]:self.assertEqual(classify(sig,extract(s)),k)
        self.assertEqual(classify(sig,extract('太岁有紫微'),True),'taisui_only');self.assertEqual(extract('小限有紫微'),extract('太岁有紫微'))
    def test_direction(self):
        by={0:dict(name='命宫',majorStars=['天府'])}
        q=diagnose('若本命命宫有天府，你容易疲倦。','natal',by);self.assertEqual(q['guard_met_sufficient'],1)
        q=diagnose('只有本命命宫有天府，你才容易疲倦。','natal',by);self.assertEqual(q['guard_met_necessary'],1);self.assertEqual(q['guard_met_sufficient'],0)
        self.assertFalse(diagnose('如果努力，你容易疲倦。','natal',by)['facts_bound'])
