"""B21 synthetic cases only. No input text from the dataset."""
import unittest
from collections import Counter
from unittest.mock import patch

import fe261_campaign as campaign
from fe261_binding import inspect
from fe26_blind import Pair
from fe262_diag import B19Diagnostic
from test_fe26_b19_integration import serialized_chart

def bind(text, layer='natal'):
    by = {0: dict(name='命宫',majorStars=['紫微']),
          4: dict(name='官禄',majorStars=['天机','天梁']),
          5: dict(name='仆役',majorStars=['天同'])}
    c = Counter()
    inspect(text,layer,'career',{},by,dict(b=0,palace='命宫'),c)
    return Counter({k.removeprefix(layer+'_binding_'):v for k,v in c.items()})

class AliasTest(unittest.TestCase):
    def test_alias_sufficient(self):
        for layer in ('natal','daxian'):
            for s in ('若天机入事业宫，则天机入官禄宫。','若天同入仆役宫，则天同入交友宫。'):
                with self.subTest(s=s,layer=layer):
                    c = bind(s,layer)
                    self.assertEqual((c['restatement'],c['corroborated']),(1,0))

    def test_alias_necessary(self):
        c = bind('只有事业宫实坐天机，才天机入官禄宫。')
        self.assertEqual((c['restatement'],c['corroborated']),(1,0))

    def test_distinct_assertion(self):
        c = bind('若天机入事业宫，则天梁入官禄宫。')
        self.assertEqual((c['restatement'],c['corroborated']),(0,1))

    def test_negative_is_not_restatement(self):
        c = bind('若天机入事业宫，则并非天机入官禄宫。')
        self.assertEqual((c['restatement'],c['conflict']),(0,1))

    def test_distinct_time(self):
        self.assertEqual(bind('若天机入事业宫，则大限天机入官禄宫。')['corroborated'],0)

    def test_loss_reason(self):
        c = bind('若天机入事业宫，则企业盈利。')
        self.assertEqual((c['b21_unparsed_outcome'],c['corroborated']),(1,0))

class AuditTest(unittest.TestCase):
    def setUp(self):
        groups = tuple((frozenset([s]),frozenset(),frozenset()) for s in ('太阳','天机'))
        p = Pair('ok',groups,((None,)*3,)*2,((None,None),)*2)
        self.sig=(p,p)
        self.a=B19Diagnostic()

    def test_partial_never_scores(self):
        for tail in ('事业稳定。','但有例外。','次年另论。'):
            self.assertFalse(self.a.score('小限：本年本宫实坐太阳。'+tail,self.sig,None,None))
        self.assertEqual(self.a.c['scored'],0)
        self.assertEqual(self.a.c['b21_partial_only'],3)

    def test_no_route_or_ineligible(self):
        self.a.score('本宫有太阳',self.sig,None,None)
        self.a.score('太岁有太阳',None,None,None)
        self.assertEqual((self.a.c['b21_no_label'],self.a.c['b21_taisui_marker']),(1,0))

    def test_both_markers(self):
        self.a.score('小限有太阳。太岁有天机',self.sig,None,None)
        self.assertEqual((self.a.c['b21_both_marker'],self.a.c['b21_referenced']),(1,1))

    def test_real_entry_and_counts(self):
        with patch.object(campaign,'Experiment',B19Diagnostic):
            res=campaign.measure([serialized_chart()],1,'01',set(),0)
        r=res['routes']
        diag=r['b21']
        self.assertEqual(diag['segments'],r['counts']['eligible_segments'])
        self.assertEqual(diag['referenced'],3)
        self.assertEqual((r['counts']['scored'], r['counts']['correct']),(3,2))
        self.assertFalse(res['passed'])
        self.assertFalse(r['independent_gold'])
        self.assertTrue(r['label_ceiling_rules_out_pass'])

class PeriodTest(unittest.TestCase):
    @staticmethod
    def evaluate(text):
        from fe26_run import evaluate
        c=Counter()
        by={0:dict(name='命宫',majorStars=['太阳']),1:dict(name='父母',majorStars=['天梁'])}
        evaluate({},by,'liunian','career',text,dict(b=0,palace='命宫',age=[1,10]),
                 dict(b=0,palace='命宫',taisuiBranch=1,taisuiPalace='父母'),c)
        return c

    def test_route_basis(self):
        a=self.evaluate('若流年太阳入命宫，事业稳定。')
        b=self.evaluate('若太岁太阳入命宫，事业稳定。')
        self.assertEqual((a['b21_annual_default_anchor'],a['b21_annual_explicit_route_atom']),(1,0))
        self.assertEqual((b['b21_annual_default_anchor'],b['b21_annual_explicit_route_atom']),(0,1))

    def test_inapplicable_and_excepted(self):
        c=self.evaluate('若天机入命宫，事业稳定，但太阳入命宫除外。')
        self.assertEqual((c['liunian_b21_guard_false_exception_active'],c['liunian_bound']),(1,0))

    def test_behavior_unresolved(self):
        c=self.evaluate('若把节奏放慢，精力就能守住。')
        self.assertEqual((c['liunian_b21_nonchart_atom'],c['liunian_bound']),(1,0))


if __name__=='__main__':
    unittest.main()
