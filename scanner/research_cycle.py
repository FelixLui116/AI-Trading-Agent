"""Fixed research batches. Attempt completion is independent of data/entry gates."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import html
import json
from pathlib import Path


@contextmanager
def batch_lock():
    from scanner import office_pipeline as p
    import msvcrt
    p.STATE.mkdir(exist_ok=True)
    with (p.STATE / 'pipeline.lock').open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def same_batch(stage, scanner):
    return bool(stage and stage.get('order_authorized') is False
                and stage.get('source_scan_id') == scanner['scan_id']
                and stage.get('research_scope_sha256') == scanner['research_scope_sha256'])


def role_progress(role, stage, scanner):
    symbols = scanner['news_symbols']
    records = stage.get('records', {}) if same_batch(stage, scanner) else {}
    attempted = gaps = 0
    for symbol in symbols:
        record = records.get(symbol, {})
        status = record.get('review', {}).get('status') if role == 'chart' else record.get('status')
        if status in (('WAIT', 'REVIEWED') if role == 'chart' else ('CHECKED', 'GAP')):
            attempted += 1
            gaps += status in ('WAIT', 'GAP')
    return {'attempted': attempted, 'pending': len(symbols)-attempted, 'gaps': gaps,
            'status': 'PENDING' if not attempted else 'IN_PROGRESS' if attempted < len(symbols)
            else 'DONE_WITH_GAPS' if gaps else 'DONE'}


def manager_rows(scanner, chart, news, sentiment):
    rows = []
    for rank, symbol in enumerate(scanner['news_symbols'], 1):
        c = (chart or {}).get('records', {}).get(symbol, {}) if same_batch(chart, scanner) else {}
        n = (news or {}).get('records', {}).get(symbol, {}) if same_batch(news, scanner) else {}
        s = (sentiment or {}).get('records', {}).get(symbol, {}) if same_batch(sentiment, scanner) else {}
        draft = c.get('analysis_draft', {})
        gaps = []
        if c.get('review', {}).get('status') != 'REVIEWED':
            gaps.append('完整圖表指標未通過；缺線或暖機條件另列')
        local_available = draft.get('status') in ('AVAILABLE', 'STALE')
        if not local_available:
            gaps.append('局部結構仍待資料')
        if n.get('status') != 'CHECKED':
            gaps.append('新聞覆蓋不足' if n.get('status') == 'GAP' else '新聞尚未交回')
        if s.get('status') != 'CHECKED':
            gaps.append('社群覆蓋不足' if s.get('status') == 'GAP' else '社群尚未交回')
        row = {'rank': rank, 'symbol': symbol,
               'chart_status': c.get('review', {}).get('status', 'PENDING'),
               'bar_end': c.get('quality', {}).get('latest_complete_bar_end'),
               'structure_status': draft.get('status', 'PENDING'),
               'trend': draft.get('trend') if local_available else None,
               'support': (draft.get('supports') or [{}])[0].get('price') if local_available else None,
               'resistance': (draft.get('resistances') or [{}])[0].get('price') if local_available else None,
               'news_status': n.get('status', 'PENDING'), 'news_checked_at': n.get('checked_at'),
               'news_note': n.get('risk_note', '尚未交回本批新聞研究'),
               'sentiment_status': s.get('status', 'PENDING'), 'sentiment_checked_at': s.get('checked_at'),
               'sentiment_note': s.get('risk_note', '尚未交回本批社群研究'),
               'sentiment': 'UNKNOWN', 'verified_samples': s.get('verified_sample_count', 0),
               'gaps': gaps, 'next_check': '補齊已列來源與時間；由你確認任何交易規則，研究結果不批准交易',
               'order_authorized': False}
        from scanner.research_readout import build_readout
        quote = next((q for q in scanner.get('chart_queue', []) if q['symbol'] == symbol), {})
        row['research'] = build_readout(quote, c, n, s)
        row['news_note'] = row['research']['news']['fact']
        row['sentiment_note'] = row['research']['social']['summary']
        row['gaps'] = row['research']['limitations']
        row['next_check'] = row['research']['next_watch']
        rows.append(row)
    return rows


def portfolio_stage(scanner, chart, news, sentiment, account=None):
    """小盾及最終決策員：同批十股；沒有已授權進場條件時不產生候選。"""
    from trading_team.portfolio_risk import load_rules, mark_cash_only, run_portfolio
    batch = {'batch_id': news['batch_id'] if same_batch(news, scanner) else None,
             'source_scan_id': scanner['scan_id'], 'research_scope_sha256': scanner['research_scope_sha256'],
             'symbols': scanner['news_symbols'], 'as_of': scanner.get('captured_at')}
    records = (chart or {}).get('records', {}) if same_batch(chart, scanner) else {}
    candidates = [{**r['trade_candidate'],
                   'batch_id': batch['batch_id'] if r['trade_candidate'].get('source_scan_id') == scanner['scan_id'] else None,
                   'research_scope_sha256': scanner['research_scope_sha256']}
                  for r in records.values() if r.get('trade_candidate')
                  and r.get('review', {}).get('status') == 'REVIEWED']
    return run_portfolio(load_rules(), batch, mark_cash_only(account, batch['as_of']),
                         {'chart': chart, 'news': news, 'sentiment': sentiment}, candidates)


def build_workflow(scanner, chart, news, sentiment, previous=None, pending=None, now=None, account=None):
    from scanner.office_pipeline import SCHEMA
    now = now or datetime.now(timezone.utc).isoformat()
    previous = previous or {}
    progress = {role: role_progress(role, stage, scanner) for role, stage in
                [('chart', chart), ('news', news), ('sentiment', sentiment)]}
    done = all(p['pending'] == 0 for p in progress.values())
    gaps = any(p['gaps'] for p in progress.values())
    status = 'DONE_WITH_GAPS' if done and gaps else 'DONE' if done else 'IN_PROGRESS'
    cycle_id = news['batch_id'] if same_batch(news, scanner) else scanner['scan_id']
    same = previous.get('cycle_id') == cycle_id
    portfolio = portfolio_stage(scanner, chart, news, sentiment, account)
    rows = manager_rows(scanner, chart, news, sentiment)
    for row in rows:
        row['risk'] = portfolio['risk']['records'][row['symbol']]
        row['final'] = portfolio['final']['records'][row['symbol']]
    result = {'schema': SCHEMA, 'stage': 'workflow', 'updated_at': now,
              'policy_sha256': scanner['policy_sha256'], 'source_scan_id': scanner['scan_id'],
              'research_scope_sha256': scanner['research_scope_sha256'], 'cycle_id': cycle_id,
              'symbols': scanner['news_symbols'], 'started_at': previous.get('started_at', now) if same else now,
              'status': status, 'roles': progress,
              'pending_scan': {k: pending[k] for k in ('scan_id', 'captured_at', 'quote_dates')} if pending else None,
              'manager': {'status': 'READY_WITH_GAPS' if done and gaps else 'READY' if done else 'WAITING_FOR_RESEARCH',
                          'rows': rows,
                          'note': '十股研究摘要、缺口及待確認事項；研究已交回不等於資料合格或交易批准。'},
              'portfolio': {'rule_version': portfolio['risk']['rule_version'],
                            'account_status': portfolio['risk']['account_status'],
                            'summary': portfolio['risk']['summary'],
                            'correlation': portfolio['risk']['correlation'],
                            'rejected_inputs': portfolio['risk']['rejected_inputs']},
              'order_authorized': False}
    if same and previous.get('completed_at'):
        result['completed_at'] = previous['completed_at']
    elif done:
        result['completed_at'] = now
    if previous.get('latest_completed'):
        result['latest_completed'] = previous['latest_completed']
    return result


def new_sentiment(scanner, batch_id):
    from scanner import office_pipeline as p
    prior = p.read_stage('sentiment') or {}
    return {'schema': p.SCHEMA, 'stage': 'sentiment', 'updated_at': p.now_text(),
            'policy_sha256': scanner['policy_sha256'], 'source_scan_id': scanner['scan_id'],
            'research_scope_sha256': scanner['research_scope_sha256'], 'batch_id': batch_id,
            'symbols': scanner['news_symbols'], 'status': 'PENDING',
            'records': {symbol: {'status': 'PENDING', 'sources': [], 'sentiment': 'UNKNOWN',
                                'risk_note': '本批社群尚未查核，不等於中性',
                                'previous_evidence': {k:v for k,v in prior.get('records', {}).get(symbol,{}).items()
                                                      if k != 'previous_evidence'}}
                        for symbol in scanner['news_symbols']}, 'order_authorized': False}


def render_manager(workflow):
    E = lambda v: html.escape(str(v if v is not None else '未知'))
    labels = {'UP': '上行', 'DOWN': '下行', 'MIXED': '方向混合'}
    body = ''.join('<tr>' + ''.join('<td>'+E(v)+'</td>' for v in
                   [r['rank'], r['symbol'], labels.get(r['trend'], '未知'), r['bar_end'],
                    r['support'], r['resistance'], r['news_note'], r['sentiment_note'],
                    '；'.join(r['gaps']) or '本輪未列缺口', r['next_check']])+'</tr>'
                   for r in workflow['manager']['rows'])
    return ('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>主管｜十股研究交接</title><style>body{font:16px/1.7 system-ui;background:#f3f6f3;color:#263d32;max-width:1500px;margin:32px auto;padding:20px}table{border-collapse:collapse;min-width:1300px}td,th{padding:14px;text-align:left;border-bottom:1px solid #ccd8ce;vertical-align:top}th{background:#e5eee7}.wrap{overflow:auto}a{color:#315d46}</style>'
            '<h1>主管｜十股研究摘要、缺口及待確認事項</h1><p>批次 '+E(workflow['cycle_id'])+'；狀態 '+E(workflow['status'])
            +'；彙整 '+E(workflow['updated_at'])+'（倫敦 GMT/BST 請依日期顯示）。</p><p>各股保留實際資料時間。這是研究交接，不是交易批准。</p><div class="wrap"><table><thead><tr>'
            +''.join('<th>'+h+'</th>' for h in ['排名','股票','局部趨勢','圖表截止','支撐參考','壓力參考','新聞','社群','缺口','待確認事項'])
            +'</tr></thead><tbody>'+body+'</tbody></table></div></html>')


def refresh_workflow():
    from scanner import office_pipeline as p
    scanner = p.read_stage('scanner')
    if not scanner:
        return None
    news = p.read_stage('news')
    if not same_batch(news, scanner):
        return None
    social = p.read_stage('sentiment')
    if not same_batch(social, scanner):
        social = new_sentiment(scanner, news['batch_id'])
        p.write_atomic(p.stage_file('sentiment'), social)
    previous = p.read_stage('workflow') or {}
    pending = p.read_stage('pending-scanner')
    if pending and pending['scan_id'] == scanner['scan_id']:
        pending = None
    account_path = p.STATE / 'sim-account.json'
    account = p.load(account_path) if account_path.exists() else None
    workflow = build_workflow(scanner, p.read_stage('chart'), news, social, previous, pending, account=account)
    if previous.get('cycle_id') != workflow['cycle_id'] and previous.get('completed_at'):
        workflow['latest_completed'] = {k: previous[k] for k in
                                      ('cycle_id', 'completed_at', 'source_scan_id', 'symbols', 'manager')}
    p.write_atomic(p.stage_file('workflow'), workflow)
    if workflow.get('completed_at'):
        archive = p.ROOT / 'reports/research-cycles' / (workflow['cycle_id']+'.json')
        if not archive.exists():
            p.write_atomic(archive, {k: v for k, v in workflow.items() if k != 'latest_completed'})
            archive.with_suffix('.html').write_text(render_manager(workflow), encoding='utf-8')
    return workflow


def accept_scan(incoming):
    """Store the latest next batch; never replace an unfinished active batch."""
    from scanner import office_pipeline as p
    current = p.read_stage('scanner')
    from trading_team.agents import timestamp
    if current and timestamp(incoming['captured_at']) < timestamp(current['captured_at']):
        return current, False
    workflow = refresh_workflow() if current else None
    if current and workflow and workflow['status'] == 'IN_PROGRESS':
        if incoming['scan_id'] != current['scan_id']:
            previous_pending = p.read_stage('pending-scanner')
            if not previous_pending or timestamp(incoming['captured_at']) >= timestamp(previous_pending['captured_at']):
                p.write_atomic(p.stage_file('pending-scanner'), incoming)
        refresh_workflow()
        return current, False
    if current and incoming['scan_id'] == current['scan_id']:
        return current, False
    p.write_atomic(p.stage_file('scanner'), incoming)
    from scanner.news_handoff import queue_scanner
    queue_scanner(incoming)
    refresh_workflow()
    return incoming, True


def social_pending():
    from scanner import office_pipeline as p
    w = refresh_workflow()
    if not w or w['roles']['sentiment']['pending'] == 0:
        return []
    scanner = p.read_stage('scanner')
    return [{'batch_id': w['cycle_id'], 'source_scan_id': w['source_scan_id'],
             'research_scope_sha256': w['research_scope_sha256'], 'symbols': w['symbols'],
             'quote_dates': scanner['quote_dates'], 'scan_as_of': scanner['captured_at']}]


def save_social(coverage, report):
    from scanner import office_pipeline as p
    from scanner.news_handoff import validate_coverage
    scanner, current = p.read_stage('scanner'), p.read_stage('sentiment')
    if not current or coverage.get('batch_id') != current['batch_id'] or not same_batch(current, scanner):
        raise ValueError('Social coverage belongs to a different active batch')
    if coverage.get('schema') != 'sentiment-coverage-v1':
        raise ValueError('Expected sentiment-coverage-v1')
    records = validate_coverage({'batch_id': current['batch_id'], 'source_scan_id': scanner['scan_id'],
                                 'symbols': scanner['news_symbols']}, {**coverage, 'schema': 'news-coverage-v1'})
    from trading_team.agents import timestamp
    for record in records.values():
        selected = record.get('sample_count')
        verified = record.get('verified_sample_count')
        if type(selected) is not int or type(verified) is not int or not 0 <= verified <= selected:
            raise ValueError('Invalid sample counts')
        if record.get('sentiment') != 'UNKNOWN' or record.get('buzz_change') is not None:
            raise ValueError('First-phase social handoff only accepts unknown aggregate sentiment/buzz')
        evidence = record.get('evidence', [])
        if len(evidence) != selected:
            raise ValueError('Sample count must match deduplicated evidence records')
        if len({e.get('id') for e in evidence}) != selected or any(not e.get('id') for e in evidence):
            raise ValueError('Social evidence IDs must be unique')
        start, end = timestamp(record['window_start']), timestamp(record['window_end'])
        if start >= end or end > timestamp(record['checked_at']):
            raise ValueError('Invalid social observation window')
        actual = sum(bool(e.get('strict_window_verified')) for e in evidence)
        if actual != verified or not verified and record['status'] == 'CHECKED':
            raise ValueError('Unverified publication times cannot become checked samples')
        for e in evidence:
            from urllib.parse import urlparse
            parsed = urlparse(e.get('url',''))
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('Social evidence must link to an HTTPS source')
            if type(e.get('strict_window_verified')) is not bool:
                raise ValueError('Explicit publication-time verification flag required')
            if e.get('strict_window_verified') and not start <= timestamp(e['published_at']) <= end:
                raise ValueError('Verified social evidence outside observation window')
    current.update(updated_at=p.now_text(), records=records,
                   status='CHECKED' if all(r['status']=='CHECKED' for r in records.values()) else 'PARTIAL',
                   report_text=report.read_text(encoding='utf-8')[:100000],
                   report_href='../../../reports/'+report.name)
    p.write_atomic(p.stage_file('sentiment'), current)
    p.publish_local()
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['refresh', 'social-pending', 'save-social'])
    parser.add_argument('--coverage', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    from scanner import office_pipeline as p
    with batch_lock():
        if args.action == 'save-social':
            if not args.report or not args.coverage:
                parser.error('Saved report and coverage required')
            for path, suffix in [(args.report, '.md'), (args.coverage, '.json')]:
                if path.resolve().parent != p.ROOT/'reports' or path.suffix != suffix or not path.is_file():
                    parser.error('Use existing evidence/report directly in reports/')
            save_social(p.load(args.coverage), args.report)
        elif args.action == 'social-pending':
            print(json.dumps(social_pending()))
            return
        else:
            p.publish_local()
        w = p.read_stage('workflow')
        print(json.dumps({'status': w['status'], 'cycle_id': w['cycle_id'], 'roles': w['roles'],
                          'order_authorized': False}))


if __name__ == '__main__':
    main()
