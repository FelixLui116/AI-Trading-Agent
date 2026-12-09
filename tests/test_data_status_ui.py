import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'sites/pixel-ai-office/dist/data-status-ui.js'

# Runs the Dashboard script in a bare Node VM (no DOM) and returns its rendered fragments.
HARNESS = r"""
const fs=require('fs'),vm=require('vm');
const [file,payload]=process.argv.slice(1);
const ctx={window:{},document:{querySelector:()=>null,querySelectorAll:()=>[]},console};
ctx.window.OFFICE_PIPELINE=JSON.parse(payload);
vm.createContext(ctx);vm.runInContext(fs.readFileSync(file,'utf8')+
 ';globalThis.out={valid:!!savedDataStatus(window.OFFICE_PIPELINE),stock:stockStatusHTML("NASDAQ:AAA"),missing:stockStatusHTML("NASDAQ:ZZZ"),legend:dataStatusLegendHTML()};',ctx);
process.stdout.write(JSON.stringify(ctx.out));
"""


def entry(freshness, status, reason='依據'):
    return {'freshness': freshness, 'status': status, 'reason': reason,
            'source_time': '2026-12-08T21:00:00+00:00', 'batch_id': 'batch1'}


@unittest.skipUnless(shutil.which('node'), 'Node.js not installed')
class DataStatusUiTests(unittest.TestCase):
    def payload(self):
        roles = {'scanner': entry('STALE', 'DONE'), 'chart': entry('CURRENT', 'WAITING_DATA'),
                 'news': entry('CURRENT', 'DONE', '<img src=x onerror=alert(1)>'),
                 'sentiment': entry('NO_DATA', 'NOT_STARTED'), 'risk': entry('NO_DATA', 'NOT_STARTED'),
                 'decision': entry('NO_DATA', 'FAILED')}
        summary = {r: {'status': 'DONE', 'freshness_counts': {'CURRENT': 1}, 'last_failure': None} for r in roles}
        return {'scanner': {'scan_id': 'scan1', 'research_scope_sha256': 'ten'},
                'data_status': {'schema': 'data-status-v1', 'order_authorized': False, 'batch_id': 'batch1',
                                'source_scan_id': 'scan1', 'research_scope_sha256': 'ten',
                                'evaluated_at': '2026-12-09T15:00:00+00:00', 'roles': summary,
                                'symbols': {'NASDAQ:AAA': {'rank': 1, 'roles': roles}}}}

    def render(self, payload):
        result = subprocess.run(['node', '-e', HARNESS, str(SCRIPT), json.dumps(payload)],
                                capture_output=True, text=True, check=True, timeout=30)
        return json.loads(result.stdout)

    def test_labels_each_role_with_freshness_and_status(self):
        out = self.render(self.payload())
        self.assertTrue(out['valid'])
        for text in ('過期資料 · 完成', '當批資料 · 等待資料', '尚無資料 · 未開始', '失敗', '小盾・風險', '批次 batch1'):
            self.assertIn(text, out['stock'])
        self.assertIn('歷史樣本', out['legend'])

    def test_source_text_is_escaped(self):
        out = self.render(self.payload())
        self.assertNotIn('<img', out['stock'])
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', out['stock'])

    def test_unknown_stock_is_not_given_a_label(self):
        self.assertIn('無法判定新舊', self.render(self.payload())['missing'])

    def test_status_from_another_batch_is_rejected(self):
        payload = self.payload()
        payload['data_status']['source_scan_id'] = 'old-scan'
        out = self.render(payload)
        self.assertFalse(out['valid'])
        self.assertIn('無法判定新舊', out['stock'])
        self.assertIn('沒有資料新舊判定', out['legend'])

    def test_order_authorization_flag_must_stay_false(self):
        payload = self.payload()
        payload['data_status']['order_authorized'] = True
        self.assertFalse(self.render(payload)['valid'])


if __name__ == '__main__':
    unittest.main()
