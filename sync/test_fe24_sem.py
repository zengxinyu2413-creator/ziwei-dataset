"""Synthetic fixtures only. Run with python -B test_fe24_sem.py [--bench]."""
import sys
import time
import unittest

import fe23_semantics as old
from fe24_sem import extract


class Grammar(unittest.TestCase):
    def test_v23(self):
        samples = (['今年工作压力可能没有有所' + p for p in old.PRED] +
                   ['宜' + v + '家庭开支' for v in old.ACTION] +
                   ['若天府坐守命宫，则容易不' + e for e in old.EVENT] +
                   ['收入可能下降', '工作压力增加', '工作压力没有增加'])
        for s in samples:
            expected, reason = old._parse(s)
            self.assertEqual(reason, 'classified')
            self.assertEqual(list(extract(s)), [expected], s)

    def test_guarded_coordination(self):
        text = '从整体来看，若武曲坐守官禄宫时，则工作压力可能逐渐缓解，同时合作进度并未加快，且宜控制家庭开支。'
        guard = 'sits:武曲:官禄宫'
        self.assertEqual(list(extract(text)), [
            ('ease', 'work.stress', 'possible', guard, False),
            ('accelerate', 'cooperation_progress', 'asserted', guard, True),
            ('limit', 'household.expenses', 'advised', guard, False)])

    def test_exception_is_not_outcome_negation(self):
        self.assertEqual(list(extract('除非天机入命宫，否则收入不会下降。')), [
            ('decrease', 'income', 'asserted', 'not_sits:天机:命宫', True)])

    def test_independent_sentences(self):
        self.assertEqual(list(extract('这里只讨论整体环境。宜控制家庭开支，收入可能上升。合作关系逐渐疏远。')), [
            ('limit', 'household.expenses', 'advised', 'none', False),
            ('increase', 'income', 'possible', 'none', False),
            ('distance', 'cooperation_relations', 'asserted', 'none', False)])

    def test_new_senses(self):
        cases = [('项目延期', 'delay', 'project'), ('资金短缺', 'shortage', 'funds'),
                 ('人脉拓展', 'expand', 'contacts'), ('冲突激化', 'intensify', 'conflict'),
                 ('收入恢复', 'recover', 'income'), ('债务累积', 'accumulate', 'debt'),
                 ('风险出现', 'arrive', 'risk'), ('纠纷化解', 'resolve', 'disputes'),
                 ('事业停滞', 'stall', 'career'), ('退休', 'retire', 'job')]
        for s, p, o in cases:
            self.assertEqual(list(extract(s)), [(p, o, 'asserted', 'none', False)])
        self.assertFalse(list(extract('资产疏远')))

    def test_unresolved_scope_across_line(self):
        for marker in ('在此前提下', '以下仅为举例', '是否属实尚难判断'):
            self.assertFalse(list(extract(marker + '\n收入增加')))

    def test_qualified_local_claims(self):
        s = '摘录：「收入增加。事业稳定。」。**18–27 岁这十年**，合作这块没有额外的大波动，好在另有帮手。'
        self.assertEqual(list(extract(s)), [('additional_major_fluctuation', 'cooperation', 'asserted', 'none', True)])
        self.assertEqual(list(extract('若天府入命宫，你与孩子之间容易有隔阂。')), [('estrangement', 'self_child_relations', 'tendency', 'sits:天府:命宫', False)])
        self.assertEqual(list(extract('事业阻力多。收入可能上升。')), [('many_obstacles','career','asserted','none',False), ('increase','income','possible','none',False)])

    def test_reference_and_quote_boundaries(self):
        for s in ('有人说：「财运增加。收入上升。」', '「收入增加。事业稳定。',
                  '别人和孩子之间有隔阂。', '据说：\n事业阻力多。', '财运上没有额外的大波动，但有例外。',
                  '他问（财运下降。事业阻力多。）', '收入可能上升？'):
            self.assertFalse(list(extract(s)))

    def test_abstain(self):
        for s in ('如果经济条件允许，收入增加', '除非天府入命宫，收入下降', '收入并不是没有上升',
                  '收入增加，但要看实际情况', '不要将下列说法视作建议：宜控制家庭开支。',
                  '若无例外。收入增加。', '收入增加。除特殊情况外。', '有人问：“支出增加。收入下降。”',
                  '收入可能增加或下降', '收入增加，且未必如此', '收入增加吗？', 'ID123收入增加',
                  '若武曲坐守未知宫，则收入增加', '除非武曲入命宫，否则可能不是不升职'):
            self.assertEqual(list(extract(s)), [], s)


def bench():
    filler = '本段仅从整体格局谈起，须结合其他方面综合考量。' * 32
    pos = '从整体来看，若武曲坐守官禄宫时，则工作压力可能逐渐缓解，同时合作进度并未加快，且宜控制家庭开支。'
    for label, corpus in [('miss', [filler]), ('mixed', [filler, filler + pos]), ('dense', [pos * 12])]:
        start = time.perf_counter()
        n = 10000
        atoms = sum(sum(1 for _ in extract(corpus[i % len(corpus)])) for i in range(n))
        elapsed = time.perf_counter() - start
        print(f'{label}: segments={n} atoms={atoms} seconds={elapsed:.3f} segments/s={n/elapsed:.0f}')


if __name__ == '__main__':
    bench() if sys.argv[1:] == ['--bench'] else unittest.main()
