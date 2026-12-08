from copy import deepcopy
import json
from pathlib import Path
import unittest

from trading_team.chart_structure import analyze_structure, confirmed_swings, scenarios
from trading_team.tradingview import normalize_capture
from trading_team.market_scanner import confirm_history

ROOT = Path(__file__).resolve().parent.parent


class ChartStructureTests(unittest.TestCase):
    def setUp(self):
        self.method=json.loads((ROOT/'spec/chart-observation-v1.json').read_text())
        self.calendar=json.loads((ROOT/'data/calendars/nasdaq-2026.json').read_text())
        self.policy=json.loads((ROOT/'scanner/policy-v1.json').read_text())
        self.path=next((ROOT/'data/raw/xiaosen-stock-monitor-20261123-104707').glob('*history-MU.json'))
        self.capture=json.loads(self.path.read_text())
        self.snapshot,_=normalize_capture(self.capture,self.calendar)

    def test_old_gap_can_leave_local_structure_available_without_relaxing_indicator_gate(self):
        self.assertEqual(confirm_history(self.capture,self.policy,self.calendar)['status'],'WAIT')
        result=analyze_structure(self.snapshot,self.method)
        self.assertEqual(result['status'],'AVAILABLE')
        self.assertTrue(result['data_limits']['older_missing_hours'])
        self.assertFalse(result['order_authorized'])
        self.assertFalse(result['trade_rules_changed'])
        self.assertEqual(len(result['plot_bars']),60)
        self.assertEqual(result['plot_bars'][-1]['close'],self.snapshot['bars'][-1]['close'])
        self.assertEqual(confirm_history(self.capture,self.policy,self.calendar)['status'],'WAIT')

    def test_gap_inside_local_window_blocks_price_proposals(self):
        snapshot=deepcopy(self.snapshot)
        del snapshot['bars'][-10]
        result=analyze_structure(snapshot,self.method)
        self.assertEqual(result['status'],'WAIT')
        self.assertIn('GAP_IN_LOCAL_STRUCTURE_WINDOW',result['reasons'])
        self.assertNotIn('scenarios',result)

    def test_latest_unconfirmed_extreme_is_not_a_confirmed_swing(self):
        bars=[{'high':h,'low':h-1,'end':str(i)} for i,h in enumerate([2,3,4,8,5,4,3,20])]
        highs,_=confirmed_swings(bars,2,2)
        self.assertEqual([p['price'] for p in highs],[8])
        self.assertEqual(highs[0]['confirmed_at'],'5')

    def test_observed_near_target_is_not_moved_out_to_force_two_r(self):
        plans=scenarios([{'price':100}],[{'price':101},{'price':102}],2,self.method,'UP')
        breakout=next(p for p in plans if p['name']=='long_breakout')
        self.assertEqual(breakout['target_draft'],102)
        self.assertLess(breakout['reward_risk_before_costs'],2)
        self.assertEqual(breakout['reward_risk_note'],'OBSERVED_TARGET_BELOW_2R')
        self.assertFalse(breakout['order_authorized'])

    def test_projected_target_is_identified_as_projection_and_stops_are_directional(self):
        plans=scenarios([{'price':100}],[{'price':110}],2,self.method,'DOWN')
        for plan in plans:
            low,high=plan['entry_zone']
            if plan['direction']=='long':
                self.assertLess(plan['stop_draft'],low)
                self.assertGreater(plan['target_draft'],high)
            else:
                self.assertGreater(plan['stop_draft'],high)
                self.assertLess(plan['target_draft'],low)
        projected=next(p for p in plans if p['name']=='long_breakout')
        self.assertIn('projection_not_observed',projected['target_basis'])
        self.assertEqual(projected['reward_risk_note'],'PROJECTION_ONLY_NOT_QUALIFIED')

    def test_levels_have_price_and_bar_evidence_and_method_changes_are_rejected(self):
        result=analyze_structure(self.snapshot,self.method)
        for point in result['supports']+result['resistances']:
            self.assertTrue(point['bar_end'])
            self.assertIn(point['kind'],['confirmed_swing_high','confirmed_swing_low','observed_window_high','observed_window_low','observed_last_full_hour_low','observed_last_full_hour_high'])
        changed={**self.method,'stop_buffer_atr_fraction':3}
        with self.assertRaises(ValueError):analyze_structure(self.snapshot,changed)

    def test_current_break_overrides_older_higher_highs_higher_lows(self):
        result=analyze_structure(self.snapshot,self.method)
        self.assertEqual(result['market_structure'],'BREAK_BELOW_LAST_SWING_LOW')


if __name__=='__main__':unittest.main()
