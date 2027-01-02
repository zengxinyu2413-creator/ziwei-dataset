"""Synthetic integration. Retain the real score, scan, four gates and CLI selection.
No network, production records, or claims about FE accuracy.
"""
import json
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch

import fe261_campaign as campaign
import fe26_run
from fe262_diag import Diagnostic, B19Diagnostic
from fe_4g_native import BRANCHES, PALACES
from test_fe23_sample import chart


def serialized_chart():
    row = chart(0)
    row.update(k='01' + row['k'][2:], jz=1, mingBranch=0, engine='ouranic-v3.2')
    row['flow12'] = [
        dict(b=(-i) % 12, branch=BRANCHES[-i], palace=palace, sha=[], lucky=[],
             major=['太阳'] if i == 0 else ['天机'] if i == 1 else [])
        for i, palace in enumerate(PALACES)]
    for dx in row['daxian']:
        i = dx['step']
        dx.update(age=[10*i+1, 10*i+10], **row['flow12'][i])
        dx['c'] = dict(dx['c'])
    for year in row['liunian']:
        year.update(b=0, palace=PALACES[0], taisuiBranch=11, taisuiPalace=PALACES[1],
                    taisuiStem=4, taisuiStemName='戊', taisuiSihua=['贪狼','太阴','右弼','天机'])
        year['c'] = dict(year['c'])
    for year, text in zip(row['liunian'], (
        '小限：本年本宫实坐太阳', '2、太岁盘：当年本宫实坐天机',
        '太岁：本年本宫实坐太阳', '太岁：本年本宫实坐天机。但有例外。',
        '小限：本年本宫不见太阳', '小限：本年本宫实坐太阳。次年另论。')):
        year['c']['career'] = text
    return json.dumps(row, ensure_ascii=False)


class Integration(unittest.TestCase):
    def test_cli_selects_candidate_and_fails_closed(self):
        segment = serialized_chart()
        def measure():
            return campaign.measure([segment], 1, '01', set(), 0)
        with patch.object(campaign, 'Experiment', Diagnostic):
            old = measure()
        observed = []
        def fixture_run():
            result = measure()
            observed.append(result)
            return 0 if result['passed'] else 2
        # Replace only the authenticated environment and data loader.
        with patch.object(campaign, 'Experiment', Diagnostic), patch.object(fe26_run, 'run', fixture_run):
            with self.assertRaises(SystemExit) as rc:
                runpy.run_path(str(Path(__file__).with_name('fe262_diag.py')),run_name='__main__')
        self.assertEqual(rc.exception.code, 2)
        self.assertEqual(len(observed), 1)
        new = observed[0]
        self.assertEqual(old['real'], new['real'])
        self.assertEqual(new['real']['liunian_segments'], 1560)
        self.assertEqual(old['routes']['counts'].get('scored', 0), 0)
        self.assertEqual(new['routes']['route_version'], B19Diagnostic.route_version)
        self.assertFalse(new['routes']['independent_gold'])
        c = new['routes']['counts']
        self.assertEqual((c.get('scored'), c.get('correct'), c.get('natural_mismatch')), (3,2,1))
        self.assertEqual(c.get('first_reference_bound'), 3)
        self.assertEqual(old['routes']['counts']['eligible_segments'], c['eligible_segments'])
        self.assertFalse(new['gates']['routes'])
        self.assertFalse(new['passed'])


if __name__ == '__main__':
    unittest.main()
