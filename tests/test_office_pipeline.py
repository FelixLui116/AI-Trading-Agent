from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from scanner.office_pipeline import choose_chart_batch, scanner_snapshot

ROOT = Path(__file__).resolve().parent.parent

class OfficePipelineTests(unittest.TestCase):
    def test_independent_discovery_retains_stocks_outside_turnover_top50(self):
        path = ROOT / 'reports/xiaosen-stock-monitor-20261123-104707.json'
        result = scanner_snapshot(json.loads(path.read_text()), path)
        active = {r['symbol'] for r in result['active50']}
        self.assertEqual(len(active), 50)
        self.assertTrue(any(r['symbol'] not in active for r in result['anomalies']))
        self.assertEqual(result['counts']['outside_top50_anomalies'], 2853)
        self.assertEqual([r['symbol'] for r in result['chart_queue']], [r['symbol'] for r in result['active50'][:10]])
        self.assertEqual(result['news_symbols'], [r['symbol'] for r in result['chart_queue']])
        self.assertFalse(result['order_authorized'])

    def test_incomplete_source_cannot_replace_dashboard(self):
        path = ROOT / 'reports/xiaosen-stock-monitor-20261123-104707.json'
        report = json.loads(path.read_text())
        report['coverage']['retrieval_completed'] = False
        with self.assertRaises(ValueError):
            scanner_snapshot(report,path)

    def test_waiting_first_six_do_not_starve_next_candidates(self):
        now = datetime(2026,11,23,12,tzinfo=timezone.utc)
        expected = now-timedelta(hours=1)
        rows = [{'symbol':str(n)} for n in range(12)]
        history = {str(n):{'policy_sha256':'fixed','updated_at':now.isoformat(),
                          'review':{'status':'WAIT'}} for n in range(6)}
        selected,cursor = choose_chart_batch(rows,history,0,'fixed',now,expected)
        self.assertEqual([r['symbol'] for r in selected], [str(n) for n in range(6,12)])
        self.assertEqual(cursor,0)

    def test_new_hour_requires_new_review_but_same_hour_can_reuse(self):
        now = datetime(2026,11,23,12,tzinfo=timezone.utc)
        rows=[{'symbol':'MU'}]
        history={'MU':{'policy_sha256':'fixed','updated_at':now.isoformat(),
                       'review':{'status':'REVIEWED','latest_complete_bar_end':now.isoformat()}}}
        self.assertEqual(choose_chart_batch(rows,history,0,'fixed',now,now)[0],[])
        self.assertEqual(len(choose_chart_batch(rows,history,0,'fixed',now,now+timedelta(hours=1))[0]),1)

if __name__=='__main__':unittest.main()
