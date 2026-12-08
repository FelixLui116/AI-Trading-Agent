import copy
import json
import unittest
from datetime import timedelta
from pathlib import Path

from trading_team.agents import (ChartAnalyst, NewsAnalyst, RiskManager,
                                SentimentAnalyst, conditions, digest,
                                run_team, timestamp, validate_snapshot)
from trading_team.demo import make_demo
from trading_team.indicators import ema, rsi, sma

ROOT = Path(__file__).resolve().parent.parent


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.rules = json.loads((ROOT/'rules'/'draft-v0.3.json').read_text(encoding='utf-8-sig'))
        self.snapshot, self.account = make_demo()
        self.chart = {'status': 'CANDIDATE', 'direction': 'long', 'reference_price': 100}

    def test_six_roles_and_no_side_effects(self):
        before = [digest(v) for v in (self.rules, self.snapshot, self.account)]
        report = run_team(self.snapshot, self.rules, self.account)
        self.assertEqual(len(report['agents']), 6)
        self.assertEqual(report['data_errors'], [])
        self.assertFalse(report['order_authorized'])
        self.assertIn('RULES_NOT_ACTIVE', report['agents'][-1]['reasons'])
        self.assertEqual(before, [digest(v) for v in (self.rules, self.snapshot, self.account)])

    def test_known_indicator_values(self):
        self.assertEqual(sma([1, 2, 3, 4], 3), [None, None, 2, 3])
        self.assertEqual(ema([1, 2, 3, 4], 3), [None, None, 2, 3])
        self.assertEqual(rsi([10]*20, 14)[-1], 50)
        self.assertEqual(rsi(list(range(20)), 14)[-1], 100)
        self.assertEqual(rsi(list(range(20, 0, -1)), 14)[-1], 0)

    def test_future_data_blocks(self):
        self.snapshot['bars'][-1]['received_at'] = (timestamp(self.snapshot['as_of'])+timedelta(seconds=1)).isoformat()
        report = run_team(self.snapshot, self.rules, self.account)
        self.assertIn('FUTURE_OR_INVALID_AVAILABILITY', report['data_errors'])
        self.assertEqual(report['agents'][0]['status'], 'WAIT')

    def test_stale_data_blocks(self):
        self.snapshot['as_of'] = (timestamp(self.snapshot['as_of'])+timedelta(minutes=16)).isoformat()
        self.assertIn('STALE_OR_DELAYED_PRICE', validate_snapshot(self.snapshot, self.rules))

    def test_duplicate_and_missing_history_block(self):
        self.snapshot['bars'].append(copy.deepcopy(self.snapshot['bars'][-1]))
        self.snapshot['complete_history_verified'] = False
        errors = validate_snapshot(self.snapshot, self.rules)
        self.assertIn('DUPLICATE_BAR', errors)
        self.assertIn('HISTORY_COMPLETENESS_UNVERIFIED', errors)

    def test_missing_news_is_unknown_not_neutral(self):
        self.assertEqual(NewsAnalyst().run(self.snapshot)['status'], 'UNKNOWN')
        social = SentimentAnalyst().run(self.snapshot)
        self.assertEqual(social['status'], 'UNKNOWN')
        self.assertEqual(social['sample_size'], 0)

    def test_news_future_rejected_and_duplicates_removed(self):
        item = {'symbol': 'NASDAQ:MU', 'title': 'SUPPLIED TEST ONLY', 'url': 'https://example.com/fixture',
                'published_at': self.snapshot['as_of'], 'received_at': self.snapshot['as_of'], 'event_type': 'test'}
        future = dict(item, url='https://example.com/future',
                      received_at=(timestamp(self.snapshot['as_of'])+timedelta(days=1)).isoformat())
        self.snapshot['news'] = [item, item, future]
        result = NewsAnalyst().run(self.snapshot)
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['rejected_items'], 1)
        self.assertEqual(result['trade_authority'], 'none')

    def test_changed_expression_does_not_silently_trade(self):
        self.rules['entry']['long_all'][0] = 'RSI > 20'
        result = run_team(self.snapshot, self.rules, self.account)
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertFalse(result['order_authorized'])

    def test_news_categories_are_preliminary_not_verified(self):
        self.snapshot['news'] = [{'symbol': 'NASDAQ:MU', 'title': 'Test earnings guidance and export control',
                                 'url': 'https://example.com/test', 'published_at': self.snapshot['as_of'],
                                 'received_at': self.snapshot['as_of']}]
        item = NewsAnalyst().run(self.snapshot)['items'][0]
        self.assertEqual(item['preliminary_categories'], ['earnings', 'policy'])
        self.assertEqual(item['verification'], 'source_supplied_not_independently_verified')

    def test_sentiment_negation_stays_unknown_and_duplicates_not_counted(self):
        base = {'symbol': 'NASDAQ:MU', 'published_at': self.snapshot['as_of'],
                'received_at': self.snapshot['as_of']}
        positive = dict(base, url='https://example.com/one', text='bullish upside')
        negated = dict(base, url='https://example.com/two', text='not bullish')
        self.snapshot['social'] = [positive, positive, negated]
        result = SentimentAnalyst().run(self.snapshot)
        self.assertEqual(result['sample_size'], 2)
        self.assertEqual(result['counts']['positive'], 1)
        self.assertEqual(result['counts']['unclassified'], 1)
        self.assertEqual(result['heat_status'], 'UNKNOWN_NO_BASELINE')

    def test_default_costs_reject_reward_risk_without_changing_rules(self):
        result = RiskManager().run(self.snapshot, self.rules, self.account, self.chart)
        self.assertEqual(result['status'], 'REJECT')
        self.assertIn('NET_REWARD_RISK_TOO_LOW', result['reasons'])
        self.assertEqual(self.rules['exit']['target_fraction_of_fill_price'], 0.045)

    def test_sizing_never_exceeds_limits_with_lower_test_only_costs(self):
        # Test fixture alteration only; persisted user rules are never edited.
        self.rules['cost_assumptions']['adverse_spread_plus_slippage_fraction_per_side'] = 0.0005
        result = RiskManager().run(self.snapshot, self.rules, self.account, self.chart)
        self.assertEqual(result['status'], 'PASS_INDICATIVE')
        self.assertLessEqual(result['expected_stop_loss_usd'], 2000)
        self.assertLessEqual(result['notional_with_reserve_usd'], 100000)
        self.assertGreaterEqual(result['net_reward_risk'], 2)
        self.assertIsInstance(result['proposed_quantity'], int)

    def test_daily_loss_equality_blocks(self):
        self.account['day_pnl'] = -2000
        result = RiskManager().run(self.snapshot, self.rules, self.account, self.chart)
        self.assertIn('DAILY_LOSS_LIMIT', result['reasons'])

    def test_short_borrow_required(self):
        self.chart['direction'] = 'short'
        result = RiskManager().run(self.snapshot, self.rules, self.account, self.chart)
        self.assertIn('BORROW_UNVERIFIED', result['reasons'])

    def test_pending_orders_and_uninitialized_account_wait(self):
        self.account['pending_orders'] = [{'id': 'reserved'}]
        result = RiskManager().run(self.snapshot, self.rules, self.account, self.chart)
        self.assertEqual(result['status'], 'WAIT')
        account = json.loads((ROOT/'ledger'/'account.json').read_text(encoding='utf-8-sig'))
        result = RiskManager().run(self.snapshot, self.rules, account, self.chart)
        self.assertIn('ACCOUNT_NOT_READY', result['reasons'])

    def test_new_trigger_only(self):
        metrics = {'rsi': 60, 'macd': 1, 'macd_signal': 0.5, 'histogram': 0.5,
                   'dma': 1, 'dma_signal': 0.5, 'close': 100, 'sma_slow': 99, 'relative_volume': 2}
        prior = dict(metrics, histogram=0.4)
        scan = {'status': 'READY', 'metrics': metrics, 'prior_metrics': prior, 'previous_histogram': 0.3}
        result = ChartAnalyst().run(self.snapshot, self.rules, scan)
        self.assertEqual(result['status'], 'NO_SIGNAL')
        scan['prior_metrics'] = dict(prior, relative_volume=1)
        result = ChartAnalyst().run(self.snapshot, self.rules, scan)
        self.assertEqual(result['status'], 'CANDIDATE')
        self.assertEqual(result['direction'], 'long')

    def test_no_execution_even_with_fake_active_status(self):
        self.rules['status'] = 'active'
        self.rules['owner_approval'] = 'NOT_A_REAL_APPROVAL'
        report = run_team(self.snapshot, self.rules, self.account)
        self.assertFalse(report['agents'][-1]['order_authorized'])
        self.assertIn('EXECUTION_ADAPTER_NOT_IMPLEMENTED', report['agents'][-1]['reasons'])


if __name__ == '__main__':
    unittest.main()
