"""Daily research schedule heartbeat: record each run and flag missed, failed or stalled runs.

The supervisor run on the user's computer calls ``start`` before the scan, ``beat`` after
each role, and ``finish`` at the end. Records are appended to
``reports/schedule/heartbeats.jsonl``; a summary is written atomically to the Dashboard as
``schedule-status-data.js``. The Dashboard re-evaluates the summary with its own clock, so a
computer that is offline, asleep or whose schedule never fired shows up as a missed run.

This module only records execution state. It does not run research, change rules or trade.
"""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import uuid
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / 'reports' / 'schedule' / 'heartbeats.jsonl'
CALENDARS = ROOT / 'data' / 'calendars'
DISTS = [ROOT / 'sites' / 'pixel-ai-office' / 'dist']
SCHEMA = 'schedule-heartbeat-v1'
LONDON = ZoneInfo('Europe/London')
CONFIG = {
    'timezone': 'Europe/London',
    'run_time': '13:30',
    'start_grace_minutes': 60,   # no start record by 14:30 London -> missed
    'stall_minutes': 180,        # running with no heartbeat for 3 hours -> stalled
    'early_start_minutes': 15,   # a start up to 15 minutes early still counts for that slot
}
FINAL = {'COMPLETED', 'PARTIAL', 'FAILED', 'SKIPPED_MARKET_CLOSED'}
BEAT = {'OK', 'FAILED', 'GAP'}
ALERT_STATES = {'MISSED', 'FAILED', 'STALLED', 'NO_CALENDAR', 'NEVER_RAN'}
LABELS = {
    'COMPLETED': '已完成', 'PARTIAL': '部分完成', 'FAILED': '執行失敗', 'RUNNING': '執行中',
    'STALLED': '疑似中斷', 'MISSED': '漏跑', 'WAITING_START': '等待開始', 'NEVER_RAN': '未有執行紀錄',
    'NO_CALENDAR': '缺交易日曆', 'SKIPPED_MARKET_CLOSED': '休市略過',
}


def parse_time(value):
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise ValueError('Heartbeat times must include a timezone')
    return moment.astimezone(timezone.utc)


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def load_calendars(directory=CALENDARS):
    """Map year -> set of closed dates. Years without a saved calendar are absent, never inferred."""
    result = {}
    for path in sorted(Path(directory).glob('nasdaq-*.json')):
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        result[int(data['year'])] = set(data['closed_dates'])
    return result


def is_trading_day(day, calendars):
    """True/False, or None when no verified calendar covers ``day``."""
    if day.year not in calendars:
        return None
    return day.weekday() < 5 and day.isoformat() not in calendars[day.year]


def slot_time(day, config=CONFIG):
    hour, minute = map(int, config['run_time'].split(':'))
    return datetime.combine(day, time(hour, minute), ZoneInfo(config['timezone'])).astimezone(timezone.utc)


def latest_slot(now, calendars, config=CONFIG, lookback=14):
    """Most recent scheduled run at or before ``now`` on a trading day.

    Returns (slot_utc, None) or (None, missing_day) if a day without a calendar is reached first.
    13:30 London is 08:30 or 09:30 New York, so the London date equals the New York trading date.
    """
    day = now.astimezone(ZoneInfo(config['timezone'])).date()
    for _ in range(lookback):
        slot = slot_time(day, config)
        if slot <= now:
            trading = is_trading_day(day, calendars)
            if trading is None:
                return None, day
            if trading:
                return slot, None
        day -= timedelta(days=1)
    return None, None


def next_slot(now, calendars, config=CONFIG, lookahead=14):
    day = now.astimezone(ZoneInfo(config['timezone'])).date()
    for _ in range(lookahead):
        slot = slot_time(day, config)
        if slot > now:
            trading = is_trading_day(day, calendars)
            if trading is None:
                return None
            if trading:
                return slot
        day += timedelta(days=1)
    return None


def slot_for_start(started, calendars, config=CONFIG):
    """The scheduled slot a run belongs to (a slightly early start counts for that day's slot)."""
    slot, _ = latest_slot(started + timedelta(minutes=config['early_start_minutes']), calendars, config)
    return slot


def read_events(path=LOG):
    if not Path(path).exists():
        return []
    events = []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue  # a torn final line must not hide earlier runs
        if item.get('schema') == SCHEMA and item.get('run_id'):
            events.append(item)
    return events


def summarize_runs(events):
    """Fold start/beat/finish events into one record per run, newest first."""
    runs = {}
    for e in events:
        run = runs.setdefault(e['run_id'], {'run_id': e['run_id'], 'slot': None, 'started_at': None,
                                            'last_beat_at': None, 'finished_at': None, 'status': 'RUNNING',
                                            'roles': {}, 'note': '', 'host': '', 'trigger': ''})
        at = e['at']
        if run['last_beat_at'] is None or parse_time(at) > parse_time(run['last_beat_at']):
            run['last_beat_at'] = at
        if e['event'] == 'start':
            run.update(slot=e.get('slot'), started_at=at, host=e.get('host', ''), trigger=e.get('trigger', ''))
        elif e['event'] == 'beat':
            run['roles'][e.get('role', '')] = {'status': e.get('status'), 'at': at, 'note': e.get('note', '')}
        elif e['event'] == 'finish':
            run.update(finished_at=at, status=e.get('status'), note=e.get('note', ''))
            if e.get('slot') and not run['slot']:
                run['slot'] = e['slot']
    ordered = [r for r in runs.values() if r['started_at'] or r['finished_at']]
    return sorted(ordered, key=lambda r: r['started_at'] or r['finished_at'], reverse=True)


def evaluate(now, runs, calendars, config=CONFIG):
    """Status of the most recent expected run. Same rules as schedule-status.js."""
    now = now.astimezone(timezone.utc)
    upcoming = next_slot(now, calendars, config)
    base = {'checked_at': iso(now), 'next_slot': iso(upcoming) if upcoming else None, 'slot': None, 'run': None}
    slot, missing = latest_slot(now, calendars, config)
    if missing is not None:
        return {**base, 'state': 'NO_CALENDAR', 'alert': True,
                'message': f'缺少 {missing.year} 年已核實交易日曆，無法判斷 {missing.isoformat()} 是否應執行。'}
    if slot is None:
        return {**base, 'state': 'NEVER_RAN' if not runs else 'WAITING_START', 'alert': not runs,
                'message': '近兩週沒有需要執行的交易日。'}
    base['slot'] = iso(slot)
    london = slot.astimezone(LONDON).strftime('%Y-%m-%d %H:%M %Z')
    mine = [r for r in runs if r.get('slot') == iso(slot)]
    if not mine:
        if now < slot + timedelta(minutes=config['start_grace_minutes']):
            return {**base, 'state': 'WAITING_START', 'alert': False,
                    'message': f'{london} 排程剛到時間，等待開始紀錄。'}
        state = 'MISSED' if runs else 'NEVER_RAN'
        return {**base, 'state': state, 'alert': True,
                'message': f'{london} 應執行的研究排程沒有開始紀錄：電腦可能離線、休眠，或排程未觸發。'}
    run = mine[0]
    base['run'] = run
    status = run['status']
    late = parse_time(run['started_at']) > slot + timedelta(minutes=config['start_grace_minutes']) if run['started_at'] else False
    suffix = '（延遲開始）' if late else ''
    if status == 'RUNNING':
        idle = now - parse_time(run['last_beat_at'])
        if idle > timedelta(minutes=config['stall_minutes']):
            return {**base, 'state': 'STALLED', 'alert': True,
                    'message': f'{london} 的執行已 {int(idle.total_seconds() // 60)} 分鐘沒有心跳，可能中斷或電腦離線。'}
        return {**base, 'state': 'RUNNING', 'alert': False, 'message': f'{london} 的研究正在執行{suffix}。'}
    text = {'COMPLETED': '已完成', 'PARTIAL': '部分完成，有角色未交齊', 'FAILED': '執行失敗',
            'SKIPPED_MARKET_CLOSED': '標記為休市略過'}.get(status, status)
    return {**base, 'state': status, 'alert': status == 'FAILED',
            'message': f'{london} 的研究{text}{suffix}。' + (f' 備註：{run["note"]}' if run.get('note') else '')}


def missed_history(now, runs, calendars, config=CONFIG, days=10):
    """Trading-day slots in the last ``days`` calendar days without any run record.

    Only slots after the first recorded run count, so days before the heartbeat existed are not missed.
    """
    covered = {r.get('slot') for r in runs if r.get('slot')}
    if not covered:
        return []
    first = parse_time(min(covered))
    missed, day = [], now.astimezone(LONDON).date()
    for _ in range(days):
        slot = slot_time(day, config)
        if first < slot and slot + timedelta(minutes=config['start_grace_minutes']) <= now and is_trading_day(day, calendars) and iso(slot) not in covered:
            missed.append(day.isoformat())
        day -= timedelta(days=1)
    return missed


def snapshot(now, events, calendars, config=CONFIG):
    runs = summarize_runs(events)
    years = sorted(calendars)
    return {'schema': SCHEMA, 'generated_at': iso(now), 'config': config, 'order_authorized': False,
            'calendar_years': years, 'closed_dates': sorted(d for y in years for d in calendars[y]),
            'runs': runs[:20], 'evaluation': evaluate(now, runs, calendars, config),
            'missed_recent': missed_history(now, runs, calendars, config)}


def write_atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def publish(snap, dists=DISTS):
    encoded = json.dumps(snap, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c') \
        .replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    for dist in dists:
        write_atomic(Path(dist) / 'schedule-status-data.js', 'window.OFFICE_SCHEDULE = ' + encoded + ';\n')


def append_event(event, path=LOG):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())


def current_run(events):
    runs = summarize_runs(events)
    return runs[0] if runs and runs[0]['status'] == 'RUNNING' else None


def record(action, now=None, run_id=None, role='', status='', note='', trigger='', path=LOG, calendars=None):
    now = now or datetime.now(timezone.utc)
    calendars = load_calendars() if calendars is None else calendars
    events = read_events(path)
    event = {'schema': SCHEMA, 'event': action, 'at': iso(now), 'note': note[:500]}
    if action == 'start':
        slot = slot_for_start(now, calendars)
        event.update(run_id=run_id or now.strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:6],
                     slot=iso(slot) if slot else None, host=socket.gethostname()[:64], trigger=trigger[:80])
    else:
        run = next((r for r in summarize_runs(events) if r['run_id'] == run_id), None) if run_id else current_run(events)
        if not run:
            raise ValueError('No running heartbeat run to update; call start first or pass --run-id')
        event['run_id'] = run['run_id']
        if action == 'beat':
            if status not in BEAT or not role:
                raise ValueError(f'beat needs --role and --status in {sorted(BEAT)}')
            event.update(role=role[:40], status=status)
        else:
            if status not in FINAL:
                raise ValueError(f'finish needs --status in {sorted(FINAL)}')
            event['status'] = status
    append_event(event, path)
    return event


def report_text(snap):
    ev = snap['evaluation']
    lines = [f"排程狀態：{LABELS.get(ev['state'], ev['state'])}" + ('（需要注意）' if ev['alert'] else ''), ev['message']]
    if ev.get('next_slot'):
        lines.append('下一次排程：' + parse_time(ev['next_slot']).astimezone(LONDON).strftime('%Y-%m-%d %H:%M %Z'))
    if snap['missed_recent']:
        lines.append('近 10 日漏跑交易日：' + '、'.join(snap['missed_recent']))
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'beat', 'finish', 'check'])
    parser.add_argument('--run-id', default='')
    parser.add_argument('--role', default='')
    parser.add_argument('--status', default='')
    parser.add_argument('--note', default='')
    parser.add_argument('--trigger', default='')
    parser.add_argument('--json', action='store_true', help='check: print the full JSON snapshot')
    args = parser.parse_args(argv)
    if args.action != 'check':
        event = record(args.action, run_id=args.run_id or None, role=args.role, status=args.status,
                       note=args.note, trigger=args.trigger)
        print(json.dumps({'recorded': event['event'], 'run_id': event['run_id'], 'slot': event.get('slot')}, ensure_ascii=False))
    snap = snapshot(datetime.now(timezone.utc), read_events(), load_calendars())
    publish(snap)
    if args.action == 'check':
        print(json.dumps(snap, ensure_ascii=False, indent=2) if args.json else report_text(snap))
        return 2 if snap['evaluation']['alert'] else 0
    return 0


if __name__ == '__main__':
    sys.exit(main())
