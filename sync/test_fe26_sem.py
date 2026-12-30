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

    def test_clause_roles_and_typed_qualifiers(self):
        a,b = rows('项目逐渐延期，建议不退休。')
        self.assertEqual((a['subject'],a['qualifiers']),('project',[{'type':'aspect','value':'gradual'}]))
        self.assertEqual((b['predicate'],b['modality'],b['polarity']),('retire','advised','negative'))
        self.assertEqual(rows('项目延期，并不建议退休。'),[])
        self.assertEqual(rows('只有天机入命宫，事业才稳定，建议退休。'),[])
        self.assertEqual(rows('只要天机入命宫，事业稳定（例外）。'),[])
        self.assertEqual(rows('“转述（项目延期。）”'),[])

    def test_behavior_not_chart_fact(self):
        q, = rows('只要把脾气稳住，精力就能守住。')
        a={'type':'behavior','layer':'liunian','object':'temper','action':'control'}
        self.assertEqual(q['condition'],[a]); self.assertIsNone(v.match_facts(q,[]))
        self.assertIsNone(v.match_facts(q,[a,dict(a,present=False)]))
        self.assertEqual(rows('只要把脾气放慢，精力就能守住。'),[])

    def test_pair_same_palace(self):
        q, = rows('只有本命武曲与天府同宫在财帛宫，项目才延期。')
        facts = [dict(type='palace_star',layer='natal',star=s,palace='财帛宫') for s in ('武曲','天府')]
        self.assertEqual((q['condition_kind'],q['condition']),('necessary',facts))
        self.assertIs(v.match_facts(q,facts),True)
        for other in ([],[facts[0]],[facts[0],dict(facts[1],layer='liunian')]):
            self.assertIsNone(v.match_facts(q,other))

    def test_opposite_not_trine_or_borrow(self):
        q, = rows('若命宫的对宫坐守天梁，项目延期。')
        a=dict(type='opposite_star',layer='liunian',palace='命宫',star='天梁')
        self.assertEqual((q['condition_kind'],q['condition']),('sufficient',[a]))
        for typ in ('trine_star','palace_star','borrowed_star','sanfang_sizheng_star'):
            self.assertIsNone(v.match_facts(q,[dict(a,type=typ)]))

    def test_transformation_with_landing(self):
        q, = rows('当小限财帛宫武曲化科坐守时，项目延期。')
        a=dict(type='sihua',layer='xiaoxian',palace='财帛宫',star='武曲',transform='科')
        self.assertEqual(q['condition'],[a]); self.assertIs(v.match_facts(q,[a]),True)
        for f in (dict(a,layer='taisui'),dict(a,palace='命宫'),dict(a,transform='权')):
            self.assertIsNone(v.match_facts(q,[f]))

    def test_runner_relation_contract(self):
        from collections import Counter
        import fe26_run as runner
        by={0:{'name':'命宫','majorStars':['天府','武曲']}}
        c=Counter()
        for text in ('只有武曲与天府同宫在命宫，事业才稳定。',
                     '如果命宫三方见武曲，事业稳定。','如果命宫的对宫坐守武曲，事业稳定。',
                     '如果命宫武曲化科坐守，事业稳定。'):
            self.assertEqual(len(runner.evaluate({},by,'natal','career',text,None,None,c)),1)
        self.assertEqual((c['natal_claims'],c['natal_bound'],c['necessary_deletion'],c['observed_reverse']),(4,1,1,0))
        self.assertFalse(runner.gate(c))

    def test_scope_and_unknown(self):
        for s in ('武曲与天府同宫在财帛宫。','若武曲与天府同宫，项目延期。',
                  '若命宫的对宫坐守天梁或其他星，项目延期。','若服务器化科，项目延期。',
                  '若命宫的对宫坐守天梁，项目延期。（但其他情形除外。）',
                  '引述：「若命宫的对宫坐守天梁，项目延期。」'):
            with self.subTest(s=s): self.assertEqual(rows(s),[])

    def test_distinctions(self):
        q, = rows('除非命宫三方见天机，否则项目不延期。'); self.assertEqual(q['polarity'],'negative'); self.assertEqual(q['exception'][0]['type'],'trine_star')
        self.assertEqual(rows('若项目延期，建议「退休」。'),[])
        self.assertEqual(rows('项目延期。除非天机入命宫。'),[])
        self.assertEqual(rows('项目延期。（天机入命宫除外。）'),[])
        self.assertEqual(rows('项目延期。仅在独处时才如此。'),[])
        self.assertEqual(rows('项目延期？'),[])
        self.assertEqual(rows('若天机入命宫，建议退休。')[0]['modality'],'advised')
