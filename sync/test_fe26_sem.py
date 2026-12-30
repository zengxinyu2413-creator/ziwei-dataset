import unittest
import fe26_sem as v


def rows(s): return list(v.parse(s, 'liunian', 'career'))


class Bindings(unittest.TestCase):
    def test_necessary(self):
        q, = rows('只有流年文昌化忌且天机入命宫，事业才稳定。')
        a = dict(type='sihua', layer='liunian', star='文昌', transform='忌')
        b = dict(type='palace_star', layer='liunian', star='天机', palace='命宫')
        self.assertEqual((q['condition_kind'],q['condition']), ('necessary',[a,b]))
        self.assertTrue(v.match_facts(q,[a,b]))
        self.assertIsNone(v.match_facts(q,[b]))
        self.assertIsNone(v.match_facts(q,[dict(a,layer='natal'),b]))
        self.assertFalse(v.match_facts(q,[dict(a,present=False),b]))
        self.assertEqual(rows('只有天机入命宫，事业稳定。'),[])

    def test_exception(self):
        text='他说「若事业稳定（“项目延期。”），则退休」。若命宫借对宫天机，项目可能延期（文昌入命宫除外）。'
        q, = rows(text); self.assertTrue(text[slice(*q['span'])].startswith('若命宫借'))
        self.assertEqual((q['condition_kind'],q['modality'],q['predicate']),('sufficient','possible','delay'))
        a,b=q['condition'][0],q['exception'][0]; self.assertEqual(a['type'],'borrowed_star')
        self.assertFalse(v.match_facts(q,[a,b])); self.assertIsNone(v.match_facts(q,[a]))
        self.assertTrue(v.match_facts(q,[a,dict(b,present=False)]))
        self.assertEqual(rows('若命宫借对宫天机，项目延期（除非「天机入命宫」）。'),[])

    def test_distinctions(self):
        q, = rows('除非命宫三方见天机，否则项目不延期。'); self.assertEqual(q['polarity'],'negative'); self.assertEqual(q['exception'][0]['type'],'trine_star')
        self.assertEqual(rows('若项目延期，建议「退休」。'),[])
        self.assertEqual(rows('项目延期。除非天机入命宫。'),[])
        self.assertEqual(rows('项目延期？'),[])
        self.assertEqual(rows('若天机入命宫，建议退休。')[0]['modality'],'advised')
