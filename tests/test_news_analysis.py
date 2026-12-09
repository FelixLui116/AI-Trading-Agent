"""阿聞新聞分析：逐股內容、時間時區、來源安全、具體缺口及同批保存。"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from scanner.news_analysis import VAGUE, normalize_analysis, pending_note
from scanner.news_handoff import check_records, template, validate_coverage, validate_news
from scanner.research_readout import build_readout, news_view

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime.now(timezone.utc)
AGO = lambda hours: (NOW - timedelta(hours=hours)).isoformat()


def full_record():
    return {'status': 'CHECKED', 'checked_at': AGO(1), 'risk_note': '公司推遲 10-Q；只作風險提示。',
            'sources': [{'name': 'Morningstar', 'url': 'https://www.morningstar.com/news/x', 'coverage_note': '已讀全文'}],
            'analysis': {'headline': '推遲 10-Q：內部控制重大缺陷',
                         'what_happened': '公司因內部控制重大缺陷推遲季度 10-Q，核數師先前報告不應再依賴。',
                         'why_it_matters': '（推論）治理及財報可信度風險，關鍵在 10-Q 提交時間及會否重述。',
                         'direction': 'NEGATIVE', 'direction_basis': '財報可信度受質疑',
                         'next_watch': '10-Q 實際提交或 NT 10-Q 原文；12-10 聽證會後新披露。',
                         'event_at': '2026-12-04', 'watch_from': '2026-12-10',
                         'sources': [{'name': 'Morningstar', 'url': 'https://www.morningstar.com/news/x',
                                      'kind': 'news', 'access': 'summary', 'published_at': AGO(30), 'retrieved_at': AGO(1)},
                                     {'name': 'SEC NT 10-Q', 'url': 'https://www.sec.gov/Archives/x.htm',
                                      'kind': 'sec_filing', 'access': 'full_text', 'published_at': AGO(40)}]}}


def gap_record():
    return {'status': 'GAP', 'checked_at': AGO(1), 'risk_note': '未找到 12-08 升幅相關公司公告。', 'sources': [],
            'gap': {'missing': '12-08 前後公司 IR／SEC 新文件', 'affects': '不能解釋 12-08 +3.99% 的原因',
                    'attempted': ['SEC EDGAR 公司文件列表', 'TradingView 新聞索引']}}


class NewsAnalysisTests(unittest.TestCase):
    def test_full_analysis_keeps_what_why_direction_when_and_times(self):
        a = normalize_analysis('NASDAQ:NVDA', full_record())
        self.assertEqual(a['direction'], 'NEGATIVE')
        self.assertEqual(a['event_at'], '2026-12-04')
        self.assertTrue(a['published_at'] and a['retrieved_at'])
        for key in ('what_happened', 'why_it_matters', 'next_watch'):
            self.assertTrue(a[key])

    def test_checked_requires_substance_and_sources(self):
        for mutate in [lambda r: r['analysis'].pop('why_it_matters'),
                       lambda r: r['analysis'].update(what_happened='待查核'),
                       lambda r: r['analysis'].update(direction='BUY'),
                       lambda r: (r['analysis'].update(sources=[]), r.update(sources=[])),
                       lambda r: r.pop('analysis')]:
            record = full_record()
            mutate(record)
            with self.assertRaises(ValueError):
                normalize_analysis('NASDAQ:NVDA', record)

    def test_times_need_timezone_not_future_and_order(self):
        for mutate in [lambda s: s.update(published_at='2026-12-07T08:27:00'),
                       lambda s: s.update(published_at=(NOW + timedelta(hours=2)).isoformat()),
                       lambda s: s.update(published_at=AGO(1), retrieved_at=AGO(5))]:
            record = full_record()
            mutate(record['analysis']['sources'][0])
            with self.assertRaises(ValueError):
                normalize_analysis('NASDAQ:NVDA', record)

    def test_unsafe_source_links_are_rejected(self):
        for url in ['javascript:alert(1)', 'http://example.com', 'https://user:pw@example.com/x']:
            record = full_record()
            record['analysis']['sources'][0]['url'] = url
            with self.assertRaises(ValueError):
                normalize_analysis('NASDAQ:NVDA', record)

    def test_gap_must_say_what_is_missing_and_which_conclusion(self):
        self.assertIn('12-08', normalize_analysis('NASDAQ:MSFT', gap_record())['gap']['affects'])
        for key in ('missing', 'affects', 'attempted'):
            record = gap_record()
            record['gap'].pop(key)
            with self.assertRaises(ValueError):
                normalize_analysis('NASDAQ:MSFT', record)

    def test_no_new_event_is_valid_only_with_checked_primary_sources(self):
        record = {'status': 'CHECKED', 'checked_at': AGO(1), 'risk_note': '窗口內無新公告',
                  'analysis': {'no_new_event': True, 'headline': '查核窗口內沒有新公司公告',
                               'what_happened': '12-05 至 12-09 公司 IR 及 SEC 沒有新文件。',
                               'next_watch': '下次財報日期公布後核對。', 'sources': []}}
        with self.assertRaises(ValueError):
            normalize_analysis('NASDAQ:AAPL', record)
        record['analysis']['sources'] = [{'name': 'SEC EDGAR', 'url': 'https://www.sec.gov/cgi-bin/browse-edgar',
                                          'kind': 'sec_filing', 'access': 'index'}]
        result = normalize_analysis('NASDAQ:AAPL', record)
        self.assertEqual(result['direction'], 'UNCLEAR')
        self.assertIn('不等於沒有風險', result['why_it_matters'])

    def test_legacy_daily_research_format_is_accepted(self):
        record = full_record()
        a = record['analysis']
        a['event_summary'], a['interpretation'] = a.pop('what_happened'), a.pop('why_it_matters')
        a['event_date'] = '2026-12-04（推遲消息）；CEO 2026-12-10 出席聽證'
        a.pop('event_at'); a.pop('direction')
        result = normalize_analysis('NASDAQ:NVDA', record)
        self.assertEqual(result['direction'], 'UNCLEAR')
        self.assertIn('聽證', result['event_note'])


class NewsBatchTests(unittest.TestCase):
    def setUp(self):
        self.symbols = [f'NASDAQ:T{i}' for i in range(10)]
        self.batch = {'batch_id': 'a' * 20, 'source_scan_id': 'scan-1', 'symbols': self.symbols,
                      'scan_as_of': AGO(3), 'quote_dates': ['2026-12-08']}
        self.coverage = {'schema': 'news-coverage-v1', 'batch_id': 'a' * 20, 'source_scan_id': 'scan-1',
                         'records': {s: full_record() if i < 5 else gap_record() for i, s in enumerate(self.symbols)}}

    def test_same_batch_saves_normalized_analysis_and_gaps(self):
        records = validate_news(self.batch, self.coverage)
        self.assertEqual(records['NASDAQ:T0']['analysis']['schema'], 'news-analysis-v2')
        self.assertIn('missing', records['NASDAQ:T9']['gap'])
        with self.assertRaises(ValueError):
            validate_news(self.batch, self.coverage, complete=True)

    def test_cross_batch_and_placeholder_ids_are_rejected(self):
        for mutate in [lambda c: c.update(source_scan_id='scan-0'),
                       lambda c: c.update(batch_id='__BATCH_ID__'),
                       lambda c: c.update(source_scan_id='__SCAN_ID__')]:
            bad = deepcopy(self.coverage)
            mutate(bad)
            with self.assertRaises(ValueError):
                validate_news(self.batch, bad)
        with self.assertRaisesRegex(ValueError, 'template'):
            validate_coverage(self.batch, {**self.coverage, 'batch_id': '__BATCH_ID__'})

    def test_one_bad_stock_names_the_stock(self):
        self.coverage['records']['NASDAQ:T3']['analysis'].pop('next_watch')
        with self.assertRaisesRegex(ValueError, 'NASDAQ:T3'):
            validate_news(self.batch, self.coverage)

    def test_template_is_bound_to_active_batch(self):
        t = template(self.batch)
        self.assertEqual((t['batch_id'], t['source_scan_id']), ('a' * 20, 'scan-1'))
        self.assertEqual(list(t['records']), self.symbols)
        problems = check_records(t)
        self.assertEqual(set(problems), set(self.symbols))  # empty template cannot pass as research

    def test_check_records_flags_placeholders_without_local_pipeline(self):
        problems = check_records({**self.coverage, 'batch_id': '__BATCH_ID__'})
        self.assertEqual(list(problems), ['_batch'])

    def test_pending_note_is_specific_not_vague(self):
        note = pending_note('NASDAQ:NVDA', 'a' * 20, '2026-12-09T14:23:29+00:00')
        self.assertIn('NASDAQ:NVDA', note)
        self.assertIn('不能排除重大風險', note)
        self.assertFalse(any(word in note for word in VAGUE))


class NewsReadoutTests(unittest.TestCase):
    def test_readout_shows_analysis_sorted_primary_sources_first(self):
        record = validate_news({'batch_id': 'b' * 20, 'source_scan_id': 's', 'symbols': ['NASDAQ:NVDA']},
                               {'schema': 'news-coverage-v1', 'batch_id': 'b' * 20, 'source_scan_id': 's',
                                'records': {'NASDAQ:NVDA': full_record()}})['NASDAQ:NVDA']
        view = build_readout({}, {}, record, {})['news']
        self.assertEqual(view['sources'][0]['kind'], 'sec_filing')
        self.assertIn('可能偏負面', view['direction_label'])
        self.assertIn('10-Q', view['next_watch'])
        self.assertEqual(view['event_date'], '2026-12-04')

    def test_gap_and_pending_explain_missing_and_impact(self):
        readout = build_readout({}, {}, gap_record(), {})
        self.assertIn('12-08', readout['news']['interpretation'])
        self.assertTrue(any('新聞缺口' in t for t in readout['limitations']))
        pending = news_view({'status': 'PENDING', 'risk_note': pending_note('NASDAQ:MU', 'c' * 20, AGO(2))})
        text = json.dumps(pending, ensure_ascii=False)
        self.assertFalse(any(word in text for word in ('待查核', '待取得', 'None')))
        self.assertEqual(pending['headline'], '本批新聞研究未交回')

    def test_readout_never_authorizes_orders(self):
        self.assertFalse(build_readout({}, {}, full_record(), {})['order_authorized'])


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class NewsDashboardRenderTests(unittest.TestCase):
    def render(self, view):
        source = (ROOT / 'sites/pixel-ai-office/dist/pipeline-bridge.js').read_text(encoding='utf-8')
        start, end = source.index('function newsSafeLinks'), source.index('function batchNewsView')
        script = ("const escapeHTML=s=>String(s).replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));"
                  + source[start:end] + f'process.stdout.write(newsAnalysisHTML({json.dumps(view)}));')
        return subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout

    def test_dashboard_renders_four_questions_and_escapes_text(self):
        view = news_view(full_record())
        view['headline'] = '<img src=x onerror=alert(1)>'
        view['sources'].append({'name': 'bad', 'url': 'javascript:alert(1)'})
        html = self.render(view)
        for label in ('發生甚麼', '為何影響公司', '可能影響方向', '何時值得追蹤', '發布', '取得'):
            self.assertIn(label, html)
        self.assertNotIn('<img', html)
        self.assertNotIn('javascript:', html)

    def test_dashboard_gap_is_specific(self):
        html = self.render(news_view(gap_record()))
        self.assertIn('缺甚麼', html)
        self.assertIn('影響哪個結論', html)
        self.assertNotIn('待查核', html)


if __name__ == '__main__':
    unittest.main()
