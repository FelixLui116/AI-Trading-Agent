"""Daily 13:30 London research run for the scheduled task.

Skips weekends, verified calendar closed dates and years without a verified
calendar (New York date). Otherwise runs ``office_pipeline scan`` and then
``office_pipeline chart``; chart still runs after a failed scan so the existing
batch keeps progressing. Read-only research: no orders, no rule edits.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CALENDAR_DIR = ROOT / 'data' / 'calendars'
LOG_DIR = ROOT / 'logs' / 'daily-research'
STATE_DIR = ROOT / 'state'
SUMMARY = STATE_DIR / 'daily-research-last.json'
LOCK = STATE_DIR / 'daily-research.lock'
NEW_YORK = ZoneInfo('America/New_York')
LONDON = ZoneInfo('Europe/London')
STAGE_TIMEOUT = 3 * 60 * 60


def skip_reason(moment, directory=CALENDAR_DIR):
    """Reason to skip this New York date, or None to run."""
    day = moment.astimezone(NEW_YORK).date()
    if day.weekday() >= 5:
        return f'WEEKEND {day.isoformat()}'
    path = Path(directory) / f'nasdaq-{day.year}.json'
    if not path.exists():
        return f'NO_VERIFIED_CALENDAR {day.year}'
    calendar = json.loads(path.read_text(encoding='utf-8-sig'))
    if day.isoformat() in calendar.get('closed_dates', []):
        return f'MARKET_CLOSED {day.isoformat()}'
    return None


def last_json_line(text):
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith('{'):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def run_stage(stage, log):
    started = datetime.now(timezone.utc)
    log(f'START office_pipeline {stage}')
    try:
        done = subprocess.run([sys.executable, '-m', 'scanner.office_pipeline', stage], cwd=ROOT,
                              capture_output=True, text=True, encoding='utf-8', errors='replace',
                              timeout=STAGE_TIMEOUT)
        code, output = done.returncode, done.stdout + done.stderr
    except subprocess.TimeoutExpired as exc:
        code, output = -1, f'TIMEOUT after {STAGE_TIMEOUT}s\n{exc.stdout or ""}{exc.stderr or ""}'
    for line in output.splitlines():
        log(f'  {stage}| {line}')
    log(f'END office_pipeline {stage} exit={code}')
    return {'stage': stage, 'exit_code': code, 'started_at': started.isoformat(),
            'finished_at': datetime.now(timezone.utc).isoformat(), 'result': last_json_line(output)}


def active_scan_id():
    path = ROOT / 'reports' / 'office-pipeline' / 'scanner.json'
    try:
        return json.loads(path.read_text(encoding='utf-8-sig')).get('scan_id')
    except (OSError, ValueError):
        return None


def acquire_lock():
    """OS lock released automatically if the process dies; None when another run holds it."""
    import msvcrt
    STATE_DIR.mkdir(exist_ok=True)
    handle = LOCK.open('a+b')
    if handle.tell() == 0:
        handle.write(b'0')
        handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def write_summary(summary):
    STATE_DIR.mkdir(exist_ok=True)
    temporary = SUMMARY.with_suffix('.tmp')
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(SUMMARY)


def main():
    now = datetime.now(timezone.utc)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / (now.astimezone(LONDON).strftime('%Y%m%d-%H%M%S') + '.log')
    log_file = log_path.open('a', encoding='utf-8')

    def log(message):
        log_file.write(f'{datetime.now(LONDON).isoformat(timespec="seconds")} {message}\n')
        log_file.flush()

    summary = {'schema': 'daily-research-v1', 'started_at': now.isoformat(),
               'london_time': now.astimezone(LONDON).isoformat(timespec='seconds'),
               'new_york_date': now.astimezone(NEW_YORK).date().isoformat(),
               'log': str(log_path.relative_to(ROOT)), 'pid': os.getpid(), 'order_authorized': False}
    lock = acquire_lock()
    try:
        if lock is None:
            log('BUSY another daily research run holds the lock; exiting')
            return 3
        reason = skip_reason(now)
        if reason:
            log(f'SKIP {reason}')
            write_summary({**summary, 'status': 'SKIPPED', 'reason': reason,
                           'finished_at': datetime.now(timezone.utc).isoformat()})
            return 0
        scan = run_stage('scan', log)
        chart = run_stage('chart', log)
        status = 'OK' if scan['exit_code'] == 0 and chart['exit_code'] == 0 else (
            'PARTIAL' if 0 in (scan['exit_code'], chart['exit_code']) else 'FAILED')
        scan_id = active_scan_id()
        log(f'DONE status={status} scan_id={scan_id}')
        write_summary({**summary, 'status': status, 'scan_id': scan_id, 'stages': [scan, chart],
                       'finished_at': datetime.now(timezone.utc).isoformat()})
        return 0 if status == 'OK' else 2
    finally:
        log_file.close()
        if lock is not None:
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            lock.close()


if __name__ == '__main__':
    raise SystemExit(main())
