"""Per-stock, per-role data freshness and execution status for the Dashboard.

Labels are derived only from batch ids, scope hashes, saved source times and the
saved exchange calendar. Nothing here changes research results or trading rules;
when a fact cannot be determined the label says so instead of guessing.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SCHEMA = 'data-status-v1'

# Freshness of the data behind one result.
CURRENT = 'CURRENT'          # 當批資料：綁定目前批次，來源時間為最新可得
STALE = 'STALE'              # 過期資料：綁定目前批次，但已有較新交易日／小時線／掃描
HISTORICAL = 'HISTORICAL'    # 歷史樣本：不屬於目前批次（上一輪、舊示範、固定測試樣本）
NO_DATA = 'NO_DATA'          # 尚無資料
UNKNOWN = 'UNKNOWN'          # 無法判定（例如交易日曆未涵蓋）

# Execution status of one role for one stock.
NOT_STARTED = 'NOT_STARTED'
IN_PROGRESS = 'IN_PROGRESS'
DONE = 'DONE'
FAILED = 'FAILED'
WAITING_DATA = 'WAITING_DATA'

ROLES = ('scanner', 'chart', 'news', 'sentiment', 'risk', 'decision')
# Pipeline command stage -> role whose saved results it would have replaced.
ATTEMPT_ROLES = {'scan': 'scanner', 'handoff': 'scanner', 'chart': 'chart', 'structure': 'chart'}


def _time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _london(value):
    parsed = _time(value)
    return parsed.astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m-%d %H:%M（倫敦）') if parsed else str(value)


def same_batch(stage, scanner):
    return bool(stage and scanner and stage.get('order_authorized') is False
                and stage.get('source_scan_id') == scanner.get('scan_id')
                and stage.get('research_scope_sha256') == scanner.get('research_scope_sha256'))


def expected_reference(now, calendar):
    """Latest closed trading day and latest complete hourly bar, or (None, None)."""
    if not calendar:
        return None, None
    from scanner.stock_monitor_worker import expected_dates
    try:
        daily, hourly = expected_dates(now, calendar)
    except (ValueError, KeyError):
        return None, None
    return daily, hourly


def role_failure(role, stage, attempts):
    """Latest failed attempt newer than the saved stage; saved results are retained."""
    saved = _time((stage or {}).get('updated_at'))
    latest = None
    for name, attempt in (attempts or {}).items():
        if ATTEMPT_ROLES.get(name) != role or not attempt or attempt.get('status') != 'FAILED':
            continue
        at = _time(attempt.get('at'))
        if at and (saved is None or at > saved) and (latest is None or at > _time(latest['at'])):
            latest = {'at': attempt['at'], 'error': str(attempt.get('error', ''))[:300], 'command': name}
    return latest


def _entry(freshness, status, reason, source_time=None, batch=None):
    return {'freshness': freshness, 'status': status, 'reason': reason,
            'source_time': source_time, 'batch_id': batch}


def quote_entry(quote, batch, expected_day, superseded):
    if not quote:
        return _entry(NO_DATA, NOT_STARTED, '本批名單沒有這隻股票的行情。', batch=batch)
    day, at = quote.get('quote_date'), quote.get('quote_time')
    if not day:
        return _entry(NO_DATA, WAITING_DATA, '行情缺少交易日，無法判定新舊。', at, batch)
    if superseded:
        return _entry(STALE, DONE, f"行情交易日 {day}；已保存較新一輪掃描（{_london(superseded['captured_at'])}），"
                      '本批完成後才換名單。', at, batch)
    if expected_day is None:
        return _entry(UNKNOWN, DONE, f'行情交易日 {day}；交易日曆未涵蓋判定時間，無法判定是否最新。', at, batch)
    if day < expected_day:
        return _entry(STALE, DONE, f'行情交易日 {day}，早於最近收市交易日 {expected_day}。', at, batch)
    return _entry(CURRENT, DONE, f'行情交易日 {day}，即最近收市交易日。', at, batch)


def chart_entry(record, stage, scanner, batch, expected_bar, role_state, failure):
    if not same_batch(stage, scanner):
        if failure:
            return _entry(NO_DATA, FAILED, f"阿圖最近一次執行失敗（{_london(failure['at'])}），本批尚無覆核結果。", batch=batch)
        return _entry(NO_DATA, NOT_STARTED, '阿圖尚未取得本批名單的圖表資料。', batch=batch)
    review = (record or {}).get('review', {})
    status = review.get('status')
    bar_end = (record or {}).get('quality', {}).get('latest_complete_bar_end') or review.get('latest_complete_bar_end')
    if status not in ('REVIEWED', 'WAIT'):
        if failure:
            return _entry(NO_DATA, FAILED, f"阿圖最近一次執行失敗（{_london(failure['at'])}）；這隻尚未覆核。", batch=batch)
        if role_state == 'IN_PROGRESS':
            return _entry(NO_DATA, NOT_STARTED, '本批覆核進行中，這隻仍在排隊。', batch=batch)
        return _entry(NO_DATA, NOT_STARTED, '尚未輪到這隻股票覆核。', batch=batch)
    run_status = DONE if status == 'REVIEWED' else WAITING_DATA
    gaps = (review.get('quality') or (record or {}).get('quality') or {}).get('missing_expected_starts') or []
    detail = '完整小時線已核對。' if status == 'REVIEWED' else (
        f'來源缺少 {len(gaps)} 根完整小時線，指標保持未知。' if gaps else '資料未通過完整性或時點核對，指標保持未知。')
    end, expected = _time(bar_end), _time(expected_bar)
    if end is None:
        return _entry(NO_DATA, WAITING_DATA, '沒有可用的完整小時線截止時間。' + detail, None, batch)
    if expected is None:
        return _entry(UNKNOWN, run_status, f'最後完整小時 {_london(bar_end)}；交易日曆未涵蓋，無法判定是否最新。' + detail, bar_end, batch)
    if end < expected:
        return _entry(STALE, run_status, f'最後完整小時 {_london(bar_end)}，早於應有的 {_london(expected_bar)}。' + detail, bar_end, batch)
    return _entry(CURRENT, run_status, f'最後完整小時 {_london(bar_end)}，為最新完整小時線。' + detail, bar_end, batch)


def research_entry(name, record, stage, scanner, batch):
    if not same_batch(stage, scanner):
        return _entry(NO_DATA, NOT_STARTED, f'{name}尚未收到本批名單。', batch=batch)
    status, checked = (record or {}).get('status'), (record or {}).get('checked_at')
    if status == 'CHECKED':
        return _entry(CURRENT, DONE, f'{name}已交回本批研究。', checked, batch)
    if status == 'GAP':
        return _entry(CURRENT, WAITING_DATA, f'{name}已交回，但來源覆蓋不足，結論保留缺口。', checked, batch)
    return _entry(NO_DATA, NOT_STARTED, f'{name}尚未交回這隻股票。', batch=batch)


def gated_entry(name, record, stage, scanner, batch):
    """Risk and decision: only report what a same-batch saved stage says."""
    if not same_batch(stage, scanner):
        return _entry(NO_DATA, NOT_STARTED, f'{name}尚未接入本批流程；沒有核算或判斷結果。', batch=batch)
    status = (record or {}).get('status')
    mapped = {'PASS': DONE, 'REJECT': DONE, 'DONE': DONE, 'CHECKED': DONE,
              'WAIT': WAITING_DATA, 'UNKNOWN': WAITING_DATA,
              'ERROR': FAILED, 'FAILED': FAILED, 'RUNNING': IN_PROGRESS}.get(status)
    if mapped is None:
        return _entry(NO_DATA, NOT_STARTED, f'{name}尚未處理這隻股票。', batch=batch)
    time = (record or {}).get('checked_at') or stage.get('updated_at')
    return _entry(CURRENT, mapped, f'{name}本批狀態 {status}；不代表交易批准。', time, batch)


def role_summary(entries, failure):
    statuses = [e['status'] for e in entries]
    if failure:
        status = FAILED
    elif statuses and all(s == NOT_STARTED for s in statuses):
        status = NOT_STARTED
    elif any(s == NOT_STARTED for s in statuses):
        status = IN_PROGRESS
    elif any(s == WAITING_DATA for s in statuses):
        status = WAITING_DATA
    else:
        status = DONE
    counts = {}
    for e in entries:
        counts[e['freshness']] = counts.get(e['freshness'], 0) + 1
    return {'status': status, 'freshness_counts': counts, 'last_failure': failure}


def build_data_status(pipeline, attempts=None, calendar=None, now=None):
    """Return the data-status block for the saved pipeline, or None without a batch."""
    scanner = (pipeline or {}).get('scanner')
    if not scanner or not scanner.get('news_symbols'):
        return None
    now = now or datetime.now(timezone.utc)
    expected_day, expected_bar = expected_reference(now, calendar)
    expected_bar_text = expected_bar.isoformat() if expected_bar else None
    workflow = pipeline.get('workflow') or {}
    batch = workflow.get('cycle_id') if workflow.get('source_scan_id') == scanner['scan_id'] else scanner['scan_id']
    pending = workflow.get('pending_scan') if workflow.get('source_scan_id') == scanner['scan_id'] else None
    chart, news, social = pipeline.get('chart'), pipeline.get('news'), pipeline.get('sentiment')
    risk, decision = pipeline.get('risk'), pipeline.get('decision')
    chart_state = (workflow.get('roles') or {}).get('chart', {}).get('status')
    failures = {role: role_failure(role, pipeline.get(role), attempts) for role in ('scanner', 'chart')}
    quotes = {q['symbol']: q for q in scanner.get('chart_queue', [])}
    symbols = {}
    for rank, symbol in enumerate(scanner['news_symbols'], 1):
        def rec(stage):
            return (stage or {}).get('records', {}).get(symbol) if same_batch(stage, scanner) else None
        symbols[symbol] = {'rank': rank, 'roles': {
            'scanner': quote_entry(quotes.get(symbol), batch, expected_day, pending),
            'chart': chart_entry(rec(chart), chart, scanner, batch, expected_bar_text, chart_state, failures['chart']),
            'news': research_entry('阿聞', rec(news), news, scanner, batch),
            'sentiment': research_entry('米米', rec(social), social, scanner, batch),
            'risk': gated_entry('小盾', rec(risk), risk, scanner, batch),
            'decision': gated_entry('最終決策員', rec(decision), decision, scanner, batch)}}
    roles = {role: role_summary([s['roles'][role] for s in symbols.values()], failures.get(role))
             for role in ROLES}
    active = {r['symbol']: quote_entry(r, batch, expected_day, pending) for r in scanner.get('active50', [])}
    return {'schema': SCHEMA, 'evaluated_at': now.isoformat(), 'batch_id': batch,
            'source_scan_id': scanner['scan_id'], 'research_scope_sha256': scanner['research_scope_sha256'],
            'captured_at': scanner.get('captured_at'), 'quote_dates': scanner.get('quote_dates', []),
            'expected_quote_date': expected_day, 'expected_bar_end': expected_bar_text,
            'superseded_by': {k: pending[k] for k in ('scan_id', 'captured_at')} if pending else None,
            'roles': roles, 'symbols': symbols, 'active50': active,
            'previous_cycle': ({'cycle_id': workflow['latest_completed'].get('cycle_id'),
                                'completed_at': workflow['latest_completed'].get('completed_at'),
                                'freshness': HISTORICAL}
                               if workflow.get('latest_completed') else None),
            'order_authorized': False}
