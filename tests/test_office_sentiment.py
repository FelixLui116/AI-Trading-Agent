"""Verify evidence fidelity and safe rendering when publishing a saved report."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from trading_team.sync_office_sentiment import snapshot_from_report, render_report, source_link

REPORT = Path(__file__).resolve().parent.parent / 'reports/mimi-MU-social-20261103-160724.json'


class OfficeSentimentTests(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(REPORT.read_text(encoding='utf-8'))

    def read_variant(self, report):
        with patch.object(Path, 'read_text', return_value=json.dumps(report)):
            return snapshot_from_report(REPORT)

    def test_unknown_data_and_coverage_survive_sync(self):
        snap, _, _ = self.read_variant(self.report)
        self.assertEqual(snap['sample_count'], 7)
        self.assertEqual(snap['strict_window_verified_count'], 0)
        self.assertIsNone(snap['sentiment_distribution'])
        self.assertIsNone(snap['buzz_anomaly'])
        self.assertEqual(snap['status'], 'PARTIAL_COVERAGE')
        # An extra presentation field must not replace evidence counts or authority.
        self.report['office_summary']['order_authorized'] = True
        self.report['office_summary']['sample_count'] = 10000
        snap, _, _ = self.read_variant(self.report)
        self.assertFalse(snap['order_authorized'])
        self.assertEqual(snap['sample_count'], 7)

    def test_rejects_unsupported_scores_permissions_and_bad_window(self):
        for key, value in [('order_authorized', True), ('continuous_monitoring', True),
                           ('sentiment_distribution', {'positive': 1}),
                           ('window_start', self.report['window_end']),
                           ('window_end', '2026-11-03T16:07:24')]:
            with self.subTest(key=key):
                report = copy.deepcopy(self.report)
                report[key] = value
                with self.assertRaises(ValueError):
                    self.read_variant(report)

    def test_rejects_duplicate_evidence_and_unsafe_sources(self):
        self.report['records'][1]['id'] = self.report['records'][0]['id']
        with self.assertRaises(ValueError):
            self.read_variant(self.report)
        for url in ('javascript:alert(1)', 'file:///private.txt', 'https://user:secret@example.com/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                source_link(url)

    def test_report_escapes_text_and_retains_evidence_provenance(self):
        snap, report, path = self.read_variant(self.report)
        snap['headline'] = '<script>alert(1)</script>'
        rendered = render_report(snap, report, path)
        self.assertNotIn('<script>', rendered)
        self.assertIn('&lt;script&gt;', rendered)
        self.assertIn('實際讀取的聚合摘錄', rendered)
        self.assertIn('同文轉貼（不重複計數）', rendered)
        self.assertIn('UNKNOWN', rendered)


if __name__ == '__main__':
    unittest.main()
