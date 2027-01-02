"""Synthetic grammar and logic controls. None of these are interpretation rules."""
import unittest
from collections import Counter
from fe261_binding import inspect
from fe26_sem import parse


def counts(text, layer='natal'):
    c = Counter()
    by = {0: dict(name='命宫', majorStars=['天机', '太阴'])}
    limit = dict(b=0, palace='命宫') if layer=='daxian' else None
    inspect(text,layer,'career',{},by,limit,c)
    return Counter({key.removeprefix(layer+'_binding_'):v for key,v in c.items()})


class Binding(unittest.TestCase):
    def test_object_word_order(self):
        for layer in ('natal', 'daxian'):
            for s,kind in (('只有天机入命宫，事业才稳定。','necessary'),
                           ('若天机入命宫，事业就稳定。','sufficient')):
                q,=parse(s,layer,'career')
                self.assertEqual(q['condition_kind'],kind)
                c=counts(s,layer)
                self.assertEqual(c['complete_'+kind],1)
                self.assertEqual(c['semantic_guard_met_'+kind],1)
                self.assertEqual(c['corroborated'],0)
    def test_no_link_inversion(self):
        for s in ('若天机入命宫，事业才稳定。','只有天机入命宫，事业就稳定。'):
            self.assertEqual(counts(s)['semantic_consequent'],0)
    def test_seated(self):
        c=counts('若天机入命宫，则命宫实坐太阴。')
        self.assertEqual(c['corroborated'],1)
        self.assertEqual(counts('若天机实坐命宫，则太阳入命宫。')['conflict'],1)
        self.assertEqual(counts('若天机入命宫，则命宫借入太阴。')['corroborated'],0)
    def test_tautology(self):
        for s in ('若天机入命宫，则命宫坐天机。','只有命宫实坐天机，才天机入命宫。'):
            c=counts(s)
            self.assertEqual(c['restatement'],1)
            self.assertEqual(c['corroborated'],0)
    def test_negation_and_exception(self):
        self.assertEqual(counts('若天机入命宫，则并非命宫坐天机。')['conflict'],1)
        c=counts('若天机入命宫，则太阳入命宫，但太阴入命宫除外。')
        self.assertEqual((c['conflict'],c['exception_block']),(0,1))


if __name__=='__main__':
    unittest.main()
