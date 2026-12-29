import unittest
import json
import fe25_run as v
from collections import Counter
from test_fe23_sample import chart
import fe24_run as r

class Sampling(unittest.TestCase):
    def test_joint_scoring_and_output(self):
        rec=chart(0); model=v.Natal(); snapshot=None
        for shard in ('01','59'):
            rec.update(k=shard+rec['k'][2:],jz=int(shard))
            if snapshot is not None:
                model=v.Natal(); model.load(json.loads(json.dumps(snapshot)))
            line=json.dumps(rec); out=v.study([line],shard,model,1)
            self.assertEqual(out['natal']['segments'],13)
            self.assertEqual(out['semantic']['charts'],1)
            self.assertEqual(out['paired']['career/taisui/annual_hua/unknown/unparsed'],108)
            self.assertNotIn('synthetic',json.dumps(out))
            if snapshot is not None: self.assertEqual(snapshot,model.freeze())
            snapshot=model.freeze()
            with self.assertRaises(ValueError): v.study([line,line],shard,v.Natal(),2)

    def test_identical_rank_and_bound_shard(self):
        rec=chart(0); expected=r.old.select(rec,17)[1]
        for shard in ('01','59'):
            rec.update(k=shard+rec['k'][2:],jz=int(shard))
            self.assertEqual(r.old.select(rec,17,shard)[1],expected)
            c=Counter(); calls=[]
            r.analyze(rec,17,True,r.semantic,c,r.cards(),shard=shard,observe=lambda *a:calls.append(a))
            r.qualify(c); self.assertEqual(len(calls),13); self.assertEqual(c['segments'],1729)
            with self.assertRaises(ValueError): r.old.select(rec,17,'00')

if __name__=='__main__': unittest.main()
