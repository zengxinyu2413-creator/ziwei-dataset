import unittest
from collections import Counter
from fe261_trial import Audit,observations
from fe261_binding import inspect
from fe26_blind import Pair

class Trial(unittest.TestCase):
    def setUp(self):
        a=(frozenset(('太阳','武曲')),frozenset(),frozenset());b=(frozenset(('天机','武曲')),frozenset(),frozenset());p=Pair('ok',(a,b),((None,None,None),)*2,(('子','命宫'),('午','迁移')));q=Pair('ok',(b,a),p.maps,p.landings[::-1]); self.s=(p,p);self.d=(q,q)
    def test_classes(self):
        for s,expected in [('小限有太阳','minor_only'),('太岁有天机','taisui_only'),('本宫有武曲','both'),('小限有太阳。太岁有天机','mixed'),('本宫有天府','neither'),('假设太岁有天机','unknown')]:
            a=Audit();a.score(s,self.s,self.d,self.d);self.assertEqual(a.c['masked_'+expected],1)
    def test_no_reference(self):
        a=Audit()
        for _ in range(1560):a.score('本宫有太阳',self.s,self.d,self.d)
        res=a.result(1);self.assertFalse(res['passed']);self.assertIsNone(res['text_reference_agreement'])
    def test_two_classes_suffice(self):
        a=Audit();a.c['scored_charts']=2
        for i in range(3120):a.score(('小限有太阳','太岁有天机')[i%2],self.s,self.d,self.d)
        self.assertTrue(a.result(2)['passed']);self.assertEqual(observations('小限有太阳')[0],observations('太岁有太阳')[0]);a.c['wrong_chart_gain']=0;self.assertFalse(a.result(2)['passed'])
    def test_structural(self):
        by={0:dict(name='命宫',majorStars=['太阳'])};c=Counter()
        def t(s):inspect(s,'natal','career',{},by,None,c)
        t('若太阳入命宫，则并非天机入命宫。');t('只有天机入命宫，才太阳入命宫。');t('若太阳入命宫，则天机入命宫，但太阳入命宫除外。');t('太阳入命宫。');self.assertEqual([c['natal_binding_'+k] for k in ('visited','complete_necessary','complete_sufficient','corroborated','conflict','exception_block')],[4,1,2,1,1,1])
