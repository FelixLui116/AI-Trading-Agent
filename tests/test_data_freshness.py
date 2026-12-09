from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from scanner import data_freshness as f

ROOT = Path(__file__).resolve().parent.parent
CALENDAR = json.loads((ROOT / 'data/calendars/nasdaq-2026.json').read_text(encoding='utf-8-sig'))
# Wednesday 2026-12-09 15:00 London = 10:00 New York: last closed session is 2026-12-08,
# latest complete hourly bar ends 2026-12-09 10:30 New York (15:30 UTC).
NOW = datetime(2026, 12, 9, 15, 45, tzinfo=timezone.utc)
LAST_BAR = '2026-12-09T15:30:00+00:00'


class DataFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.symbols = [f'NASDAQ:T{i}' for i in range(10)]
        quotes = [{'symbol': s, 'quote_date': '2026-12-08', 'quote_time': '2026-12-08T21:00:00+00:00'}
                  for s in self.symbols]
        self.scanner = {'scan_id': 'scan1', 'research_scope_sha256': 'ten', 'captured_at': '2026-12-09T13:30:00+00:00',
                        'quote_dates': ['2026-12-08'], 'news_symbols': self.symbols, 'chart_queue': quotes,
                        'active50': quotes, 'updated_at': '2026-12-09T13:31:00+00:00', 'order_authorized': False}
        shared = {'source_scan_id': 'scan1', 'research_scope_sha256': 'ten', 'order_authorized': False,
                  'updated_at': '2026-12-09T14:00:00+00:00'}
        self.chart = {**shared, 'records': {s: {'review': {'status': 'REVIEWED'},
                                                'quality': {'latest_complete_bar_end': LAST_BAR}} for s in self.symbols}}
        self.news = {**shared, 'batch_id': 'batch1',
                     'records': {s: {'status': 'CHECKED', 'checked_at': '2026-12-09T14:10:00+00:00'} for s in self.symbols}}
        self.social = {**shared, 'batch_id': 'batch1',
                       'records': {s: {'status': 'GAP', 'checked_at': '2026-12-09T14:20:00+00:00'} for s in self.symbols}}
        self.workflow = {'source_scan_id': 'scan1', 'cycle_id': 'batch1', 'pending_scan': None,
                         'roles': {'chart': {'status': 'DONE'}}}

    def pipeline(self, **changes):
        base = {'scanner': self.scanner, 'chart': self.chart, 'news': self.news,
                'sentiment': self.social, 'workflow': self.workflow}
        return deepcopy({**base, **changes})

    def roles(self, status, symbol='NASDAQ:T0'):
        return status['symbols'][symbol]['roles']

    def test_same_batch_latest_data_is_current(self):
        status = f.build_data_status(self.pipeline(), calendar=CALENDAR, now=NOW)
        roles = self.roles(status)
        self.assertEqual(status['batch_id'], 'batch1')
        self.assertEqual(status['expected_quote_date'], '2026-12-08')
        self.assertEqual(status['expected_bar_end'], LAST_BAR)
        for role in ('scanner', 'chart', 'news', 'sentiment'):
            self.assertEqual(roles[role]['freshness'], f.CURRENT, role)
            self.assertEqual(roles[role]['batch_id'], 'batch1')
        self.assertEqual(roles['chart']['status'], f.DONE)
        self.assertEqual(roles['news']['status'], f.DONE)
        self.assertEqual(roles['sentiment']['status'], f.WAITING_DATA)
        self.assertFalse(status['order_authorized'])

    def test_older_trading_day_and_hourly_bar_are_stale(self):
        p = self.pipeline()
        for q in p['scanner']['chart_queue']:
            q['quote_date'] = '2026-12-07'
        p['chart']['records']['NASDAQ:T0']['quality']['latest_complete_bar_end'] = '2026-12-08T20:30:00+00:00'
        roles = self.roles(f.build_data_status(p, calendar=CALENDAR, now=NOW))
        self.assertEqual(roles['scanner']['freshness'], f.STALE)
        self.assertIn('2026-12-08', roles['scanner']['reason'])
        self.assertEqual(roles['chart']['freshness'], f.STALE)
        self.assertEqual(roles['chart']['status'], f.DONE)

    def test_newer_saved_scan_marks_quotes_stale_but_keeps_batch(self):
        p = self.pipeline()
        p['workflow']['pending_scan'] = {'scan_id': 'scan2', 'captured_at': '2026-12-10T13:30:00+00:00'}
        status = f.build_data_status(p, calendar=CALENDAR, now=NOW)
        self.assertEqual(status['batch_id'], 'batch1')
        self.assertEqual(status['superseded_by']['scan_id'], 'scan2')
        self.assertEqual(self.roles(status)['scanner']['freshness'], f.STALE)
        self.assertEqual(self.roles(status)['news']['freshness'], f.CURRENT)

    def test_other_batch_results_are_not_counted_as_current(self):
        p = self.pipeline()
        for stage in ('chart', 'news', 'sentiment'):
            p[stage]['source_scan_id'] = 'old-scan'
        roles = self.roles(f.build_data_status(p, calendar=CALENDAR, now=NOW))
        for role in ('chart', 'news', 'sentiment'):
            self.assertEqual(roles[role]['freshness'], f.NO_DATA)
            self.assertEqual(roles[role]['status'], f.NOT_STARTED)

    def test_wait_review_and_missing_bar_are_waiting_data(self):
        p = self.pipeline()
        p['chart']['records']['NASDAQ:T0'] = {'review': {'status': 'WAIT',
                                                         'quality': {'missing_expected_starts': ['a', 'b']}}}
        entry = self.roles(f.build_data_status(p, calendar=CALENDAR, now=NOW))['chart']
        self.assertEqual(entry['status'], f.WAITING_DATA)
        self.assertEqual(entry['freshness'], f.NO_DATA)

    def test_partial_progress_and_unstarted_roles(self):
        p = self.pipeline()
        p['chart']['records']['NASDAQ:T9'] = {}
        p['workflow']['roles']['chart']['status'] = 'IN_PROGRESS'
        status = f.build_data_status(p, calendar=CALENDAR, now=NOW)
        self.assertEqual(self.roles(status, 'NASDAQ:T9')['chart']['status'], f.NOT_STARTED)
        self.assertEqual(status['roles']['chart']['status'], f.IN_PROGRESS)
        self.assertEqual(status['roles']['risk']['status'], f.NOT_STARTED)
        self.assertEqual(status['roles']['decision']['status'], f.NOT_STARTED)
        self.assertIn('尚未接入', self.roles(status)['risk']['reason'])

    def test_failed_attempt_keeps_completed_results(self):
        p = self.pipeline()
        p['chart']['records']['NASDAQ:T9'] = {}
        attempts = {'chart': {'status': 'FAILED', 'at': '2026-12-09T15:00:00+00:00', 'error': 'RateLimit'}}
        status = f.build_data_status(p, attempts, CALENDAR, NOW)
        self.assertEqual(status['roles']['chart']['status'], f.FAILED)
        self.assertEqual(status['roles']['chart']['last_failure']['error'], 'RateLimit')
        self.assertEqual(self.roles(status, 'NASDAQ:T0')['chart']['status'], f.DONE)
        self.assertEqual(self.roles(status, 'NASDAQ:T9')['chart']['status'], f.FAILED)

    def test_failure_older_than_saved_results_is_ignored(self):
        attempts = {'chart': {'status': 'FAILED', 'at': '2026-12-08T15:00:00+00:00', 'error': 'old'}}
        status = f.build_data_status(self.pipeline(), attempts, CALENDAR, NOW)
        self.assertEqual(status['roles']['chart']['status'], f.DONE)
        self.assertIsNone(status['roles']['chart']['last_failure'])

    def test_calendar_gap_is_unknown_not_guessed(self):
        roles = self.roles(f.build_data_status(self.pipeline(), calendar=None, now=NOW))
        self.assertEqual(roles['scanner']['freshness'], f.UNKNOWN)
        self.assertEqual(roles['chart']['freshness'], f.UNKNOWN)

    def test_previous_cycle_is_historical(self):
        p = self.pipeline()
        p['workflow']['latest_completed'] = {'cycle_id': 'batch0', 'completed_at': '2026-12-08T16:00:00+00:00'}
        status = f.build_data_status(p, calendar=CALENDAR, now=NOW)
        self.assertEqual(status['previous_cycle']['freshness'], f.HISTORICAL)
        self.assertEqual(len(status['active50']), 10)

    def test_publish_reads_saved_failure_and_calendar(self):
        import tempfile
        from unittest.mock import patch
        from scanner import office_pipeline as op
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'chart-last-attempt.json').write_text(json.dumps(
                {'status': 'FAILED', 'at': '2026-12-09T15:00:00+00:00', 'error': 'RateLimit'}))
            with patch.object(op, 'STATE', state):
                status = op.data_status(self.pipeline(), NOW)
        self.assertEqual(status['roles']['chart']['status'], f.FAILED)
        self.assertEqual(status['expected_quote_date'], '2026-12-08')
        self.assertEqual(status['roles']['risk']['status'], f.NOT_STARTED)

    def test_no_scanner_batch_returns_none(self):
        self.assertIsNone(f.build_data_status({'scanner': None}, calendar=CALENDAR, now=NOW))


if __name__ == '__main__':
    unittest.main()
