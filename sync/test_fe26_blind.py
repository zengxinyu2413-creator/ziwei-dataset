import json
import unittest
from fe26_blind import BlindAudit, extract, compare, structure


def fixture():
    by={i:dict(name=n,majorStars=[],sha=[],lucky=[]) for i,n in enumerate('命宫 父母 福德 田宅 官禄 仆役 迁移 疾厄 财帛 子女 夫妻 兄弟'.split())}
    by[6]['majorStars']=['太阴']; by[7]['majorStars']=['武曲']
    model=dict(jz=1,engine='ouranic-v3.2',verified_stems={1})
    dx={7:({},dict(step=7,age=[2,11],b=0,palace='命宫'))}
    yr=dict(age=3,dxStep=7,b=0,palace='命宫',taisuiBranch=1,taisuiPalace='父母',taisuiSihua=['太阳','武曲','天同','文曲'])
    return model,by,dx,yr


class Blind(unittest.TestCase):
    def test_layer_and_mask(self):
        m,b,d,y=fixture(); p=structure(m,b,d,3,y)
        for text,expected in [('太岁对宫见太阴生年化忌','minor_only'),('小限对宫有武曲年权','taisui_only'),('对宫有太阴年忌','neither'),('对宫有太阴化忌','layer_unknown'),('若对宫有太阴','scope_unknown'),('对宫有太阴。对宫有武曲','mixed')]:
            with self.subTest(text=text): self.assertEqual(compare(p,extract(text))[0],expected)
        self.assertEqual(compare(p,extract('太岁对宫见太阴生年化忌',masked=False))[0],'neither')

    def test_landing_and_scope(self):
        m,b,d,y=fixture(); p=structure(m,b,d,3,y)
        for text,out in [('小限命宫的对宫（迁移宫）见太阴','minor_only'),('对宫（未宫）见太阴','neither'),('对宫（迁移宫）见武曲','neither'),('假设如下。对宫见太阴。','scope_unknown')]:
            self.assertEqual(compare(p,extract(text))[0],out)

    def test_checkpoints_and_borrowed(self):
        m,b,d,y=fixture(); b[7]['borrowedMajorStars']=['太阴']
        y['taisuiSihua']=None
        logs=[]; a=BlindAudit(every=2,on_progress=logs.append)
        for i in range(3): a.add_chart(m,b,d,{3:({'wealth':'对宫有太阴','career':'对宫有武曲年忌'},y)},i)
        self.assertEqual([r['charts'] for r in logs],[2]); self.assertEqual(logs[0]['counts']['blind/wealth/star/minor_only'],2)
        self.assertEqual(a.report()['counts']['blind/career/annual/structure_unknown'],3)

    def test_equivalence_and_missing(self):
        m,b,d,y=fixture(); b[7]['majorStars']=['太阴']; b[7]['lucky']=['文昌']
        self.assertEqual(compare(structure(m,b,d,3,y),extract('对宫有太阴'))[0],'both')
        b[7]['lucky']=[]
        self.assertEqual(compare(structure(m,b,d,3,y),extract('对宫有太阴'))[0],'equivalent')
        b[7]['lucky']=None
        self.assertEqual(compare(structure(m,b,d,3,y),extract('对宫有文昌'))[0],'structure_unknown')

    def test_entry(self):
        a=BlindAudit(); m,b,d,y=fixture(); body={'career':'太岁对宫有太阴。','private_topic':'正文哨兵'}
        years={4:(body,dict(y,age=4,b=1,palace='父母',taisuiBranch=0,taisuiPalace='命宫')),3:(body,y),5:(body,dict(y,age=5,dxStep=8))}
        a.add_chart(m,b,d,years,'盘键哨兵'); b[6]['majorStars']=['太阳']; a.add_chart(m,b,d,dict(reversed(list(years.items()))),'another')
        report=a.report(); rendered=json.dumps(report,ensure_ascii=False)
        for secret in ['盘键哨兵','正文哨兵','太阴','private_topic']: self.assertNotIn(secret,rendered)
        counts=report['counts']; self.assertEqual(counts['blind/career/star/period_unknown'],2)
        self.assertEqual(counts['wrong_year/career/star/taisui_only'],1)
        self.assertEqual(counts['wrong_chart/career/star/minor_only'],1)
        self.assertEqual(counts['blind/career/star/minor_only'],1)
