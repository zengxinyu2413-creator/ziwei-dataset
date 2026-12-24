"""Offline regression suite: all records generated in memory, no corpus or network."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import fe_4g_audit as a
import fe_4g_fetch as f
from test_restore_verify import synth_chart, TOPICS


class Audit(unittest.TestCase):
    def setUp(self):
        self.rec = synth_chart(0)
        self.rec.update(k='-'.join(['00','01','01','0','male']),jz=0,lm=1,ld=1,h=0,g='male')
        self.probe = a.rv.detect_schema(self.rec)

    def inspect(self):
        return a.inspect_record(self.rec,self.probe,set(TOPICS),'00')

    def test_order(self):
        self.rec['liunian'].reverse()
        self.rec['daxian'].reverse()
        self.assertEqual(self.inspect(),(0,{'natal':13,'liunian':1560,'daxian':156},'unknown'))

    def test_duplicate_age(self):
        self.rec['liunian'][10]['age']=3
        with self.assertRaises(ValueError): self.inspect()

    def test_identity(self):
        self.rec['ld']=2
        with self.assertRaises(ValueError): self.inspect()

    def test_wrong_theme_same_count(self):
        c=self.rec['liunian'][2]['c']; c['wrong']=c.pop('love')
        with self.assertRaises(ValueError): self.inspect()

    def test_b2(self):
        w={'branch':8,'name':'夫妻','majorStars':[],'borrowedMajorStars':['A','B']}
        p={'branch':2,'name':'官禄','majorStars':['B','A']}
        self.assertEqual(a.b2({'palaces':[p,w]}),'unknown')
        w['borrowedFromBranch']=2
        r={'palaces':[p,w]}
        for borrowed, want in [(['B','A'],'support'),(['B'],'conflict'),([],'conflict')]:
            w['borrowedMajorStars']=borrowed
            self.assertEqual(a.b2(r),want)
        w['majorStars']=['C']; self.assertEqual(a.b2(r),'excluded')
        p['branch']=3; self.assertEqual(a.b2(r),'unknown')
        self.assertEqual(a.b2({'natal':{'love':'夫妻空宫借对宫'}}),'unknown')

    def test_native_counterexamples(self):
        from fe_4g_native import native, career, BRANCHES, PALACES
        rows=[dict(palace=name,b=(-i)%12,branch=BRANCHES[-i],major=[]) for i,name in enumerate(PALACES)]
        r=dict(mingBranch=0,flow12=rows,daxian=[dict(p) for p in rows])
        check=lambda:career(native(r))
        rows[8]['major']=['贪狼(旺)化忌','廉贞(利)化禄']; self.assertEqual(check(),'support')
        rows[2]['major']=rows[8]['major']; self.assertEqual(check(),'unknown')
        rows[8]['major']=[]; rows[8]['borrowedMajorStars']=rows[2]['major']; self.assertEqual(check(),'absent')
        rows[8]['major']=['廉贞?']; self.assertEqual(check(),'unknown')
        rows[8]['major']=[]; rows[8]['palace'],rows[2]['palace']=rows[2]['palace'],rows[8]['palace']; self.assertEqual(check(),'unknown')
        r.pop('mingBranch'); self.assertEqual(check(),'unknown')

    def test_compressed_scan_and_duplicate(self):
        import argparse
        import zstandard as zstd
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'synthetic.zst'
            args=argparse.Namespace(source=path,state=a.HERE/'state/final-edition.json',dims=a.DIMS,shard='00')
            for slots, valid in [([7032,2713],True),([2713,2713],False)]:
                rows=[]
                for i in slots:
                    month, rem=divmod(i,720); day,rem=divmod(rem,24); hour,gender=divmod(rem,2)
                    sex=('male','female')[gender]
                    self.rec.update(k=f'00-{month+1:02d}-{day+1:02d}-{hour}-{sex}',lm=month+1,ld=day+1,h=hour,g=sex)
                    rows.append(json.dumps(self.rec).encode())
                path.write_bytes(zstd.ZstdCompressor().compress(b'\n'.join(rows)))
                row={'target_size':path.stat().st_size,'target_sha256':a.digest(path)}
                with patch.object(a,'manifest',return_value=('repo',row,{})), patch.object(a.rv,'EXPECT_CHARTS',2), patch.object(a.rv,'EXPECT_SEGMENTS',3458):
                    if valid:
                        report=a.audit(args)
                        self.assertEqual(report['fixed'],{'F1':'unknown','F2':'unknown'})
                        self.assertEqual(report['b2']['eligible'],report['b2']['unknown'])
                        for r in rows:
                            self.assertNotIn(json.loads(r)['k'],json.dumps(report))
                    else:
                        with self.assertRaises(ValueError): a.audit(args)

    def test_frozen(self):
        _,r,g=a.manifest(a.HERE/'state/final-edition.json','00')
        self.assertEqual(r['target_asset_id'],904540781)
        self.assertEqual(set(g.values()),{f'{n:02d}' for n in range(2,12)})
        self.assertEqual(json.loads(a.DIMS.read_bytes()), TOPICS)

    def test_cdn(self):
        class Response(io.BytesIO):
            def __init__(self, status, data=b''):
                super().__init__(data); self.status=status
            def getheader(self,k): return location if k=='Location' else None
        for host,success in [('release-assets.githubusercontent.com',True),('example.com',False)]:
            location='https://'+host+'/signed'; calls=[]
            @contextmanager
            def get(h,t,headers):
                calls.append((h,headers))
                yield [Response(200,b'[{"id":1,"name":"test","size":3,"state":"uploaded"}]'),Response(302),Response(200,b'abc')][len(calls)-1]
            with tempfile.TemporaryDirectory() as d, patch.object(f,'get',get), patch.object(f,'manifest',return_value=('test/repo',{'target_asset_id':1,'filename':'test','target_size':3},{})), patch.object(f.sys,'platform','linux'),patch.dict(os.environ,SHARD='00',GITHUB_ACTIONS='true',RUNNER_TEMP=d,GITHUB_REPOSITORY='test/repo',GH_TOKEN='synthetic'):
                dest=Path(d)/'input'
                if success:
                    f.fetch(dest); self.assertEqual(calls[-1],(host,{})); self.assertEqual(dest.read_bytes(),b'abc')
                else:
                    with self.assertRaises(ValueError): f.fetch(dest)
                    self.assertEqual(len(calls),2)
