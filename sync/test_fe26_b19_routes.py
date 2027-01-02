"""Synthetic only. Run in sync with python3 -B -m unittest -v test_fe26_b19_routes"""
import unittest
from fe261_trial import observations
from fe_b18_routes import observations_b18 as parse
from fe261_routes import classify
from fe26_blind import Pair

BASE='小限：本年本宫实坐太阳'
OTHER='太岁：本年本宫实坐太阳'

class RouteAdapterTests(unittest.TestCase):
    def test_legacy(self):
        for x in ('小限有太阳','太岁有天机','本宫有武曲','小限有太阳。太岁有天机','小限本宫：太阳'):
            self.assertEqual(parse(x),observations(x))
    def test_changed(self):
        self.assertIsNone(observations(BASE)[2])
        self.assertEqual(parse(BASE),observations('小限本宫实坐太阳'))
    def test_list(self):
        for lead in ('1. ','2、','• ','- ','· '):
            self.assertEqual(parse(lead+BASE),parse(BASE))
    def test_anchor(self):
        r,_,t=parse('2、太岁盘: 当年对宫实坐紫微、破军')
        self.assertEqual((t,r[0][0]),('taisui_only',1))
        self.assertEqual([v[1] for v in r[0][1].atoms],['紫微','破军'])
    def test_mask(self):
        self.assertEqual(parse(BASE)[0],parse(OTHER)[0])
        self.assertNotEqual(parse(BASE)[1],parse(OTHER)[1])
        self.assertEqual(parse(BASE)[2],'minor_only')
        self.assertEqual(parse(OTHER)[2],'taisui_only')
    def test_swap_and_label_disagreement(self):
        groups=tuple((frozenset([v]),frozenset(),frozenset()) for v in ('太阳','天机'))
        p=Pair('ok',groups,((None,)*3,)*2,((None,None),)*2)
        for s in (BASE, OTHER):
            self.assertEqual(classify((p,p),parse(s)[0]),'minor_only')
            self.assertEqual(classify((p,p),parse(s)[0],True),'taisui_only')
    def test_two_explicit_routes(self):
        x=parse(BASE+'。\n'+OTHER.replace('太阳','天机'))
        self.assertEqual((len(x[0]),x[2]),(2,'mixed'))
    def test_abstentions(self):
        for x in (None, '', BASE*5000, '小限：\n- 本年本宫实坐太阳',
                  '若'+BASE,'“'+BASE+'”',BASE+'？',BASE+'。但有例外',BASE+'。次年另论',
                  BASE.replace('本年','明年'),BASE.replace('实坐','不见'),BASE.replace('实坐','借入'),
                  BASE+'、太阳',BASE+'化忌',BASE+'。对宫有武曲',BASE+'。小限：本年本宫实坐未知星',
                  BASE+'。此为举例','今年建议关注。'+BASE,BASE+'，所以必定升职'):
            with self.subTest(x=str(x)[:16]):
                self.assertFalse(parse(x)[0])
                self.assertIsNone(parse(x)[2])

if __name__=="__main__":
    unittest.main()
