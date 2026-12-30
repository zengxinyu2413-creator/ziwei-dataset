import unittest
from collections import Counter
import fe26_run as v

class Runner(unittest.TestCase):
    def test_actual_step_and_boundary(self):
        meta={'step':7,'age':[21,30]}; dx={7:({},meta)}
        self.assertIs(v.period(dx,{'age':30,'dxStep':7}),meta)
        self.assertIsNone(v.period(dx,{'age':31,'dxStep':7}))
        self.assertIsNone(v.period(dx,{'age':1,'dxStep':-1}))
    def test_pair(self):
        h={}; c=Counter(); f=lambda m,t,a: v.variables(m,t,a,(2,'career'),frozenset({'x'}),h,c)
        f(1,2,'a'); f(3,2,'a'); f(1,4,'a'); f(1,5,'b'); f(1,1,'a')
        self.assertEqual(c,{'minor_only_same':1,'taisui_only_same':1})
    def test_native_guard(self):
        by={0:{'name':'命宫','majorStars':['天机']},1:{'name':'兄弟','majorStars':[]}}
        q='只有天机入命宫，事业才稳定。'; c=Counter();v.evaluate({},by,'natal','career',q,None,None,c)
        self.assertEqual(c['necessary_deletion'],1);self.assertEqual(c['wrong_layer_withdrawal'],1);self.assertFalse(v.gate(c))
        by[0]['majorStars']=[];v.evaluate({},by,'natal','career',q,None,None,c);self.assertEqual(c['observed_reverse'],1)
        by[0]['majorStars']=None;v.evaluate({},by,'natal','career',q,None,None,c);self.assertEqual(c['observed_reverse'],1)
