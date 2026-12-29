"""Synthetic-only tests; no corpus or network required."""
import json
import unittest
from fe23_semantics import Miner


class Mining(unittest.TestCase):
    def feed(self):
        m = Miner()
        for i in range(96):
            f = {'官禄宫:武曲'} if i % 2 else set()
            for p in (1, 2):
                m.add('discovery', i, 'liunian', 'career', p,
                      ('工作压力增加' if p == 1 else '工作压力上升') if f else '工作压力没有增加', f)
            m.add('discovery', i, 'natal', 'wealth', 0, '收入可能下降' if f else '收入没有下降', f)
        m.freeze()
        return m

    def test_discovery_and_independent_review(self):
        m = self.feed()
        before = m.report()['candidates']
        self.assertEqual({r['topic'] for r in before}, {'career', 'wealth'})
        for i in range(32):
            text = ['工作压力增加', '工作压力没有增加', '若转职，工作压力增加', '例外：工作压力增加'][i % 4]
            m.add('holdout', 100+i, 'liunian', 'career', 1, text, {'官禄宫:武曲'} if i < 16 else set())
        r = m.report(); self.assertTrue(r['complete'])
        self.assertEqual([x['claim'] for x in before], [x['claim'] for x in r['candidates']])
        c = next(x for x in r['candidates'] if x['topic']=='career')
        self.assertEqual(c['discovery']['present']['support'],48)
        self.assertEqual(len(c['discovery']['periods']),2)
        self.assertEqual(c['holdout']['present'],dict(total=16,support=4,opposed=4,mixed=0,unknown=8))
        self.assertEqual(c['holdout']['not_applicable'],16)
        self.assertNotIn('工作压力增加', json.dumps(r,ensure_ascii=False))

    def test_composed_advice_and_context(self):
        m=Miner()
        for i in range(96):
            text = ('宜控制家庭开支，收入可能上升。' if i%2 else
                    '不要将下列说法视作建议：宜控制家庭开支。')
            m.add('discovery',i,'daxian','family',2,text,{'天府'} if i%2 else set())
        m.freeze(); claims=[x['claim'] for x in m.report()['candidates']]
        self.assertIn(dict(predicate='limit',object='household.expenses',condition='none',
                           modality='advised',polarity='affirmed'),claims)
        self.assertIn('increase',[c['predicate'] for c in claims])

    def test_direction_and_period_switch_are_not_independent_conflicts(self):
        m=self.feed()
        for p,text in [(1,'工作压力上升'),(2,'工作压力下降')]:
            m.add('holdout',200,'liunian','career',p,text,{'官禄宫:武曲'})
        r=next(x['holdout'] for x in m.report()['candidates'] if x['topic']=='career')
        self.assertEqual(r['present']['mixed'],1)
        self.assertEqual(r['same_period_mixed_charts'],0)
        self.assertEqual(r['cross_period_only_mixed_charts'],1)

    def test_runner_feature_shapes(self):
        m=Miner()
        m.add('discovery',0,'liunian','career',1,'',{'限主题:同宫','年主题:三合','借星:天相',
              '官禄宫:天相+武曲','官禄宫:化忌','官禄宫:火星'})

    def test_boundaries(self):
        m=Miner(); args=('liunian','career',1,'irrelevant')
        with self.assertRaises(ValueError): m.freeze()
        with self.assertRaises(ValueError): m.add('holdout',0,*args,set())
        for feature in ('王小明','id:123','arbitrary_name','命宫:电话'):
            with self.assertRaises(ValueError): m.add('discovery',0,*args,{feature})
        m=self.feed()
        for s,i in [('discovery',0),('holdout',1)]:
            with self.assertRaises(ValueError): m.add(s,i,*args,set())

    def test_abstention(self):
        m=Miner()
        for i in range(96):
            m.add('discovery',i,'daxian','wealth',1,'若无例外，收入增加。请参考。',{'天府'} if i%2 else set())
        m.freeze(); self.assertFalse(m.report()['candidates'])

if __name__=='__main__': unittest.main()
