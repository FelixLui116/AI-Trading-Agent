from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scanner.stock_monitor_worker import history_capture, classify_quotes, expected_dates, flag_observations, recheck_gaps, review, scan_quotes

ROOT = Path(__file__).resolve().parent.parent


class StockMonitorTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 23, 12, tzinfo=timezone.utc)
        self.calendar = json.loads((ROOT / 'data/calendars/nasdaq-2026.json').read_text())
        self.policy = json.loads((ROOT / 'scanner/policy-v1.json').read_text())

    def quote(self, **changes):
        return {'symbol': 'MU', 'exchange': 'NMS', 'quoteType': 'EQUITY', 'currency': 'USD',
                'regularMarketPrice': 100, 'regularMarketVolume': 2000,
                'regularMarketTime': int(datetime(2026, 11, 20, 21, tzinfo=timezone.utc).timestamp()),
                'regularMarketChangePercent': 4, **changes}

    def test_unverified_etf_otc_stale_and_future_do_not_enter_ranking(self):
        quotes = [self.quote(), self.quote(symbol='ETF'), self.quote(symbol='OTC', exchange='PNK'),
                  self.quote(symbol='OLD', regularMarketTime=1795122000),
                  self.quote(symbol='FUTURE', regularMarketTime=int(self.now.timestamp())+3600)]
        listings = {'MU': 'NASDAQ', 'OTC': 'NASDAQ', 'OLD': 'NASDAQ', 'FUTURE': 'NASDAQ'}
        rows, rejected, missing = classify_quotes(quotes, listings, self.now, self.calendar)
        self.assertEqual([r['symbol'] for r in rows], ['NASDAQ:MU'])
        self.assertEqual(rejected['STALE_OR_FUTURE_QUOTE'], 2)
        self.assertEqual(rejected['NOT_VERIFIED_LISTED_USD_COMMON'], 2)
        self.assertIn('OTC', missing)

    def test_missing_volume_baseline_stays_unknown_but_price_channel_can_select(self):
        rows, _, _ = classify_quotes([self.quote()], {'MU': 'NASDAQ'}, self.now, self.calendar)
        observed = flag_observations(rows, self.policy)
        self.assertEqual(len(observed), 1)
        self.assertIsNone(observed[0]['daily_volume_alert'])
        self.assertTrue(observed[0]['daily_price_move_alert'])
        self.assertFalse(observed[0]['order_authorized'])

    def test_share_class_alias_requires_exact_directory_verification(self):
        rows, _, _ = classify_quotes([self.quote(symbol='BRK-B', exchange='NYQ')],
                                     {'BRK.B': 'NYSE'}, self.now, self.calendar)
        self.assertEqual(rows[0]['symbol'], 'NYSE:BRK.B')
        self.assertEqual(rows[0]['yahoo_symbol'], 'BRK-B')

    def test_holiday_and_short_tail_hour_are_not_expected_as_full_hours(self):
        daily, hourly = expected_dates(self.now, self.calendar)
        self.assertEqual(daily, '2026-11-20')
        self.assertEqual(hourly.isoformat(), '2026-11-20T20:30:00+00:00')
        _, hourly = expected_dates(datetime(2026, 11, 27, 19, tzinfo=timezone.utc), self.calendar)
        self.assertEqual(hourly.isoformat(), '2026-11-27T17:30:00+00:00')

    def test_old_successful_hourly_calculation_cannot_be_current_confirmation(self):
        old = {'status': 'REVIEWED', 'latest_complete_bar_end': '2026-11-19T20:30:00+00:00'}
        with patch('scanner.stock_monitor_worker.confirm_history', return_value=old):
            result = review({}, self.policy, self.calendar, self.now)
        self.assertEqual(result['status'], 'WAIT')
        self.assertIn('LATEST_EXPECTED_FULL_HOUR_NOT_AVAILABLE', result['reasons'])

    def test_repeated_page_is_saved_but_never_counted_as_full_coverage(self):
        class Query:
            def __init__(self, *args):
                pass
            def to_dict(self):
                return {}
        class Source:
            EquityQuery = Query
            @staticmethod
            def screen(query, offset, **kwargs):
                return {'start': offset, 'total': 2, 'quotes': [{'symbol': 'DUPLICATE'}]}
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as directory, patch('scanner.stock_monitor_worker.time.sleep'):
            quotes, coverage = scan_quotes(Source(), Path(directory), 'trial')
            self.assertEqual(len(list(Path(directory).glob('*.json'))), 2)
        self.assertEqual(len(quotes), 1)
        self.assertFalse(coverage['retrieval_completed'])
        self.assertIn('Repeated', coverage['error'])

    def test_gap_not_in_hourly_or_half_hour_source_stays_waiting(self):
        class Frame:
            empty = False
            class index:
                tz = 'UTC'
            def __contains__(self, key):
                return False
            def iterrows(self):
                for minute in (30, 60):
                    instant = datetime(2026, 11, 5, 14, tzinfo=timezone.utc)
                    from datetime import timedelta
                    yield instant + timedelta(minutes=minute), {
                        'Open': 100, 'High': 102, 'Low': 99, 'Close': 101, 'Volume': 1000}
        class Ticker:
            def history(self, **kwargs):
                return Frame()
        class Source:
            @staticmethod
            def Ticker(symbol):
                return Ticker()
        original = {'response': {'count': 1, 'bars': [dict(t=1793889000, o=100, h=102, l=99, c=101, v=1000)]}}
        waiting = {'status': 'WAIT', 'quality': {'missing_expected_starts': ['2026-11-05T17:30:00+00:00']}}
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as directory:
            result = recheck_gaps(Source(), original, waiting, {'symbol': 'NASDAQ:MU', 'yahoo_symbol': 'MU'},
                                 Path(directory), 'gap-test', self.policy, self.calendar)
            self.assertEqual(len(list(Path(directory).glob('*.json'))), 2)
        self.assertEqual(result['status'], 'WAIT')
        self.assertEqual(len(result['source_gap_checks']), 2)
        self.assertTrue(all(c['recovered_hours'] == 0 for c in result['source_gap_checks']))
        self.assertEqual(result['unrecovered_starts'], ['2026-11-05T17:30:00+00:00'])

    def test_split_keeps_only_post_split_sessions_without_adjusting_prices(self):
        import pandas as pd
        index = pd.DatetimeIndex(['2026-11-19 14:30', '2026-11-19 15:30', '2026-11-20 14:30', '2026-11-20 15:30'], tz='UTC')
        frame = pd.DataFrame({'Open': [800, 801, 100, 101], 'High': [810, 811, 102, 103], 'Low': [790, 791, 99, 100],
                              'Close': [805, 806, 101, 102], 'Volume': [10, 11, 80, 81],
                              'Stock Splits': [0, 0, 8.0, 0]}, index=index)
        class Source:
            class Ticker:
                def __init__(self, symbol):
                    pass
                def history(self, **kwargs):
                    return frame
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as directory:
            capture = history_capture(Source, {'symbol': 'NASDAQ:SNDK', 'yahoo_symbol': 'SNDK'},
                                      Path(directory), 'split-test', self.calendar)
        bars = capture['response']['bars']
        self.assertEqual([b['c'] for b in bars], [101, 102])
        self.assertEqual(capture['split_handling']['retained_from_session'], '2026-11-20')
        self.assertEqual(capture['split_handling']['method'], 'POST_SPLIT_WINDOW_ONLY_NO_ADJUSTMENT_APPLIED')


if __name__ == '__main__':
    unittest.main()
