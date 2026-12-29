import unittest
from collections import Counter

import fe24_run as run
from test_fe23_sample import chart


class Runner(unittest.TestCase):
    def test_freeze_and_exclusion(self):
        self.assertEqual(len(run.cards()), 22)
        self.assertEqual(len(run.untouched()), 8032)
        self.assertFalse(run.untouched() & set(run.old.plan()))

    def test_specific_binding(self):
        self.assertEqual(run.transforms(['武曲(庙)化忌','七杀化权']), {('武曲','化忌'),('七杀','化权')})
        self.assertIsNone(run.transforms(['七杀','garbage']))
        m=dict(taisuiSihua=['天同','天机','文昌','廉贞'])
        self.assertEqual(run.annual(m,['天机','廉贞']),{('天机','化权'),('廉贞','化忌')})
        self.assertIsNone(run.annual(m,None))

    def test_feature_specific_missingness_and_qualifier(self):
        f='liunian:major:夫妻宫:紫微'
        self.assertEqual(run.feature_arm(f,{'liunian:palace:子女宫'},{'liunian'}),'control')
        self.assertEqual(run.feature_arm(f,{'liunian:palace:夫妻宫'},{'liunian'}),'unknown_structure')
        self.assertEqual(run.feature_arm(f,{f},{'liunian_major'}),'present')
        c=Counter(rechecked=4)
        for i in range(22): c['membership',i,'present']=4
        c['card',0,'present','support']=2; c['card',0,'control','unknown']=2
        run.qualify(c); self.assertEqual(c['qualified'],1)
        c['card',0,'present','mixed']=2; run.qualify(c); self.assertEqual(c['qualifies',0],0)

    def test_pair_denominator_by_actual_step(self):
        r=chart(0); counts=Counter()
        for y in r['liunian']: y['dxStep']=-1 if y['age']==1 else y['age']%3
        run.analyze(r,10,False,run.semantic,counts,run.cards())
        self.assertEqual(counts['pair','wealth','unbound','unparsed'],116)

    def test_chart_unknown_and_complete(self):
        r=chart(0); counts=Counter(); q=('stable','career','asserted','none',False)
        for y in r['liunian']: y['c']['career']='事业稳定。'
        run.analyze(r,600,True,lambda t:{q},counts,run.cards())
        self.assertEqual(counts['segments'],1729)
        self.assertEqual(counts['rechecked'],1)
        for i in range(22): self.assertEqual(counts['card',i,'unknown_structure','support' if i in (5,12,16) else 'unknown'],1)
        with self.assertRaises(ValueError):
            r['liunian'][0]['age']=119; run.analyze(r,600,True,lambda t:{q},Counter(),run.cards())

    def test_private_values_rejected(self):
        with self.assertRaises(ValueError): run.public(Counter({'private sentinel':1}))
        with self.assertRaises(ValueError): run.public(Counter(segments='private sentinel'))

if __name__=='__main__': unittest.main()
