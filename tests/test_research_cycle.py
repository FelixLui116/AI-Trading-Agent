from copy import deepcopy
from datetime import datetime, timezone, timedelta
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from scanner import office_pipeline as p
from scanner import research_cycle as cycle


class ResearchCycleTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.time = self.now.isoformat()
        self.symbols = [f'NASDAQ:T{i}' for i in range(10)]
        self.scan = {'schema':p.SCHEMA,'stage':'scanner','scan_id':'scan1',
                     'policy_sha256':'fixed','research_scope_sha256':'ten',
                     'captured_at':self.time,'updated_at':self.time,'quote_dates':['2026-11-24'],
                     'news_symbols':self.symbols,'chart_queue':[{'symbol':s} for s in self.symbols],
                     'order_authorized':False}
        shared = {'schema':p.SCHEMA,'source_scan_id':'scan1','research_scope_sha256':'ten',
                  'policy_sha256':'fixed','updated_at':self.time,'order_authorized':False}
        self.chart = {**shared,'stage':'chart','records':{s:{'review':{'status':'WAIT'}} for s in self.symbols}}
        records = {s:{'status':'GAP','checked_at':self.time,'risk_note':'Source blocked', 'sources':[]}
                   for s in self.symbols}
        self.news = {**shared,'stage':'news','batch_id':'batch1','records':deepcopy(records)}
        self.social = {**shared,'stage':'sentiment','batch_id':'batch1','records':deepcopy(records)}

    def test_documented_gaps_finish_research_without_passing_indicators(self):
        w=cycle.build_workflow(self.scan,self.chart,self.news,self.social)
        self.assertEqual(w['status'],'DONE_WITH_GAPS')
        self.assertEqual(w['manager']['status'],'READY_WITH_GAPS')
        self.assertEqual(len(w['manager']['rows']),10)
        self.assertTrue(all(r['chart_status']=='WAIT' and r['sentiment']=='UNKNOWN'
                            and r['order_authorized'] is False for r in w['manager']['rows']))
        self.assertTrue(all(role['attempted']==10 and role['gaps']==10 for role in w['roles'].values()))

    def test_rows_carry_portfolio_risk_and_final_without_authorization(self):
        w=cycle.build_workflow(self.scan,self.chart,self.news,self.social)
        self.assertEqual(w['portfolio']['rule_version'],'portfolio-risk-v2')
        self.assertEqual(w['portfolio']['account_status'],'ACCOUNT_NOT_READY')
        for r in w['manager']['rows']:
            self.assertEqual(r['risk']['reasons'],['NO_TRADE_CANDIDATE'])
            self.assertEqual(r['final']['status'],'WAIT')
            self.assertFalse(r['final']['order_authorized'])

    def test_only_current_batch_reviewed_candidates_reach_risk(self):
        acct={'status':'initialized','mode':'simulation_only','base_currency':'USD','equity':100000,
              'day_start_equity':100000,'day_pnl':0,'positions':[],'pending_orders':[],'valuation_as_of':self.time}
        cand={'symbol':self.symbols[0],'source_scan_id':'scan1','direction':'long','reference_price':100.0}
        self.chart['records'][self.symbols[0]]={'review':{'status':'REVIEWED'},'trade_candidate':cand}
        self.chart['records'][self.symbols[1]]={'review':{'status':'REVIEWED'},
                                                'trade_candidate':{**cand,'symbol':self.symbols[1],'source_scan_id':'old'}}
        self.chart['records'][self.symbols[2]]={'review':{'status':'WAIT'},'trade_candidate':{**cand,'symbol':self.symbols[2]}}
        w=cycle.build_workflow(self.scan,self.chart,self.news,self.social,account=acct)
        rows={r['symbol']:r for r in w['manager']['rows']}
        self.assertEqual(rows[self.symbols[0]]['risk']['reasons'],['NET_REWARD_RISK_TOO_LOW'])
        self.assertEqual(rows[self.symbols[0]]['final']['status'],'REJECT')
        self.assertEqual(rows[self.symbols[1]]['risk']['status'],'NO_CANDIDATE')
        self.assertEqual(w['portfolio']['rejected_inputs'][0]['reasons'],['CROSS_BATCH_CANDIDATE'])
        self.assertEqual(rows[self.symbols[2]]['risk']['status'],'NO_CANDIDATE')
        self.assertTrue(all(r['final']['order_authorized'] is False for r in rows.values()))

    def test_unattempted_stock_cannot_finish_batch(self):
        self.social['records'][self.symbols[-1]]={'status':'PENDING'}
        w=cycle.build_workflow(self.scan,self.chart,self.news,self.social)
        self.assertEqual(w['status'],'IN_PROGRESS')
        self.assertEqual(w['roles']['sentiment']['pending'],1)
        self.assertNotIn('completed_at',w)

    def test_wrong_parent_or_scope_does_not_count_as_research(self):
        for field in ('source_scan_id','research_scope_sha256'):
            stale=deepcopy(self.news);stale[field]='wrong'
            w=cycle.build_workflow(self.scan,self.chart,stale,self.social)
            self.assertEqual(w['roles']['news']['attempted'],0)
            self.assertEqual(w['status'],'IN_PROGRESS')

    def test_incoming_scan_is_queued_without_resetting_active_news(self):
        self.social['records'][self.symbols[0]]={'status':'PENDING'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(p,'STATE',Path(tmp)),patch.object(p,'ROOT',Path(tmp)):
            for name,value in [('scanner',self.scan),('chart',self.chart),('news',self.news),('sentiment',self.social)]:
                p.write_atomic(p.stage_file(name),value)
            before=p.stage_file('news').read_bytes()
            incoming={**self.scan,'scan_id':'scan2','captured_at':(self.now+timedelta(seconds=10)).isoformat()}
            selected,accepted=cycle.accept_scan(incoming)
            self.assertFalse(accepted);self.assertEqual(selected['scan_id'],'scan1')
            self.assertEqual(p.read_stage('pending-scanner')['scan_id'],'scan2')
            self.assertEqual(p.stage_file('news').read_bytes(),before)
            older={**incoming,'scan_id':'older','captured_at':(self.now+timedelta(seconds=5)).isoformat()}
            cycle.accept_scan(older)
            self.assertEqual(p.read_stage('pending-scanner')['scan_id'],'scan2')

    def test_completed_batch_allows_next_scan(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'STATE',Path(tmp)),patch('scanner.news_handoff.queue_scanner') as queue:
            p.write_atomic(p.stage_file('scanner'),self.scan)
            incoming={**self.scan,'scan_id':'scan2','captured_at':(self.now+timedelta(seconds=10)).isoformat()}
            with patch.object(cycle,'refresh_workflow',return_value={'status':'DONE_WITH_GAPS'}):
                selected,accepted=cycle.accept_scan(incoming)
            self.assertTrue(accepted);self.assertEqual(selected['scan_id'],'scan2');queue.assert_called_once()

    def test_two_chart_requests_cover_ten_without_exceeding_six(self):
        previous={'records':{},'next_cursor':0}
        with patch.object(cycle,'refresh_workflow',return_value={'roles':{'chart':{'pending':10}}}), \
             patch.object(p,'read_stage',side_effect=lambda s:self.scan if s=='scanner' else previous), \
             patch.object(p,'enrich_existing'),patch.object(p,'choose_chart_batch',return_value=(self.scan['chart_queue'],0)), \
             patch.object(p.source,'expected_dates',return_value=(None,self.now)),patch.object(p,'chart',return_value={}) as run:
            p.chart_cycle()
        self.assertEqual([len(c.args[0]) for c in run.call_args_list],[6,4])

    def test_complete_timestamp_is_stable_on_repeat_publication(self):
        first=cycle.build_workflow(self.scan,self.chart,self.news,self.social)
        second=cycle.build_workflow(self.scan,self.chart,self.news,self.social,previous=first,
                                    now=(self.now+timedelta(minutes=10)).isoformat())
        self.assertEqual(first['completed_at'],second['completed_at'])

    def test_social_counts_do_not_turn_unknown_times_into_verified_samples(self):
        records={s:{'status':'GAP','checked_at':self.time,'risk_note':'No exact timestamps',
                    'sources':[],'sample_count':0,'verified_sample_count':0,'sentiment':'UNKNOWN',
                    'buzz_change':None,'evidence':[], 'window_start':(self.now-timedelta(days=1)).isoformat(),
                    'window_end':self.time} for s in self.symbols}
        coverage={'schema':'sentiment-coverage-v1','batch_id':'batch1','source_scan_id':'scan1','records':records}
        with tempfile.TemporaryDirectory() as tmp:
            report=Path(tmp)/'report.md';report.write_text('Source gaps')
            with patch.object(p,'read_stage',side_effect=lambda s:self.scan if s=='scanner' else self.social), \
                 patch.object(p,'write_atomic'),patch.object(p,'publish_local'):
                result=cycle.save_social(coverage,report)
                self.assertEqual(result['status'],'PARTIAL')
                records[self.symbols[0]]['status']='CHECKED'
                with self.assertRaises(ValueError):cycle.save_social(coverage,report)


if __name__=='__main__':unittest.main()
