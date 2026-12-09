from copy import deepcopy
from datetime import date, timedelta
import unittest

import json
from pathlib import Path
import tempfile

from trading_team.portfolio_risk import (ROOT, PortfolioRiskManager, correlation_report, entry_rules_for,
                                         init_cash_account, load_rules, mark_cash_only, run_portfolio, validate_rules)

AS_OF = '2026-12-09T15:00:00+00:00'
SYMBOLS = [f'NASDAQ:T{i}' for i in range(10)]


def batch():
    return {'batch_id': 'b1', 'source_scan_id': 's1', 'research_scope_sha256': 'ten',
            'symbols': list(SYMBOLS), 'as_of': AS_OF}


def account(**changes):
    base = {'status': 'initialized', 'mode': 'simulation_only', 'base_currency': 'USD',
            'equity': 100000, 'day_start_equity': 100000, 'day_pnl': 0,
            'positions': [], 'pending_orders': [], 'valuation_as_of': AS_OF}
    return {**base, **changes}


def candidate(symbol='NASDAQ:T0', direction='long', price=100.0, **changes):
    return {'symbol': symbol, 'batch_id': 'b1', 'research_scope_sha256': 'ten',
            'direction': direction, 'reference_price': price, **changes}


def stages(reviewed=True):
    shared = {'source_scan_id': 's1', 'research_scope_sha256': 'ten'}
    status = 'REVIEWED' if reviewed else 'WAIT'
    return {'chart': {**shared, 'records': {s: {'review': {'status': status}} for s in SYMBOLS}},
            'news': dict(shared), 'sentiment': dict(shared)}


class PortfolioRuleFileTests(unittest.TestCase):
    def test_recorded_owner_values(self):
        rules = load_rules()
        self.assertEqual(rules['risk']['per_trade_stop_risk_equity_fraction'], 0.02)
        self.assertEqual(rules['risk']['max_open_stop_risk_equity_fraction'], 0.02)
        self.assertEqual(rules['risk']['max_gross_notional_equity_fraction'], 1.0)
        self.assertEqual(rules['risk']['daily_loss_stop_fraction_of_day_start_equity'], 0.02)
        self.assertEqual(rules['risk']['minimum_reward_risk_after_costs'], 2.0)
        self.assertEqual(rules['scope']['max_positions'], 10)
        self.assertIsNone(rules['scope']['max_entries_per_session'])
        self.assertEqual(rules['correlation']['action'], 'alert_only_no_sizing_effect')
        self.assertIsNone(rules['correlation']['alert_threshold'])
        self.assertEqual(rules['entry']['status'], 'mu_draft_v0.3_conditions_applied')
        self.assertFalse(rules['agent_can_modify_rules'])

    def test_entry_rules_copy_mu_conditions_with_only_symbol_changed(self):
        mu = json.loads((ROOT / 'rules/draft-v0.3.json').read_text(encoding='utf-8'))
        entry = entry_rules_for('NASDAQ:AAPL', load_rules())
        self.assertEqual(entry['scope']['symbol'], 'NASDAQ:AAPL')
        self.assertEqual(entry['entry'], mu['entry'])
        self.assertEqual(entry['indicators'], mu['indicators'])
        self.assertEqual({k: v for k, v in entry['scope'].items() if k != 'symbol'},
                         {k: v for k, v in mu['scope'].items() if k != 'symbol'})
        undefined = deepcopy(load_rules())
        undefined['entry'] = {'status': 'not_defined_for_multi_stock'}
        self.assertIsNone(entry_rules_for('NASDAQ:AAPL', undefined))

    def test_rejects_non_simulation_or_modifiable_rules(self):
        rules = load_rules()
        for key, value in (('execution_mode', 'live'), ('agent_can_modify_rules', True)):
            changed = deepcopy(rules)
            changed[key] = value
            with self.assertRaises(ValueError):
                validate_rules(changed)


class PortfolioRiskTests(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules()
        # Test-only variant so sizing paths can be exercised; the recorded file keeps 2.0.
        self.loose = deepcopy(self.rules)
        self.loose['risk']['minimum_reward_risk_after_costs'] = 1.5

    def run_risk(self, rules=None, acct=None, cands=(), closes=None):
        return PortfolioRiskManager().run(rules or self.loose, batch(), acct or account(), cands, closes)

    def test_no_entry_rules_means_no_candidate_for_every_stock(self):
        undefined = deepcopy(self.rules)
        undefined['entry'] = {'status': 'not_defined_for_multi_stock'}
        result = run_portfolio(undefined, batch(), account(), stages())
        self.assertEqual({r['status'] for r in result['risk']['records'].values()}, {'NO_CANDIDATE'})
        self.assertTrue(all(r['reasons'] == ['ENTRY_RULES_NOT_DEFINED_FOR_MULTI_STOCK']
                            for r in result['risk']['records'].values()))
        self.assertTrue(all(r['status'] == 'WAIT' and r['order_authorized'] is False
                            for r in result['final']['records'].values()))

    def test_no_signal_stocks_wait_with_reason(self):
        result = run_portfolio(self.rules, batch(), account(), stages())
        self.assertTrue(all(r['reasons'] == ['NO_TRADE_CANDIDATE'] for r in result['risk']['records'].values()))

    def test_recorded_costs_with_fixed_levels_fail_minimum_reward_risk(self):
        r = self.run_risk(rules=self.rules, cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['status'], 'REJECT')
        self.assertEqual(r['reasons'], ['NET_REWARD_RISK_TOO_LOW'])
        self.assertAlmostEqual(r['net_reward_risk'], 1.94, places=2)

    def test_aggregate_two_percent_leaves_no_room_for_second_full_trade(self):
        out = self.run_risk(cands=[candidate('NASDAQ:T0'), candidate('NASDAQ:T1')])
        first, second = out['records']['NASDAQ:T0'], out['records']['NASDAQ:T1']
        self.assertEqual(first['status'], 'PASS_INDICATIVE')
        self.assertLessEqual(first['expected_stop_loss_usd'], 2000)
        self.assertLessEqual(first['notional_with_reserve_usd'], 100000)
        self.assertEqual(second['status'], 'REJECT')
        self.assertEqual(second['reasons'], ['NO_RISK_CAPACITY'])
        self.assertIn('2x', first['slippage_stress'])
        self.assertLess(first['slippage_stress']['3x']['net_reward_risk'], first['net_reward_risk'])

    def test_existing_positions_count_against_stop_risk_and_gross_exposure(self):
        held = [{'symbol': 'NASDAQ:X', 'direction': 'long', 'notional_usd': 99000, 'stop_risk_usd': 100}]
        r = self.run_risk(acct=account(positions=held), cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['status'], 'PASS_INDICATIVE')
        self.assertLessEqual(r['notional_with_reserve_usd'], 1000)

    def test_short_notional_counts_as_gross_exposure(self):
        held = [{'symbol': 'NASDAQ:X', 'direction': 'short', 'notional_usd': -100000, 'stop_risk_usd': 10}]
        r = self.run_risk(acct=account(positions=held), cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['NO_RISK_CAPACITY'])

    def test_cross_batch_and_outside_batch_candidates_rejected(self):
        out = self.run_risk(cands=[candidate(batch_id='old'), candidate('NASDAQ:ZZZ')])
        self.assertEqual([r['reasons'][0] for r in out['rejected_inputs']],
                         ['CROSS_BATCH_CANDIDATE', 'SYMBOL_OUTSIDE_BATCH'])
        self.assertEqual(out['records']['NASDAQ:T0']['status'], 'NO_CANDIDATE')

    def test_account_gates_wait(self):
        for acct, reason in ((account(status='draft'), 'ACCOUNT_NOT_READY'),
                             (account(valuation_as_of='2026-12-08T15:00:00+00:00'), 'ACCOUNT_VALUATION_NOT_SAME_TIME'),
                             (account(pending_orders=[{'symbol': 'NASDAQ:T5'}]), 'PENDING_ORDERS_PRESENT')):
            r = self.run_risk(acct=acct, cands=[candidate()])['records']['NASDAQ:T0']
            self.assertEqual((r['status'], r['reasons']), ('WAIT', [reason]))

    def test_daily_loss_blocks_new_entries(self):
        r = self.run_risk(acct=account(day_pnl=-2000, equity=98000), cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['DAILY_LOSS_LIMIT'])

    def test_max_positions_and_already_held(self):
        held = [{'symbol': f'NASDAQ:H{i}', 'direction': 'long', 'notional_usd': 1, 'stop_risk_usd': 0}
                for i in range(10)]
        r = self.run_risk(acct=account(positions=held), cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['MAX_POSITIONS'])
        held = [{'symbol': 'NASDAQ:T0', 'direction': 'long', 'notional_usd': 1, 'stop_risk_usd': 0}]
        r = self.run_risk(acct=account(positions=held), cands=[candidate()])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['SYMBOL_ALREADY_HELD'])

    def test_short_requires_fresh_borrow_evidence(self):
        r = self.run_risk(cands=[candidate(direction='short')])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['BORROW_UNVERIFIED'])
        borrow = {'symbol': 'NASDAQ:T0', 'available': True, 'source': 'fixture', 'available_shares': 50,
                  'fee_per_share_for_session': 0.0, 'verified_at': '2026-12-09T14:55:00+00:00'}
        r = self.run_risk(cands=[candidate(direction='short', borrow=borrow)])['records']['NASDAQ:T0']
        self.assertEqual(r['status'], 'PASS_INDICATIVE')
        self.assertLessEqual(r['proposed_quantity'], 50)
        stale = {**borrow, 'verified_at': '2026-12-09T14:00:00+00:00'}
        r = self.run_risk(cands=[candidate(direction='short', borrow=stale)])['records']['NASDAQ:T0']
        self.assertEqual(r['reasons'], ['BORROW_UNVERIFIED'])

    def test_final_decision_never_authorizes_and_checks_batch(self):
        out = run_portfolio(self.loose, batch(), account(), stages(), [candidate()])
        final = out['final']['records']['NASDAQ:T0']
        self.assertEqual(final['status'], 'SIMULATION_CANDIDATE')
        self.assertFalse(final['order_authorized'])
        self.assertIn('SIMULATION_LEDGER_NOT_CONNECTED', final['reasons'])
        other = stages()
        other['news']['source_scan_id'] = 'old'
        final = run_portfolio(self.loose, batch(), account(), other, [candidate()])['final']['records']['NASDAQ:T0']
        self.assertEqual(final['status'], 'WAIT')
        self.assertIn('NEWS_NOT_SAME_BATCH', final['reasons'])
        final = run_portfolio(self.loose, batch(), account(), stages(False), [candidate()])['final']['records']['NASDAQ:T0']
        self.assertIn('CHART_INDICATORS_NOT_REVIEWED', final['reasons'])

    def test_inputs_not_mutated(self):
        rules, acct = deepcopy(self.loose), account()
        run_portfolio(rules, batch(), acct, stages(), [candidate()])
        self.assertEqual(rules, self.loose)
        self.assertEqual(acct, account())


class CorrelationTests(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules()

    def closes(self, n, factor=1.0, offset=0):
        start = date(2026, 1, 1)
        out, price = [], 100.0
        for i in range(n):
            price *= 1+factor*(0.01 if i % 2 else -0.008)
            out.append({'date': (start+timedelta(days=i+offset)).isoformat(), 'close': price})
        return out

    def test_single_leg_not_applicable(self):
        r = correlation_report(self.rules, [('A', 'long')], {})
        self.assertEqual(r['status'], 'NOT_APPLICABLE')

    def test_insufficient_common_sessions_waits(self):
        r = correlation_report(self.rules, [('A', 'long'), ('B', 'long')],
                               {'A': self.closes(61), 'B': self.closes(61, offset=10)})
        self.assertEqual(r['status'], 'WAITING_FOR_DATA')
        self.assertEqual(r['common_sessions'], 51)

    def test_direction_adjusted_and_alert_only(self):
        r = correlation_report(self.rules, [('A', 'long'), ('B', 'short')],
                               {'A': self.closes(70), 'B': self.closes(70, factor=2)})
        pair = r['pairs'][0]
        self.assertEqual(r['status'], 'COMPUTED')
        self.assertAlmostEqual(pair['correlation'], 1.0)
        self.assertAlmostEqual(pair['direction_adjusted'], -1.0)
        self.assertFalse(pair['alert'])
        self.assertFalse(r['affects_sizing'])


class TenStockEntryTests(unittest.TestCase):
    def test_real_capture_runs_mu_conditions_for_another_symbol(self):
        from scanner.office_pipeline import ten_stock_entry
        from trading_team.tradingview import normalize_capture
        calendar = json.loads((ROOT/'data/calendars/nasdaq-2026.json').read_text(encoding='utf-8'))
        capture = json.loads((ROOT/'data/raw/tradingview-MU-1h-20261028.json').read_text(encoding='utf-8'))
        snapshot, _ = normalize_capture(capture, calendar)
        snapshot['symbol'] = 'NASDAQ:AAPL'
        out = ten_stock_entry(snapshot, 'NASDAQ:AAPL', 'scan1')
        self.assertEqual(out['entry_check']['rule_version'], 'portfolio-risk-v2+draft-v0.3-entry')
        self.assertEqual(out['entry_check']['data_errors'], [])
        self.assertIn(out['entry_check']['status'], ('NO_SIGNAL', 'CANDIDATE'))
        if 'trade_candidate' in out:
            self.assertFalse(out['trade_candidate']['order_authorized'])
        snapshot['symbol'] = 'NASDAQ:MU'
        self.assertIn('SYMBOL_MISMATCH', ten_stock_entry(snapshot, 'NASDAQ:AAPL', 'scan1')['entry_check']['data_errors'])


class CashAccountTests(unittest.TestCase):
    def test_init_cash_account_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sim-account.json'
            acct = init_cash_account(path, AS_OF)
            self.assertEqual((acct['equity'], acct['cash'], acct['positions'], acct['pending_orders']),
                             (100000, 100000, [], []))
            with self.assertRaises(FileExistsError):
                init_cash_account(path, AS_OF)

    def test_cash_only_account_valid_for_batch_and_feeds_risk(self):
        with tempfile.TemporaryDirectory() as folder:
            acct = init_cash_account(Path(folder) / 'a.json', '2026-12-01T00:00:00+00:00')
        out = run_portfolio(load_rules(), batch(), mark_cash_only(acct, AS_OF), stages())
        self.assertEqual(out['risk']['account_status'], 'READY')
        self.assertEqual(out['risk']['summary']['open_stop_risk_limit_usd'], 2000)
        held = {**acct, 'positions': [{'symbol': 'X', 'direction': 'long', 'notional_usd': 1, 'stop_risk_usd': 0}]}
        self.assertEqual(mark_cash_only(held, AS_OF)['valuation_as_of'], acct['valuation_as_of'])


if __name__ == '__main__':
    unittest.main()
