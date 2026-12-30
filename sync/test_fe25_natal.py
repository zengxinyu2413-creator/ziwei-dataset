import json
import unittest

from fe25_natal import Natal


class TestNatal(unittest.TestCase):
    def train(self, *texts):
        n = Natal()
        for row in range(3):
            for text in texts:
                n.observe('私密盘键', text, row)
        s = json.loads(json.dumps(n.freeze()))
        r = Natal()
        r.load(s)
        return s, r

    def test_structural_not_semantic(self):
        n = Natal()
        for i, v in enumerate(['甲', '乙丙', '私密姓名']):
            n.observe('私密盘键', '逢到' + v + '便折返原处。', i)
        s = n.freeze()
        r = Natal(); r.load(s)
        r.observe('私密盘键', '逢到另外一件事便折返原处。', 987654321)
        self.assertEqual(r.report()['candidate'], 1)
        hits = r.report()['frame_hits']
        self.assertTrue(hits and hits.keys() <= s['frames'].keys())
        self.assertEqual(set(hits.values()), {1})
        self.assertEqual(r.report()['semantic'], 0)
        output = json.dumps([s, r.report()], ensure_ascii=False)
        for private in ('逢到', '私密', '折返原处', '987654321'):
            self.assertNotIn(private, output)

    def test_no_holdout_promotion(self):
        snap, r = self.train('你做事谨慎。')
        for i in range(20):
            r.observe('', '未曾见过的新句。', i)
            r.observe('', '你做事不谨慎。', i)
        self.assertEqual(r.freeze(), snap)
        self.assertEqual(r.report()['new_readable'], 20)
        self.assertEqual(r.report()['frozen_hit'], 0)
        self.assertEqual(r.report()['independent_success'], 20)
        self.assertEqual(r.report()['unknown'], 20)

    def test_empty_freeze_and_local_scope(self):
        snap, r = self.train()
        r.observe('', '他说「你做事温和。（例外）」；你做事谨慎。', 1)
        self.assertEqual(r.report()['new_readable'], 1)
        self.assertEqual(r.freeze(), snap)

    def test_readable_scope(self):
        lines = ['你做事谨慎。', '你做事不谨慎。', '你做事可能不谨慎。', '除非时间紧迫，否则你做事谨慎。']
        _, r = self.train(*lines)
        for line in lines + ['你做事谨慎，但并非总是如此。']:
            r.observe('', line, 8)
        p = r.report()
        self.assertEqual(p['semantic'], 4)
        self.assertEqual(len(p['propositions']), 4)
        self.assertTrue(any('非时间紧迫' in k for k in p['propositions']))
        self.assertEqual(p['exception'], 2)

    def test_untrusted_snapshot(self):
        s, r = self.train('你做事谨慎。')
        s['propositions']['私密资料'] = 8
        with self.assertRaises(ValueError):
            r.load(s)
        self.assertNotIn('私密资料', str(r.freeze()))
