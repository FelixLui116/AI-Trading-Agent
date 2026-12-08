import copy
import json
import os
import subprocess
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from trading_team.agents import run_team, timestamp, validate_snapshot
from trading_team.tradingview import normalize_capture, session_for, unpack

ROOT = Path(__file__).resolve().parent.parent


class TradingViewTests(unittest.TestCase):
    def setUp(self):
        self.calendar = json.loads((ROOT/'data'/'calendars'/'nasdaq-2026.json').read_text(encoding='utf-8'))
        self.rules = json.loads((ROOT/'rules'/'draft-v0.3.json').read_text(encoding='utf-8-sig'))

    def capture(self, starts, fetched):
        return {'schema': 'tradingview-ohlcv-capture-v1', 'provider': 'TradingView MCP',
                'fetched_at': fetched, 'request': {'symbol': 'NASDAQ:MU', 'interval': '1h'},
                'response': {'success': True, 'symbol': 'NASDAQ:MU', 'interval': '1h',
                             'format': 'rows', 'count': len(starts), 'has_more': False,
                             'bars': [{'t': int(timestamp(start).timestamp()), 'o': 100, 'h': 102,
                                       'l': 99, 'c': 101, 'v': 1000} for start in starts]}}

    def test_calendar_dst_holiday_and_early_close(self):
        before = session_for(date(2026, 3, 6), self.calendar)
        after = session_for(date(2026, 3, 9), self.calendar)
        self.assertEqual(before[0].hour, 14)
        self.assertEqual(after[0].hour, 13)
        self.assertIsNone(session_for(date(2026, 7, 3), self.calendar))
        opened, closed = session_for(date(2026, 11, 27), self.calendar)
        self.assertEqual(closed-opened, timedelta(hours=3, minutes=30))
        with self.assertRaises(ValueError):
            session_for(date(2027, 1, 4), self.calendar)

    def test_forming_and_tail_excluded_receipt_not_backdated(self):
        starts = [f'2026-10-27T{hour:02}:30:00Z' for hour in range(13, 20)]
        starts += ['2026-10-28T13:30:00Z', '2026-10-28T14:30:00Z']
        capture = self.capture(starts, '2026-10-28T15:00:00Z')
        snapshot, summary = normalize_capture(capture, self.calendar)
        self.assertEqual(summary['skipped']['short_session_tail_bar'], 1)
        self.assertEqual(summary['skipped']['forming_bar'], 1)
        self.assertEqual(len(snapshot['bars']), 7)
        self.assertEqual(snapshot['bars'][-1]['end'], '2026-10-28T14:30:00+00:00')
        self.assertTrue(all(b['received_at'] == snapshot['as_of'] for b in snapshot['bars']))
        self.assertEqual(summary['missing_expected_bar_count'], 0)

    def test_missing_whole_session_detected(self):
        capture = self.capture(['2026-10-26T13:30:00Z', '2026-10-28T13:30:00Z'], '2026-10-28T15:00:00Z')
        snapshot, summary = normalize_capture(capture, self.calendar)
        self.assertFalse(snapshot['complete_history_verified'])
        self.assertEqual(summary['missing_expected_bar_count'], 11)

    def test_partial_leading_session_trimmed_not_gap_filled(self):
        capture = self.capture(['2026-10-27T18:30:00Z', '2026-10-27T19:30:00Z',
                                '2026-10-28T13:30:00Z'], '2026-10-28T15:00:00Z')
        snapshot, summary = normalize_capture(capture, self.calendar)
        self.assertEqual(summary['skipped']['partial_first_session_boundary'], 2)
        self.assertEqual(len(snapshot['bars']), 1)
        self.assertEqual(snapshot['bars'][0]['slot'], 0)

    def test_duplicate_unequal_columns_and_wrong_symbol_rejected(self):
        capture = self.capture(['2026-10-28T13:30:00Z']*2, '2026-10-28T15:00:00Z')
        with self.assertRaises(ValueError):
            normalize_capture(capture, self.calendar)
        response = dict(capture['response'], format='columns', count=1,
                        bars={'t': [1], 'o': [], 'h': [1], 'l': [1], 'c': [1], 'v': [1]})
        with self.assertRaises(ValueError):
            unpack(response)
        capture['response']['symbol'] = 'NASDAQ:OTHER'
        with self.assertRaises(ValueError):
            normalize_capture(capture, self.calendar)

    def test_offsession_data_not_silently_used(self):
        capture = self.capture(['2026-10-28T12:30:00Z'], '2026-10-28T15:00:00Z')
        with self.assertRaises(ValueError):
            normalize_capture(capture, self.calendar)

    def test_real_connector_capture_integration_and_historical_gate(self):
        capture = json.loads((ROOT/'data'/'raw'/'tradingview-MU-1h-20261028.json').read_text(encoding='utf-8'))
        snapshot, summary = normalize_capture(capture, self.calendar)
        self.assertEqual(summary['raw_bar_count'], 1000)
        self.assertEqual(summary['usable_bar_count'], 854)
        self.assertEqual(summary['missing_expected_bar_count'], 0)
        self.assertEqual(validate_snapshot(snapshot, self.rules), [])
        report = run_team(snapshot, self.rules, {'status': 'uninitialized_draft'})
        self.assertFalse(report['synthetic'])
        self.assertEqual(report['mode'], 'historical_analysis_only')
        self.assertEqual(report['agents'][0]['status'], 'READY')
        self.assertIn('HISTORICAL_IMPORT_NOT_EXECUTABLE', report['agents'][-1]['reasons'])
        self.assertFalse(report['order_authorized'])
        # The very same old receipt cannot pass normal live freshness checks.
        live = copy.deepcopy(snapshot)
        live.pop('analysis_mode')
        self.assertIn('STALE_OR_DELAYED_PRICE', validate_snapshot(live, self.rules))

    def test_historical_mode_still_rejects_future_bars(self):
        capture = json.loads((ROOT/'data'/'raw'/'tradingview-MU-1h-20261028.json').read_text(encoding='utf-8'))
        snapshot, _ = normalize_capture(capture, self.calendar)
        snapshot['as_of'] = snapshot['bars'][-1]['start']
        self.assertIn('FUTURE_OR_INVALID_AVAILABILITY', validate_snapshot(snapshot, self.rules))

    def test_human_cli_is_utf8_even_with_windows_legacy_encoding(self):
        result = subprocess.run([sys.executable, '-m', 'trading_team.tradingview',
                                 '--capture', 'data/raw/tradingview-MU-1h-20261028.json', '--human'],
                                cwd=ROOT, capture_output=True,
                                env={**os.environ, 'PYTHONIOENCODING': 'cp1252'}, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8'))
        self.assertIn('歷史資料接入報告', result.stdout.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
