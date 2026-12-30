import unittest
from collections import Counter
import fe26_run as v

class Runner(unittest.TestCase):
    def test_actual_step_and_boundary(self):
        meta={'step':7,'age':[21,30]}; dx={7:({},meta)}
        self.assertIs(v.period(dx,{'age':30,'dxStep':7}),meta)
        self.assertIsNone(v.period(dx,{'age':31,'dxStep':7}))
        self.assertIsNone(v.period(dx,{'age':1,'dxStep':-1}))
    def test_version_binding(self):
        annual={'taisuiStem':4,'taisuiStemName':'戊','taisuiSihua':['贪狼','太阴','右弼','天机']}
        rec={'jz':1,'engine':'ouranic-v3.2','verified_stems':v.verified_stems([annual])}; meta={'step':7,'age':[31,40],'b':0,'palace':'兄弟'}
        by={0:{'name':'兄弟'}}
        stem,row,source=v.limit_profile(rec,meta,by)
        self.assertEqual((stem,source),('戊','version_derived'))  # 乙年子宫，非按 step 取干
        self.assertIn(('右弼','化科'),row)
        self.assertEqual(v.limit_profile(rec,dict(meta,stemName='己'),by)[2],'unknown')
        self.assertEqual(v.TOPIC_PALACE['family'],'兄弟')
        self.assertEqual(set(v.TOPIC_PALACE),v.r.TOPICS)
        self.assertEqual(v.limit_profile(rec,dict(meta,stemName='戊',siHua=annual['taisuiSihua']),by)[2],'observed')
        for rows in ([],[annual,dict(annual,taisuiSihua=['贪狼','太阴','太阳','天机']),annual]):
            self.assertEqual(v.limit_profile(dict(rec,verified_stems=v.verified_stems(rows)),meta,by),v.UNKNOWN)
    def test_relations_use_actual_stars(self):
        by={b:dict(name=str(b),majorStars=[],sha=[]) for b in range(12)}
        by[0]['name']='命宫'; by[4]['sha']=v.star_group(['火星(利)']); by[6]['majorStars']=['武曲']
        def check(t,star,**kw):
            return v.atom_value(dict(type=t,star=star,layer='natal',palace='命宫',**kw),by,'natal','family',None,None,{'engine':'ouranic-v3.2'})
        self.assertTrue(check('trine_star','火星'));self.assertFalse(check('palace_star','火星'))
        self.assertTrue(check('sanfang_sizheng_star','武曲')); self.assertFalse(check('trine_star','武曲'))
        self.assertTrue(check('borrowed_star','武曲',source='opposite')); self.assertFalse(check('palace_star','武曲'))
        by[0]['borrowedFromBranch']=5
        self.assertIsNone(check('borrowed_star','武曲',source='opposite'))
        by[4]['sha']=v.star_group(['火星(不明)']);self.assertIsNone(check('trine_star','火星'))
    def test_ordinal_and_behavior(self):
        rec={'jz':0,'refSolar':'1984-08-01'}; year={'age':2}
        for title,ok in [('第一年（1985年）',True),('第二年（1986年）',False),('第一年（1986年）',False)]:
            c=Counter(); t=title+'整体偏向「稳」，若把节奏放慢，精力就能守住。'
            self.assertEqual(bool(v.evaluate(rec,{},'liunian','family',t,None,year,c)),ok)
            self.assertEqual(c['liunian_behavior_premise_claims'],1)
            self.assertEqual(c['liunian_chart_comparable_claims'],0)
    def test_latest_counter_partition(self):
        f={('natal','career',('stable','career','asserted','none',False))}; c=Counter()
        for s in ['事业稳定。','只有天机入命宫，事业才稳定。','未解析。']:
            v.evaluate({}, {}, 'natal','career',s,None,None,c,f)
        self.assertEqual(tuple(c['natal_'+k] for k in ('independent_success','frozen_hit','new_readable','unknown_segments')),(2,1,1,1))
    def test_pair(self):
        h={}; c=Counter(); f=lambda m,t,a: v.variables(m,t,a,(2,'career'),frozenset({'x'}),h,c)
        f(1,2,'a'); f(3,2,'a'); f(1,4,'a'); f(1,5,'b'); f(1,1,'a')
        self.assertEqual(c,{'minor_only_same':1,'taisui_only_same':1})
    def test_native_guard(self):
        by={0:{'name':'命宫','majorStars':['天机']},1:{'name':'兄弟','majorStars':[]}}
        q='只有天机入命宫，事业才稳定。'; c=Counter();v.evaluate({},by,'natal','career',q,None,None,c)
        self.assertEqual(c['necessary_deletion'],1);self.assertEqual(c['wrong_layer_withdrawal'],1);self.assertFalse(v.gate(c))
        self.assertEqual(c['scope_removal_withdrawal'],1)
        by[0]['majorStars']=[];v.evaluate({},by,'natal','career',q,None,None,c);self.assertEqual(c['observed_reverse'],1)
        by[0]['majorStars']=None;v.evaluate({},by,'natal','career',q,None,None,c);self.assertEqual(c['observed_reverse'],1)
