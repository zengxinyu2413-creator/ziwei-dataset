"""Synthetic tests with the actual FE261 control code on PYTHONPATH."""
import unittest
import json
from fe26_blind import Pair
from fe261_trial import Audit
from fe262_probe import ProbeAudit


class ProbeTests(unittest.TestCase):
    def setUp(self):
        a = (frozenset(['太阳','武曲']),frozenset(),frozenset())
        b = (frozenset(['天机','武曲']),frozenset(),frozenset())
        p = Pair('ok',(a,b),((None,None,None),)*2,(('子','命宫'),('午','迁移')))
        q = Pair('ok',(b,a),p.maps,p.landings[::-1])
        self.p, self.q = (p,p), (q,q)

    def stats(self,*texts):
        audit = ProbeAudit()
        for t in texts:
            audit.score(t,self.p,self.q,self.q)
        return audit.summary({})

    def test_no_change_to_gate(self):
        a, b = Audit(), ProbeAudit()
        for i in range(1560):
            s = ['小限有太阳','太岁有天机','普通描述。太岁有天机。','本宫有太阳','太岁有天机。假设A'][i%5]
            for obj in (a,b):
                obj.score(s,self.p,self.q,self.q)
        self.assertEqual(a.result(1),b.result(1))
        self.assertEqual(a.c,b.c)
        self.assertNotIn('passed',b.summary({}))

    def test_no_marker(self):
        d=self.stats(*['对宫有太阳']*45)
        self.assertTrue(d['legacy_segments']['markers_insufficient'])
        self.assertIsNone(d['shadow_clauses']['C_over_S'])
        self.assertEqual(d['legacy_segments']['min_S'],9)

    def test_scope(self):
        for t in ['例如小限有太阳','小限有太阳。但有例外。','假设。小限有太阳','太岁有天机。明年会变','“小限有太阳”','小限有太阳？','小限有太阳。仅在特定条件下']:
            with self.subTest(t=t):
                self.assertEqual(self.stats(t)['shadow_clauses']['S'],0)

    def test_shadow_only(self):
        d=self.stats('说明文字。小限有太阳。太岁有天机。')
        self.assertEqual(d['legacy_segments']['R'],0)
        self.assertEqual(d['shadow_segments']['segments_S'],1)
        for k in ['L','R','S','C','wrong_year_pairs','wrong_chart_pairs']:
            self.assertEqual(d['shadow_clauses'][k],2)
        self.assertEqual(d['shadow_clauses']['swap_mismatch'],0)
        self.assertNotIn('说明文字',json.dumps(d,ensure_ascii=False))

    def test_contradiction(self):
        t=self.stats('太岁有太阳')['shadow_clauses']
        self.assertEqual([t['S'],t['C']],[1,0])

    def test_unresolved_grammar(self):
        t=self.stats('太岁有太阳化忌')['shadow_clauses']
        self.assertEqual(t['grammar_rejected'],1)

    def test_unknown_not_reverse(self):
        a=ProbeAudit()
        a.score('小限有太阳',self.p,None,self.p)
        t=a.summary({})['shadow_clauses']
        self.assertEqual([t['wrong_chart_pairs'],t['wrong_year_pairs']],[0,0])

    def test_binding_split(self):
        t=ProbeAudit().summary({'daxian_binding_semantic_guard_decidable':4})
        self.assertEqual(t['binding_split']['daxian']['corroborated'],0)
        self.assertIsNone(t['legacy_segments']['S_over_E'])

    def test_unchanged_positive(self):
        a,b=Audit(),ProbeAudit()
        a.c['scored_charts']=b.c['scored_charts']=2
        for i in range(3120):
            for obj in (a,b):
                obj.score(('小限有太阳','太岁有天机')[i%2],self.p,self.q,self.q)
        self.assertTrue(b.result(2)['passed'])
        self.assertEqual(a.result(2),b.result(2))

if __name__=='__main__':
    unittest.main()
