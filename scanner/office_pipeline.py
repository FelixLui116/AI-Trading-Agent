"""Scheduled read-only scanner -> chart handoff -> Dashboard snapshots.

Local snapshots work with file://; a separate authenticated uploader delivers
the same stage snapshots to the private hosted Site without redeploying it.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

from trading_team.agents import ChartAnalyst, OpportunityScanner, digest, timestamp, validate_snapshot
from trading_team.tradingview import ROOT, calendar_for, load, normalize_capture
from trading_team.chart_structure import analyze_structure
from scanner import stock_monitor_worker as source

STATE = ROOT / 'reports/office-pipeline'
SCHEMA = 'office-pipeline-v1'
STAGES = ('scanner', 'chart', 'news', 'sentiment', 'workflow')
METHOD = ROOT / 'spec/chart-observation-v1.json'
HANDOFF = ROOT / 'spec/research-handoff-v1.json'


def now_text():
    return datetime.now(timezone.utc).isoformat()


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def scanner_snapshot(report, report_path):
    if (report.get('schema') != 'stock-monitor-xiaosen-trial-v1'
            or report.get('order_authorized') is not False
            or not report['coverage']['retrieval_completed']
            or len(report['active50']) != 50):
        raise ValueError('Only a completed read-only source screen may replace the saved scanner stage')
    if report['policy_sha256'] != digest(load(ROOT / 'scanner/policy-v1.json')):
        raise ValueError('Scanner policy differs from current fixed policy')
    all_rows = report['all_eligible_quotes']
    if len({r['symbol'] for r in all_rows}) != len(all_rows):
        raise ValueError('Duplicate eligible common stock')
    def compact(row):
        return {k: row[k] for k in ('symbol', 'yahoo_symbol', 'description', 'exchange', 'close',
                'volume', 'value', 'change', 'daily_relative_volume_proxy', 'daily_volume_alert',
                'daily_price_move_alert', 'quote_time', 'quote_date')}
    active = [compact(row) for row in report['active50']]
    if [r['value'] for r in active] != sorted((r['value'] for r in active), reverse=True):
        raise ValueError('Turnover ranking must be descending')
    handoff = load(HANDOFF)
    if handoff['limit'] != 10 or handoff['always_include_mu'] or handoff['ranking'] != 'estimated_turnover_descending':
        raise ValueError('Unsupported user-approved handoff configuration')
    observations = [compact(row) for row in report['observations']]
    by_symbol = {row['symbol']: compact(row) for row in all_rows}
    # Keep both full discovery lists; only turnover ranks 1-10 are assigned.
    queue_symbols = [r['symbol'] for r in active[:handoff['limit']]]
    scope_sha = digest({'configuration': handoff, 'symbols': queue_symbols})
    raw_path = ROOT / report['raw_directory']
    if not raw_path.resolve().is_relative_to(ROOT / 'data/raw'):
        raise ValueError('Raw source path outside capture directory')
    return {'schema': SCHEMA, 'stage': 'scanner', 'updated_at': now_text(),
            'scan_id': report_path.stem, 'captured_at': report['capture_end'],
            'provider': report['provider'], 'policy_sha256': report['policy_sha256'],
            'quote_dates': sorted({r['quote_date'] for r in all_rows}),
            'counts': {**report['counts'], 'chart_queue': len(queue_symbols),
                       'outside_top50_anomalies': sum(r['symbol'] not in {x['symbol'] for x in active}
                                                    for r in observations)},
            'coverage': {'retrieval_completed': True, 'raw_pages': len(report['coverage']['pages']),
                         'atomic_snapshot': False, 'rejections': report['coverage']['rejections'],
                         'directory_missing_count': len(report['coverage']['directory_symbols_not_in_quotes'])},
            'active50': active, 'anomalies': observations,
            'chart_queue': [by_symbol[s] for s in queue_symbols],
            'news_symbols': queue_symbols,
            'handoff_version': handoff['version'], 'handoff_policy_sha256': digest(handoff),
            'research_scope_sha256': scope_sha,
            'raw_directory': report['raw_directory'], 'local_report': str(report_path.relative_to(ROOT)),
            'order_authorized': False,
            'notes': ['成交額榜：普通股價格 × 回報成交股數估算；排除 ETF、外匯、OTC。',
                      '量價異動榜獨立從本輪全部有效普通股篩選；日量比是供應商 10 日均量代理。',
                      '成交額榜前 10 交阿圖及阿聞；共用同批名單，MU 不額外加入。其餘股票只保留在雙榜。',
                      '分批行情非同一瞬間快照；未匹配名錄及無效行情另列，不能保證每隻上市股票都有資料。']}


def stage_file(stage):
    return STATE / f'{stage}.json'


def read_stage(stage):
    path = stage_file(stage)
    return load(path) if path.exists() else None


def publish_local():
    from scanner.research_cycle import refresh_workflow
    refresh_workflow()
    payload = {'schema': SCHEMA, 'generated_at': now_text(), 'order_authorized': False,
               **{stage: read_stage(stage) for stage in STAGES}}
    script = 'window.OFFICE_PIPELINE = ' + json.dumps(payload, ensure_ascii=True, allow_nan=False).replace('<', '\\u003c') + ';\n'
    for folder in ('pixel-ai-office', 'pixel-ai-office-site'):
        destination = ROOT / 'sites' / folder / 'dist/office-pipeline-data.js'
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix('.tmp')
        temporary.write_text(script, encoding='utf-8')
        temporary.replace(destination)
    write_atomic(STATE / 'outbox.json', payload)
    return payload


def scan(report_path=None):
    if report_path is None:
        code = source.run(scan_only=True)
        if code:
            raise ValueError('New market screen incomplete; previous Dashboard results retained')
        report_path = Path(load(ROOT / 'tools/stock-monitor/latest-trial.json')['report'])
    report_path = report_path.resolve()
    if not report_path.is_relative_to(ROOT / 'reports'):
        raise ValueError('Use a report inside reports')
    report = load(report_path)
    snapshot = scanner_snapshot(report, report_path)
    from scanner.research_cycle import accept_scan
    active, accepted = accept_scan(snapshot)
    publish_local()
    return {**active, 'incoming_scan_id': snapshot['scan_id'], 'accepted_new_batch': accepted}


def chart_record(capture, row, result, policy, calendar, source_scan_id):
    snapshot, quality = normalize_capture(capture, calendar, expected_symbol=row['symbol'])
    data = {'symbol': row['symbol'], 'source_scan_id': source_scan_id,
            'updated_at': now_text(), 'review': result, 'quality': quality,
            'bars': [{'end': b['end'], 'close': b['close']} for b in snapshot['bars'][-60:]],
            'metrics': result.get('metrics'), 'chart_analysis': {'status': 'WAIT', 'reasons': result.get('reasons', [])},
            'order_authorized': False}
    data['analysis_draft'] = analyze_structure(snapshot, load(METHOD))
    if capture.get('split_handling'):
        data['split_handling'] = capture['split_handling']
    # Existing entry/exit rules are scoped to MU. Other stocks get observation
    # metrics/structure only, never borrowed MU trade levels or new trade rules.
    if result['status'] == 'REVIEWED':
        data['chart_analysis'] = {'status': 'OBSERVATION', 'checks': result['momentum_checks'],
                                  'reasons': ['OBSERVATION_ONLY_NO_SYMBOL_TRADE_RULES']}
        if row['symbol'] == 'NASDAQ:MU':
            rules = load(ROOT / 'rules/draft-v0.3.json')
            errors = validate_snapshot(snapshot, rules)
            scan_result = OpportunityScanner().run(snapshot, rules, errors)
            data['chart_analysis'] = ChartAnalyst().run(snapshot, rules, scan_result)
        data.update(ten_stock_entry(snapshot, row['symbol'], source_scan_id))
    return data


def ten_stock_entry(snapshot, symbol, source_scan_id):
    """Owner-approved MU entry conditions applied per stock; output is a candidate for 小盾, never an order."""
    from trading_team.portfolio_risk import entry_rules_for, load_rules
    rules = entry_rules_for(symbol, load_rules())
    if rules is None:
        return {'entry_check': {'status': 'WAIT', 'reasons': ['ENTRY_RULES_NOT_DEFINED_FOR_MULTI_STOCK']}}
    errors = validate_snapshot(snapshot, rules)
    result = ChartAnalyst().run(snapshot, rules, OpportunityScanner().run(snapshot, rules, errors))
    out = {'entry_check': {**result, 'rule_version': rules['rule_version'], 'data_errors': errors}}
    if result['status'] == 'CANDIDATE':
        out['trade_candidate'] = {'symbol': symbol, 'source_scan_id': source_scan_id,
                                  'direction': result['direction'], 'reference_price': result['reference_price'],
                                  'signal_bar_end': snapshot['bars'][-1]['end'],
                                  'rule_version': rules['rule_version'], 'order_authorized': False}
    return out


def choose_chart_batch(queue, history, cursor, policy_sha, now, expected_hour, budget=6, method_version=None):
    """Rotate fairly; valid unchanged bars and recent source gaps do not refetch."""
    selected, visited = [], 0
    while visited < len(queue) and len(selected) < budget:
        row = queue[(cursor + visited) % len(queue)]
        visited += 1
        prior = history.get(row['symbol'])
        if prior and prior.get('policy_sha256') == policy_sha:
            check = prior['review']
            draft = prior.get('analysis_draft', {})
            needs_structure = method_version is not None and (
                draft.get('version') != method_version or
                draft.get('status') in ('AVAILABLE','STALE') and draft.get('bar_end')
                and timestamp(draft['bar_end']) < expected_hour)
            if needs_structure:
                selected.append(row)
                continue
            if check['status'] == 'REVIEWED' and check.get('latest_complete_bar_end') == expected_hour.isoformat():
                continue
            if check['status'] == 'WAIT' and now - timestamp(prior['updated_at']) < timedelta(hours=6):
                continue
        selected.append(row)
    return selected, (cursor + visited) % len(queue) if queue else 0


def capture_for_record(row, record):
    expected_hash = record.get('quality', {}).get('capture_sha256')
    if not expected_hash:
        return None, None
    candidates = list((ROOT / 'data/raw').rglob(f"*history-{row['yahoo_symbol']}*.json"))
    if record.get('capture_path'):
        candidates.insert(0, ROOT / record['capture_path'])
    for path in dict.fromkeys(candidates):
        if not path.resolve().is_relative_to(ROOT / 'data/raw') or not path.is_file():
            continue
        capture = load(path)
        if digest(capture) == expected_hash and capture.get('request',{}).get('symbol') == row['symbol']:
            return capture, path
    return None, None


def enrich_existing(scanner, records, calendar):
    method = load(METHOD)
    for row in scanner['chart_queue']:
        record = records.get(row['symbol'])
        if not record or record.get('analysis_draft',{}).get('method_sha256') == digest(method):
            continue
        capture, path = capture_for_record(row,record)
        if capture:
            snapshot, _ = normalize_capture(capture,calendar,expected_symbol=row['symbol'])
            record['analysis_draft'] = analyze_structure(snapshot,method)
            record['capture_path'] = str(path.relative_to(ROOT))
        else:
            record['analysis_draft'] = {'version':method['version'],'method_sha256':digest(method),
                                        'status':'WAIT','reasons':['VERIFIABLE_CAPTURE_NOT_AVAILABLE'],
                                        'order_authorized':False}


def structure_counts(stage):
    expected = timestamp(stage['expected_bar_end'])
    for record in stage['records'].values():
        draft = record.get('analysis_draft',{})
        # Only an older window is stale. A capture may legitimately contain a
        # completed hour newer than the 15-minute-delayed expectation.
        if draft.get('status') == 'AVAILABLE' and timestamp(draft['bar_end']) < expected:
            draft['status'] = 'STALE'
        elif draft.get('status') == 'STALE' and draft.get('bar_end') and timestamp(draft['bar_end']) >= expected:
            draft['status'] = 'AVAILABLE'
    available = sum(r.get('analysis_draft',{}).get('status') == 'AVAILABLE' for r in stage['records'].values())
    stage['analysis_counts'] = {'structure_available':available,
                               'structure_waiting':len(stage['records'])-available,
                               'structure_pending':stage['queue_total']-len(stage['records'])}
    stage['analysis_method_version'] = load(METHOD)['version']
    return stage


def structures():
    scanner, stage = read_stage('scanner'), read_stage('chart')
    if not scanner or not stage or stage['source_scan_id'] != scanner['scan_id']:
        raise ValueError('Matching scanner/chart handoff required for structure analysis')
    calendar = calendar_for(datetime.now(timezone.utc))
    enrich_existing(scanner,stage['records'],calendar)
    structure_counts(stage)
    stage['updated_at'] = now_text()
    write_atomic(stage_file('chart'),stage)
    publish_local()
    return stage


def chart(only_symbols=None):
    scanner = read_stage('scanner')
    if not scanner:
        raise ValueError('No completed scanner handoff; run scanner stage first')
    policy = load(ROOT / 'scanner/policy-v1.json')
    if scanner['policy_sha256'] != digest(policy):
        raise ValueError('Policy changed since scanner handoff')
    calendar = calendar_for(datetime.now(timezone.utc))
    started = datetime.now(timezone.utc)
    _, expected_hour = source.expected_dates(started - timedelta(minutes=15), calendar)
    previous = read_stage('chart') or {}
    history = previous.get('records', {})
    enrich_existing(scanner,history,calendar)
    cursor = previous.get('next_cursor', 0)
    selected, cursor = choose_chart_batch(scanner['chart_queue'], history, cursor,
                                          scanner['policy_sha256'], started, expected_hour,
                                          policy['history_review']['max_symbols_per_run'],load(METHOD)['version'])
    if only_symbols is not None:
        if len(only_symbols) > policy['history_review']['max_symbols_per_run']:
            raise ValueError('Chart request exceeds fixed per-request budget')
        selected = [r for r in scanner['chart_queue'] if r['symbol'] in only_symbols]
        if len(selected) != len(only_symbols):
            raise ValueError('Chart request outside active batch')
        if selected:
            cursor = (next(i for i,r in enumerate(scanner['chart_queue']) if r['symbol']==selected[-1]['symbol'])+1)%len(scanner['chart_queue'])
    cache = ROOT / 'tools/stock-monitor/market-cache'
    source.configure_transport(cache)
    module, _ = source.upstream()
    module.yf.set_tz_cache_location(str(cache))
    raw_dir = ROOT / 'data/raw' / ('chart-handoff-' + started.strftime('%Y%m%d-%H%M%S-%f'))
    raw_dir.mkdir()
    # Reuse saved source captures once; their original receipt times stay intact.
    captured_dir = ROOT / scanner['raw_directory']
    reused = 0
    for row in selected:
        symbol = row['symbol']
        try:
            captured = sorted(captured_dir.glob(f"*-history-{row['yahoo_symbol']}.json"))
            capture = load(captured[-1]) if captured else None
            cached_ends = []
            if capture:
                _, quality = normalize_capture(capture, calendar, expected_symbol=symbol)
                cached_ends = [quality['latest_complete_bar_end']]
            if capture and cached_ends[0] == expected_hour.isoformat():
                reused += 1
                capture_path = captured[-1]
                result = source.review(capture, policy, calendar, started - timedelta(minutes=15))
            else:
                capture = source.history_capture(module.yf, row, raw_dir, raw_dir.name, calendar)
                capture_path = raw_dir / f"{raw_dir.name}-history-{row['yahoo_symbol']}.json"
                result = source.review(capture, policy, calendar,
                                       timestamp(capture['fetched_at']) - timedelta(minutes=15))
            # A prior verified source retry for the same hole may be reused with
            # its own timestamp instead of spending the request budget again.
            prior_row = None
            for trial_path in [ROOT / scanner['local_report']]:
                if trial_path.exists():
                    trial = load(trial_path)
                    prior_row = next((r for r in trial['observations'] if r['symbol'] == symbol), None)
            prior_review = (prior_row or {}).get('hourly_confirmation', {})
            if (prior_review.get('source_gap_checks') and prior_review.get('quality', {}).get('missing_expected_starts')
                    == result.get('quality', {}).get('missing_expected_starts')):
                result = {**result, 'source_gap_checks': prior_review['source_gap_checks'],
                          'gap_check_reused_from': scanner['local_report']}
            else:
                result = source.recheck_gaps(module.yf, capture, result, row, raw_dir, raw_dir.name, policy, calendar)
                recovered_path = raw_dir / f"{raw_dir.name}-history-{row['yahoo_symbol']}-rechecked.json"
                if recovered_path.exists():
                    capture = load(recovered_path)
                    capture_path = recovered_path
            data = chart_record(capture, row, result, policy, calendar, scanner['scan_id'])
            data['capture_path'] = str(capture_path.relative_to(ROOT))
        except Exception as exc:
            data = {'symbol': symbol, 'source_scan_id': scanner['scan_id'], 'updated_at': now_text(),
                    'review': {'status': 'WAIT', 'reasons': ['CHART_SOURCE_UNAVAILABLE'],
                               'detail': f'{type(exc).__name__}: {exc}'},
                    'chart_analysis': {'status': 'WAIT'}, 'bars': [], 'metrics': None,
                    'order_authorized': False}
        data['policy_sha256'] = scanner['policy_sha256']
        history[symbol] = data
        print(json.dumps({'stage': 'chart', 'symbol': symbol, 'status': data['review']['status']}), flush=True)
    current = {row['symbol']: deepcopy(history[row['symbol']]) for row in scanner['chart_queue'] if row['symbol'] in history}
    for record in current.values():
        if record['review']['status'] == 'REVIEWED' and record['review'].get('latest_complete_bar_end') != expected_hour.isoformat():
            record['review'] = {'status': 'WAIT', 'reasons': ['NEW_COMPLETE_HOUR_PENDING'],
                                'previous_bar_end': record['review'].get('latest_complete_bar_end')}
    stage = {'schema': SCHEMA, 'stage': 'chart', 'updated_at': now_text(),
             'source_scan_id': scanner['scan_id'], 'policy_sha256': scanner['policy_sha256'],
             'research_scope_sha256': scanner['research_scope_sha256'],
             'expected_bar_end': expected_hour.isoformat(), 'reviewed_this_run': len(selected),
             'reused_source_captures': reused, 'next_cursor': cursor,
             'queue_total': len(scanner['chart_queue']), 'records': current,
             'counts': {'reviewed': sum(r['review']['status'] == 'REVIEWED' for r in current.values()),
                        'waiting': sum(r['review']['status'] == 'WAIT' for r in current.values()),
                        'pending': len(scanner['chart_queue']) - len(current)},
             'order_authorized': False}
    structure_counts(stage)
    write_atomic(raw_dir / 'chart-result.json', stage)
    write_atomic(stage_file('chart'), stage)
    publish_local()
    return stage


def chart_cycle():
    from scanner.research_cycle import refresh_workflow
    workflow = refresh_workflow()
    if workflow and workflow['roles']['chart']['pending'] == 0:
        publish_local()
        return read_stage('chart')
    scanner, previous = read_stage('scanner'), read_stage('chart') or {}
    if not scanner:
        raise ValueError('No active scanner batch')
    calendar = calendar_for(datetime.now(timezone.utc))
    started = datetime.now(timezone.utc)
    _, expected = source.expected_dates(started-timedelta(minutes=15), calendar)
    history = previous.get('records', {})
    enrich_existing(scanner, history, calendar)
    plan, _ = choose_chart_batch(scanner['chart_queue'], history, previous.get('next_cursor',0),
                                 scanner['policy_sha256'], started, expected, len(scanner['chart_queue']), load(METHOD)['version'])
    budget = load(ROOT/'scanner/policy-v1.json')['history_review']['max_symbols_per_run']
    if not plan:
        return chart([])
    for index in range(0,len(plan),budget):
        result = chart([r['symbol'] for r in plan[index:index+budget]])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['scan', 'chart', 'structure', 'sync', 'handoff'])
    parser.add_argument('--from-report', type=Path)
    args = parser.parse_args()
    STATE.mkdir(exist_ok=True)
    # OS lock is released automatically if the process exits unexpectedly.
    import msvcrt
    with (STATE / 'pipeline.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print(json.dumps({'status': 'BUSY', 'order_authorized': False}))
            return 2
        rules_before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / 'rules').glob('*.json')}
        ledger_before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / 'ledger').glob('*') if p.is_file()}
        try:
            if args.stage == 'handoff':
                previous = read_stage('scanner')
                if not previous:
                    raise ValueError('No completed scanner handoff')
                result = scan(ROOT / previous['local_report'])
            else:
                result = scan(args.from_report) if args.stage == 'scan' else chart_cycle() if args.stage == 'chart' else structures() if args.stage == 'structure' else publish_local()
            print(json.dumps({'status': 'SAVED', 'stage': args.stage,
                              'counts': result.get('counts'), 'order_authorized': False}), flush=True)
            return 0
        except Exception as exc:
            write_atomic(STATE / f'{args.stage}-last-attempt.json',
                         {'status': 'FAILED', 'at': now_text(), 'error': f'{type(exc).__name__}: {exc}'})
            print(json.dumps({'status': 'FAILED', 'error': str(exc), 'previous_results_retained': True}), flush=True)
            return 2
        finally:
            for folder, checks in [('rules', rules_before), ('ledger', ledger_before)]:
                if any(hashlib.sha256((ROOT / folder / n).read_bytes()).hexdigest() != sha for n, sha in checks.items()):
                    raise RuntimeError(f'{folder} changed during read-only pipeline')
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == '__main__':
    raise SystemExit(main())
