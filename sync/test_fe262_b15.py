import os, unittest
from unittest.mock import patch
import fe262_b15 as b
import test_fe262_probe as fixture
import fe261_campaign
from fe262_diag import Diagnostic

class Entry(unittest.TestCase):
 def test_non01(self):
  with patch.dict(os.environ,SHARD='12'),self.assertRaisesRegex(SystemExit,'B15_ONLY_01'): b.main()
 def test_entry(self):
  f=fixture.ProbeTests();f.setUp();texts=['例如小限有太阳','小限有太阳。但有例外。','说明文字。太岁有天机。','太岁有太阳化忌','小限有太阳','太岁有天机']
  def scan():
   x=fe261_campaign.Experiment();y=Diagnostic()
   for i in range(1560):
    for z in (x,y):z.score(texts[i%6],f.p,f.q,f.q)
   v=x.result(1);d=v.pop('b15_diagnostic_only');self.assertEqual(v,y.result(1));self.assertEqual(sum(d['scope_bins_all_unresolved'].values()),x.c['first_scope_unresolved']);return 17
  with patch.dict(os.environ,SHARD='01'),patch.object(fe261_campaign,'Experiment'),patch('fe26_run.run',scan):self.assertEqual(b.main(),17)
