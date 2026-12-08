import copy
import json
import unittest
from pathlib import Path

from trading_team.agents import digest
from trading_team.market_scanner import (build_market_report, collect_observations,
                                         expected_filters, select_history_symbols)

ROOT = Path(__file__).resolve().parent.parent


class MarketScannerTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((ROOT/'scanner/policy-v1.json').read_text(encoding='utf-8'))
        self.calendar = json.loads((ROOT/'data/calendars/nasdaq-2026.json').read_text(encoding='utf-8'))

    def row(self, symbol='NASDAQ:TEST', volume=1000000, **extra):
        return {'symbol': symbol, 'exchange': symbol.split(':')[0], 'close': 10, 'change': 4,
                'volume': volume, 'relative_volume_10d_calc': 2,
                'RSI|60': 60, 'MACD.macd|60': 1, 'MACD.signal|60': 0.5, **extra}

    def page(self, channel, rows, total=None, **filters):
        return {'schema': 'tradingview-screener-capture-v1', 'provider': 'TradingView MCP',
                'channel': channel, 'fetched_at': '2026-10-28T16:00:00Z',
                'request': {'market': 'america', 'symbol_types': ['stock'], 'limit': 150,
                            'sort_by': 'volume', 'sort_order': 'desc',
                            'filters': {**expected_filters(channel, self.policy), **filters}},
                'response': {'success': True, 'data': {'rows': rows, 'totalCount': len(rows) if total is None else total}}}

    def bundle(self, pages):
        return {'schema': 'tradingview-market-scan-bundle-v1', 'pages': pages}

    def test_cross_channel_dedup_and_newest_observation(self):
        first = self.page('volume_spike', [self.row()])
        newest = self.page('price_up', [self.row(close=11)])
        newest['fetched_at'] = '2026-10-28T16:01:00Z'
        rows, _, _ = collect_observations(self.bundle([first, newest]), self.policy)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['close'], 11)
        self.assertEqual(rows[0]['discovery_channels'], ['price_up', 'volume_spike'])
        self.assertFalse(rows[0]['order_authorized'])

    def test_local_filter_mismatch_does_not_pass(self):
        page = self.page('volume_spike', [self.row(relative_volume_10d_calc=1.0)])
        rows, stats, rejected = collect_observations(self.bundle([page]), self.policy)
        self.assertEqual(rows, [])
        self.assertEqual(rejected['LOCAL_FILTER_MISMATCH'], 1)
        self.assertFalse(stats['volume_spike']['retrieval_completed'])

    def test_ignored_filters_locally_checked_and_coverage_not_certified(self):
        page = self.page('volume_spike', [self.row(relative_volume_10d_calc=1.0)])
        page['response']['data']['ignored_filters'] = ['relative_volume_10d_calc']
        rows, stats, rejected = collect_observations(self.bundle([page]), self.policy)
        self.assertFalse(rows)
        self.assertEqual(rejected['IGNORED_FILTER_LOCAL_REJECT'], 1)
        self.assertFalse(stats['volume_spike']['retrieval_completed'])

    def test_limit_and_short_incomplete_response_are_not_full_coverage(self):
        page = self.page('volume_spike', [self.row()], total=1000)
        _, stats, _ = collect_observations(self.bundle([page]), self.policy)
        self.assertFalse(stats['volume_spike']['retrieval_completed'])
        page['response']['data']['rows'] = []
        _, stats, _ = collect_observations(self.bundle([page]), self.policy)
        self.assertFalse(stats['volume_spike']['retrieval_completed'])

    def test_cursor_must_overlap_previous_page_boundary(self):
        first = self.page('volume_spike', [self.row(volume=100)])
        second = self.page('volume_spike', [self.row('NASDAQ:TWO', volume=10)], volume=[1, 10])
        _, stats, _ = collect_observations(self.bundle([first, second]), self.policy)
        self.assertFalse(stats['volume_spike']['retrieval_completed'])

    def test_empty_success_channel_is_valid_but_missing_channel_is_not(self):
        _, stats, _ = collect_observations(self.bundle([self.page('volume_spike', [])]), self.policy)
        self.assertTrue(stats['volume_spike']['retrieval_completed'])
        self.assertFalse(stats['price_up']['retrieval_completed'])

    def test_failed_or_partial_backend_never_complete(self):
        for key in ('success', 'partial'):
            page = self.page('volume_spike', [])
            page['response'][key] = False if key == 'success' else True
            _, stats, _ = collect_observations(self.bundle([page]), self.policy)
            self.assertFalse(stats['volume_spike']['retrieval_completed'])

    def test_missing_momentum_stays_unknown(self):
        row = self.row()
        row['RSI|60'] = None
        row['change'] = None
        rows, _, _ = collect_observations(self.bundle([self.page('volume_spike', [row])]), self.policy)
        self.assertEqual(rows[0]['snapshot_momentum'], 'UNKNOWN')
        self.assertEqual(rows[0]['price_direction'], 'unknown')

    def test_otc_retained_but_not_selected_for_priority_history(self):
        rows, _, _ = collect_observations(self.bundle([self.page('volume_spike', [self.row('OTC:TEST')])]), self.policy)
        self.assertEqual(len(rows), 1)
        self.assertIn('OTC', rows[0]['data_quality_flags'])
        self.assertEqual(select_history_symbols(rows, self.policy), [])

    def test_unexpected_universe_or_extra_filter_rejected(self):
        page = self.page('volume_spike', [])
        page['request']['symbolset'] = ['NASDAQ:MU']
        with self.assertRaises(ValueError):
            collect_observations(self.bundle([page]), self.policy)
        page['request'].pop('symbolset')
        page['request']['filters']['close'] = [5, None]
        with self.assertRaises(ValueError):
            collect_observations(self.bundle([page]), self.policy)

    def test_selected_missing_history_waits_not_false_confirmation(self):
        pages = [self.page('volume_spike', [self.row()]), self.page('price_up', []), self.page('price_down', [])]
        report = build_market_report(self.bundle(pages), self.policy,
                                     {'schema': 'tradingview-history-bundle-v1', 'captures': []}, self.calendar)
        self.assertEqual(report['counts']['history_waiting'], 1)
        self.assertEqual(report['counts']['all_three_hourly_conditions_met'], 0)
        self.assertFalse(report['order_authorized'])

    def test_real_market_capture_is_not_a_mu_only_scan(self):
        bundle = json.loads((ROOT/'data/raw/tradingview-market-scan-20261028.json').read_text(encoding='utf-8'))
        histories = json.loads((ROOT/'data/raw/tradingview-market-histories-20261028.json').read_text(encoding='utf-8'))
        before = digest(self.policy)
        report = build_market_report(bundle, self.policy, histories, self.calendar)
        self.assertEqual(report['counts']['unique_observations'], 4463)
        self.assertEqual(report['counts']['history_selected'], 6)
        self.assertEqual(report['counts']['history_reviewed'], 5)
        self.assertEqual(report['counts']['history_waiting'], 1)
        self.assertEqual(report['counts']['all_three_hourly_conditions_met'], 0)
        self.assertTrue(report['all_discovery_channels_retrieved'])
        self.assertFalse(report['atomic_market_snapshot'])
        self.assertFalse(report['order_authorized'])
        self.assertEqual(digest(self.policy), before)


if __name__ == '__main__':
    unittest.main()
