import json,unittest
import fe26_campaign as campaign
from test_fe23_sample import chart
from fe_4g_native import BRANCHES,PALACES

class Entrance(unittest.TestCase):
    def test_unrelated_fixture_through_scan(self):
        a=chart(0); a.update(k='01'+a['k'][2:],jz=1,mingBranch=0,engine='ouranic-v3.2')
        a['flow12']=[dict(b=(-i)%12,branch=BRANCHES[-i],palace=p,major=['天机'] if i==0 else [],sha=[],lucky=[]) for i,p in enumerate(PALACES)]
        for x in a['daxian']:
            i=x['step']; x.update(age=[10*i+1,10*i+10],**a['flow12'][i]);x['c']=dict(x['c'])
        a['natal']=dict(a['natal'],career='只有天机入命宫，事业才稳定。若天机入命宫，事业就稳定。'); a['daxian'][-1]['c']['career']='若大限天机入命宫，事业就稳定。'
        for x in a['liunian']:
            x.update(taisuiStem=4,taisuiStemName='戊',taisuiSihua=['贪狼','太阴','右弼','天机'])
        result=campaign.measure([json.dumps(a)],1,'01',set(),0); c=result['real']; self.assertTrue(result['gates']['natal_forms']);self.assertTrue(result['gates']['daxian_step']);self.assertFalse(result['passed']);self.assertEqual([c[k+'_segments'] for k in ('natal','daxian','liunian')],[13,156,1560])
