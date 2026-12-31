import unittest
from fe262_diag import Diagnostic,ratio
from fe26_blind import Pair

class DiagnosticTest(unittest.TestCase):
    def test_counts(self):
        a=Diagnostic();g=tuple((frozenset([star]),frozenset(),frozenset()) for star in ['太阳','天机']);p=Pair('ok',g,((None,)*3,)*2,((None,None),)*2);d=Pair('ok',g[::-1],p.maps,p.landings);s=(p,p);y=(d,d)
        for text,reason in [('本宫有太阳','missing_label'),('小限待定','semantic_unbound'),('若小限有太阳','scope_unresolved'),('小限有未知','syntax_failed'),('小限有太阳','reference_bound')]:
            a.score(text,s,y,y);self.assertEqual(a.c['first_'+reason],1)
        a.score('太岁有天机',None,None,None);self.assertEqual(a.c['first_facts_unavailable'],1);self.assertEqual(a.c['swap_reversal'],2);self.assertEqual(a.c['wrong_chart_changed'],2);self.assertEqual(a.c['wrong_year_changed'],2);self.assertIsNone(ratio(0,0))
