from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest

from scanner.news_handoff import validate_coverage
from scanner.office_pipeline import scanner_snapshot


class NewsHandoffTests(unittest.TestCase):
    def setUp(self):
        self.batch = {'batch_id': 'test', 'source_scan_id': 'scan',
                      'symbols': [f'NASDAQ:T{i}' for i in range(10)]}
        self.coverage = {'schema': 'news-coverage-v1', 'batch_id': 'test', 'source_scan_id': 'scan',
                         'records': {s: {'status': 'CHECKED', 'checked_at': datetime.now(timezone.utc).isoformat(),
                            'risk_note': 'No verified new catalyst in checked sources; coverage limited',
                            'sources': [{'url': 'https://www.sec.gov/edgar/search/', 'name': 'SEC',
                                         'coverage_note': 'Public filings only'}]} for s in self.batch['symbols']}}

    def test_each_of_ten_requires_sources_before_completion(self):
        self.assertEqual(len(validate_coverage(self.batch, self.coverage, complete=True)), 10)
        self.coverage['records']['NASDAQ:T9']['sources'] = []
        with self.assertRaises(ValueError):
            validate_coverage(self.batch, self.coverage, complete=True)

    def test_gap_can_save_progress_but_cannot_complete(self):
        self.coverage['records']['NASDAQ:T9'].update(status='GAP', sources=[])
        validate_coverage(self.batch, self.coverage)
        with self.assertRaises(ValueError):
            validate_coverage(self.batch, self.coverage, complete=True)

    def test_old_scope_wrong_batch_and_unsafe_links_are_rejected(self):
        for mutate in [lambda c: c.update(source_scan_id='old'),
                       lambda c: c['records'].pop('NASDAQ:T9'),
                       lambda c: c['records']['NASDAQ:T9']['sources'][0].update(url='javascript:alert(1)')]:
            bad = deepcopy(self.coverage)
            mutate(bad)
            with self.assertRaises(ValueError):
                validate_coverage(self.batch, bad)

    def test_mu_is_not_added_when_outside_turnover_top_ten(self):
        root = Path(__file__).resolve().parent.parent
        path = root / 'reports/xiaosen-stock-monitor-20261123-104707.json'
        report = json.loads(path.read_text())
        mu = next(r for r in report['active50'] if r['symbol'] == 'NASDAQ:MU')
        mu['value'] = 1
        report['active50'].sort(key=lambda r: r['value'], reverse=True)
        stage = scanner_snapshot(report, path)
        self.assertEqual(len(stage['chart_queue']), 10)
        self.assertNotIn('NASDAQ:MU', stage['news_symbols'])
        self.assertEqual(stage['news_symbols'], [r['symbol'] for r in stage['chart_queue']])


if __name__ == '__main__':
    unittest.main()
