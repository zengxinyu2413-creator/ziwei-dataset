"""Optional read-only diagnostics on the frozen 01 sample. Never grants PASS.

Use as the base for Experiment instead of Audit and call experiment.summary(c)
after experiment.result(n). The inherited result() and all counters used by
the existing gate are untouched. No material from records is emitted.
"""
import re
from collections import Counter

from fe261_trial import Audit, CONFIG, differs, observations
from fe261_routes import classify
from fe26_scope import scoped_units

# Testing only direct statements about a route. Prefixes in quotations, examples,
# other years and conditions are lexical hits only. Never propagate to a neighbor.
_TAG = re.compile(r'小限|太岁')
_PREFIX = re.compile(r'^(小限|太岁)')
_SCOPE = re.compile(r'[?？「」『』“”‘’"\x27【】《》]|例如|举例|假设|比如|譬如|比方|若|倘|如果|只有|只要|除非|但|否则|除外|可能|例外|明年|去年|上年|次年|前年|第.{1,5}年|[0-9０-９]+\s*[年岁]|并非如此|更正|不一定')
_CONT = re.compile(r'^(?:仅在|不过|然而|并非|除非|不一定|另年|上文|前述|也许|仅指|[（(])')


def ratio(x, y):
    return x / y if y else None


class ProbeAudit(Audit):
    def __init__(self):
        super().__init__()
        self.diag = Counter()

    def score(self, text, p, year, chart):
        # The gate uses exactly the original implementation.
        scored = super().score(text, p, year, chart)
        if not any(differs(p, i) for i in (0, 1)):
            return scored
        d = self.diag
        d['E'] += 1
        if not isinstance(text, str) or not _TAG.search(text):
            d['no_marker'] += 1
            return scored
        d['marker_anywhere'] += 1
        if len(text) > 32768:
            d['too_long'] += 1
            return scored
        units = list(scoped_units(text))
        tagged = [j for j, (_, unit, _) in enumerate(units) if _PREFIX.match(unit)]
        if not tagged:
            d['no_clause_prefix'] += 1
            return scored
        d['segments_with_prefix'] += 1
        if _SCOPE.search(text):
            d['scope_abstain'] += 1
            return scored
        hits = set()
        for j in tagged:
            _, unit, blocked = units[j]
            d['L'] += 1
            if blocked or (j + 1 < len(units) and _CONT.search(units[j+1][1])):
                d['adjacent_blocked'] += 1
                continue
            reading, _, ref = observations(unit)
            if ref not in ('minor_only', 'taisui_only') or len(reading) != 1:
                d['grammar_rejected'] += 1
                continue
            hits.add('R')
            d['R'] += 1
            anchor = reading[0][0]
            if not differs(p, anchor):
                d['anchor_not_distinct'] += 1
                continue
            result = classify(p, reading)
            if result == 'unknown':
                d['unclassifiable'] += 1
                continue
            d['S'] += 1
            hits.add('S')
            d['C'] += int(result == ref)
            # Donors must change the actual anchor. Unknown is not a true negative.
            for arm, donor in (('wrong_year', year), ('wrong_chart', chart)):
                if differs(donor, anchor) and p[anchor] != donor[anchor]:
                    other = classify(donor, reading)
                    if other != 'unknown':
                        d[arm + '_pairs'] += 1
                        d[arm + '_gain'] += int(result == ref) - int(other == ref)
            swapped = classify(p, reading, True)
            expected = {'minor_only':'taisui_only', 'taisui_only':'minor_only'}.get(result, result)
            d['swap_mismatch'] += int(swapped != expected)
        for k in hits:
            d['segments_' + k] += 1
        return scored

    def summary(self, counts):
        d, c = self.diag, self.c
        e = c['eligible_segments']
        r, s, correct = (c[k] for k in ('reference', 'scored', 'correct'))
        if not (e == d['E'] and 0 <= correct <= s <= r <= d['marker_anywhere'] <= e
                and 0 <= d['C'] <= d['S'] <= d['R'] <= d['L']
                and d['segments_S'] <= d['segments_R'] <= d['segments_with_prefix'] <= e
                and d['L'] == d['adjacent_blocked']+d['grammar_rejected']+d['R']
                and d['R'] == d['anchor_not_distinct']+d['unclassifiable']+d['S']):
            raise ValueError('diagnostic count mismatch')
        need = max(CONFIG['min_scored'], (e * (100 - CONFIG['max_abstention_pct']) + 99) // 100)
        # The upper bound applies only to the frozen explicit-label experiment.
        old = dict(E=e, R=r, S=s, C=correct, min_S=need,
                   marker_anywhere=d['marker_anywhere'], markers_insufficient=d['marker_anywhere'] < need,
                   frozen_references_insufficient=r < need, R_over_E=ratio(r,e),
                   S_over_R=ratio(s,r), C_over_S=ratio(correct,s), S_over_E=ratio(s,e))
        shadow = {k:d[k] for k in ('L','R','S','C','grammar_rejected','adjacent_blocked',
                  'anchor_not_distinct','unclassifiable','wrong_year_pairs','wrong_year_gain',
                  'wrong_chart_pairs','wrong_chart_gain','swap_mismatch')}
        shadow.update(R_over_L=ratio(d['R'],d['L']), S_over_R=ratio(d['S'],d['R']),
                      C_over_S=ratio(d['C'],d['S']))
        seg = {k:d[k] for k in ('no_marker','too_long','no_clause_prefix','segments_with_prefix',
                                'scope_abstain','segments_R','segments_S')}
        seg['shadow_S_over_E'] = ratio(d['segments_S'],e)
        fields = ('condition_word','blocked','condition','conclusion','semantic_consequent',
                  'semantic_guard_decidable','semantic_guard_met_sufficient','semantic_guard_met_necessary',
                  'decidable','corroborated','conflict','exception_block')
        split = {l:{k:counts.get(l+'_binding_'+k,0) for k in fields} for l in ('natal','daxian')}
        return dict(mode='DIAGNOSTIC_ONLY', legacy_segments=old, shadow_segments=seg,
                    shadow_clauses=shadow, binding_split=split)
