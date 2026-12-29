"""Synthetic only; run with python3 -B sync/test_fe23_sample.py."""
import json
import unittest
from collections import Counter

import fe23_sample as s
from fe23_semantics import Miner
from fe_4g_native import PALACES, BRANCHES


def chart(i):
    body = {k:'synthetic' for k in s.TOPICS}
    return dict(k=f'00-01-{i//24+1:02}-{i//2%12}-'+('female' if i%2 else 'male'), jz=0,lm=1,ld=i//24+1,h=i//2%12,g='female' if i%2 else 'male', natal=body,
                daxian=[dict(step=j,c=body) for j in reversed(range(12))],
                liunian=[dict(age=a,dxStep=(a-1)//10,c=body) for a in reversed(range(1,121))])


class Spy:
    def __init__(self): self.calls=Counter(); self.frozen=False
    def add(self,split,chart,layer,topic,period,text,features):
        assert (split=='holdout') == self.frozen and type(features) is set
        assert text == 'synthetic' and topic in s.TOPICS
        self.calls[split,chart,layer,topic,period]+=1
    def freeze(self):
        assert len(self.calls)==7488
        self.frozen=True
    def report(self): return {'candidates': [], 'complete': len(self.calls)==9984}


class Tests(unittest.TestCase):
    def test_miner_contract(self):
        rows=[dict(b=(-j)%12,palace=p,branch=BRANCHES[-j%12],major=[]) for j,p in enumerate(PALACES)]
        palace=next(p for p in rows if p['palace']=='官禄'); palace.update(major=['武曲化禄','七杀'],minor=['左辅'])
        r=dict(mingBranch=0,flow12=rows,daxian=rows)
        features,known=s.facts(r,s.native(r),'liunian','career',dict(taisuiBranch=palace['b'],taisuiPalace='官禄'),palace)
        self.assertTrue({'官禄宫:武曲','官禄宫:七杀+武曲','官禄宫:化禄','官禄宫:minor:左辅','liunian:官禄宫:同宫'}<=features)
        self.assertNotIn('sha',known)
        Miner().add('discovery',0,'liunian','career',10,'synthetic',features)

    def test_phases(self):
        plan=s.plan(); self.assertEqual(plan,s.plan()); self.assertEqual(len(plan),128)
        self.assertGreater(min(plan),480)
        miner=Spy(); order={n:i for i,n in enumerate(plan)}
        lines=(json.dumps(chart(order[n])).encode() if n in order else b'not parsed' for n in range(1,max(plan)+1))
        s.study(lines,miner,lambda *args:None)
        self.assertEqual(len(miner.calls),9984); self.assertEqual(set(miner.calls.values()),{1})

    def test_metadata(self):
        r=chart(0); _,rows=s.select(r,17); ages={p for l,t,p,*_ in rows if l=='liunian'}; steps={p for l,t,p,*_ in rows if l=='daxian'}
        self.assertEqual(len(ages),3); self.assertEqual({(a-1)//10 for a in ages},steps); self.assertEqual(len(steps),2)
        r['liunian'][0]['age']=119
        with self.assertRaises(ValueError): s.select(r,17)
        r=chart(0); r['natal']['wealth']='  '
        with self.assertRaises(ValueError): s.select(r,17)

if __name__=='__main__': unittest.main()
