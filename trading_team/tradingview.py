"""Import captured TradingView connector responses, never scrape or assume a live feed.

Usage: python -m trading_team.tradingview --capture data/raw/<capture>.json
Only historical analysis is produced; received_at is actual capture time.
"""
import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .agents import digest, finite, run_team, timestamp, validate_snapshot

ROOT = Path(__file__).resolve().parent.parent


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


CALENDAR_DIR = ROOT / 'data' / 'calendars'
CALENDAR_SHAPE = ('schema', 'exchange', 'timezone', 'regular_open', 'regular_close')


def calendar_years(calendar):
    return calendar.get('years', [calendar['year']])


def merge_calendars(calendars):
    """Combine saved single-year calendars; each year keeps its own verified dates."""
    calendars = sorted(calendars, key=lambda c: c['year'])
    if not calendars:
        raise ValueError('No verified calendar supplied')
    base = calendars[-1]
    for item in calendars:
        if any(item[k] != base[k] for k in CALENDAR_SHAPE):
            raise ValueError(f'Calendar {item["year"]} has a different exchange, timezone or session definition')
    years = [c['year'] for c in calendars]
    if len(set(years)) != len(years):
        raise ValueError('Duplicate calendar year')
    merged = {k: base[k] for k in CALENDAR_SHAPE}
    merged.update(year=base['year'], years=years,
                  closed_dates=[d for c in calendars for d in c['closed_dates']],
                  early_closes={k: v for c in calendars for k, v in c['early_closes'].items()},
                  sources=list(dict.fromkeys(s for c in calendars for s in c['sources'])),
                  components=[{k: c[k] for k in ('year', 'verified_on', 'sources', 'limitation',
                                                   'source_status', 'nasdaq_official_verified') if k in c}
                              for c in calendars])
    return merged


def calendar_for(moment, directory=CALENDAR_DIR):
    """Calendar for the New York trading year of ``moment`` plus the prior year when saved.

    The prior year lets early-January runs look back to the last December session.
    A missing current-year file is an error: years are never inferred.
    """
    year = moment.astimezone(ZoneInfo('America/New_York')).year
    current = Path(directory) / f'nasdaq-{year}.json'
    if not current.exists():
        raise ValueError(f'No verified calendar for year {year}')
    calendars = [load(current)]
    previous = Path(directory) / f'nasdaq-{year - 1}.json'
    if previous.exists():
        calendars.insert(0, load(previous))
    for item, expected in zip(calendars, range(year - len(calendars) + 1, year + 1)):
        if item.get('year') != expected:
            raise ValueError(f'Calendar file for {expected} declares year {item.get("year")}')
    return merge_calendars(calendars)


def session_for(day, calendar):
    if day.year not in calendar_years(calendar):
        raise ValueError(f'No verified calendar for year {day.year}')
    key = day.isoformat()
    if day.weekday() >= 5 or key in calendar['closed_dates']:
        return None
    tz = ZoneInfo(calendar['timezone'])
    opened = datetime.combine(day, time.fromisoformat(calendar['regular_open']), tz)
    closed = datetime.combine(day, time.fromisoformat(calendar['early_closes'].get(key, calendar['regular_close'])), tz)
    return opened.astimezone(timezone.utc), closed.astimezone(timezone.utc)


def unpack(response, expected_symbol='NASDAQ:MU'):
    if response.get('success') is not True:
        raise ValueError('TradingView response not successful')
    if response.get('symbol') != expected_symbol or response.get('interval') != '1h':
        raise ValueError(f'Importer requires {expected_symbol} 1h bars')
    if response.get('format') == 'columns':
        columns = response['bars']
        lengths = {len(columns[key]) for key in ('t', 'o', 'h', 'l', 'c', 'v')}
        if len(lengths) != 1:
            raise ValueError('Unequal OHLCV column lengths')
        rows = [dict(zip(('t', 'o', 'h', 'l', 'c', 'v'), values))
                for values in zip(*(columns[key] for key in ('t', 'o', 'h', 'l', 'c', 'v')))]
    elif response.get('format') == 'rows':
        rows = response['bars']
    else:
        raise ValueError('Unknown bars format')
    if not rows or len(rows) != response['count']:
        raise ValueError('Missing bars or count mismatch')
    previous = None
    for row in rows:
        if any(not finite(row.get(key)) for key in ('t', 'o', 'h', 'l', 'c', 'v')):
            raise ValueError('Missing or nonfinite raw OHLCV')
        if previous is not None and row['t'] <= previous:
            raise ValueError('Duplicate or unsorted raw timestamps')
        previous = row['t']
        if row['t'] != int(row['t']):
            raise ValueError('Expected integer epoch seconds')
        if min(row[key] for key in ('o', 'h', 'l', 'c')) <= 0 or row['v'] < 0:
            raise ValueError('Invalid raw price or volume')
        if not row['l'] <= min(row['o'], row['c']) <= max(row['o'], row['c']) <= row['h']:
            raise ValueError('Invalid raw OHLC range')
    return rows


def normalize_capture(capture, calendar, expected_symbol='NASDAQ:MU'):
    schema, provider = capture.get('schema'), capture.get('provider')
    if (schema, provider) not in {
        ('tradingview-ohlcv-capture-v1', 'TradingView MCP'),
        ('alpaca-sip-ohlcv-capture-v1', 'Alpaca SIP'),
        ('massive-basic-ohlcv-capture-v1', 'Massive Basic'),
        ('stock-monitor-yahoo-ohlcv-capture-v1', 'Stock Monitor / Yahoo Finance'),
    }:
        raise ValueError('Unknown capture provenance schema')
    response = capture['response']
    request = capture['request']
    if request['symbol'] != response.get('symbol') or request['interval'] != response.get('interval'):
        raise ValueError('Request/response symbol or interval mismatch')
    fetched = timestamp(capture['fetched_at'])
    rows = unpack(response, expected_symbol=expected_symbol)
    ny = ZoneInfo(calendar['timezone'])
    skipped = Counter()
    bars = []
    first_start = datetime.fromtimestamp(rows[0]['t'], timezone.utc)
    first_day = first_start.astimezone(ny).date()
    first_session = session_for(first_day, calendar)
    trim_first_day = first_session is not None and first_start > first_session[0]
    for row in rows:
        start = datetime.fromtimestamp(row['t'], timezone.utc)
        if start > fetched:
            raise ValueError('Raw bar starts after capture time')
        day = start.astimezone(ny).date()
        session = session_for(day, calendar)
        if session is None or not session[0] <= start < session[1]:
            raise ValueError('Unexpected bar outside verified regular session')
        opened, closed = session
        offset = (start-opened).total_seconds()
        if offset % 3600:
            raise ValueError('Unexpected hourly session alignment')
        end = min(start+timedelta(hours=1), closed)
        if day == first_day and trim_first_day:
            skipped['partial_first_session_boundary'] += 1
        elif end > fetched:
            skipped['forming_bar'] += 1
        elif end-start != timedelta(hours=1):
            skipped['short_session_tail_bar'] += 1
        else:
            bars.append({'start': start.isoformat(), 'end': end.isoformat(),
                         'received_at': fetched.isoformat(), 'session_date': day.isoformat(),
                         'slot': int(offset//3600),
                         **{full: row[short] for full, short in
                            (('open', 'o'), ('high', 'h'), ('low', 'l'), ('close', 'c'), ('volume', 'v'))}})
    if not bars:
        raise ValueError('No complete regular hourly bars after filtering')
    sessions, expected = {}, set()
    day = date.fromisoformat(bars[0]['session_date'])
    last_start = timestamp(bars[-1]['start'])
    last_day = date.fromisoformat(bars[-1]['session_date'])
    while day <= last_day:
        session = session_for(day, calendar)
        if session:
            opened, closed = session
            sessions[day.isoformat()] = {'open': opened.isoformat(), 'close': closed.isoformat()}
            start = opened
            while start+timedelta(hours=1) <= closed and start <= last_start:
                expected.add(start)
                start += timedelta(hours=1)
        day += timedelta(days=1)
    actual = {timestamp(bar['start']) for bar in bars}
    missing = sorted(expected-actual)
    warnings = ['HISTORICAL_IMPORT_NOT_POINT_IN_TIME', 'FEED_ENTITLEMENTS_AND_CONSOLIDATED_VOLUME_UNVERIFIED',
                'VOLUME_SPLIT_ADJUSTMENT_UNSPECIFIED', 'NO_NEWS_SOCIAL_OR_BORROW_FEED_IMPORTED']
    if response.get('has_more'):
        warnings.append('OLDER_HISTORY_AVAILABLE_NOT_FETCHED')
    if missing:
        warnings.append('MISSING_EXPECTED_HOURLY_BARS')
    summary = {'provider': provider, 'symbol': response['symbol'], 'interval': '1h',
               'fetched_at': fetched.isoformat(), 'raw_bar_count': len(rows),
               'raw_first_start': first_start.isoformat(),
               'raw_last_start': datetime.fromtimestamp(rows[-1]['t'], timezone.utc).isoformat(),
               'usable_bar_count': len(bars), 'skipped': dict(skipped),
               'first_usable_start': bars[0]['start'], 'latest_complete_bar_end': bars[-1]['end'],
               'session_count': len(sessions), 'missing_expected_bar_count': len(missing),
               'missing_expected_starts': [value.isoformat() for value in missing],
               'capture_sha256': digest(capture), 'calendar_sha256': digest(calendar),
               'calendar_sources': calendar['sources'], 'provider_notice': response.get('notice'),
               'warnings': warnings, 'has_more': response.get('has_more'),
               'next_date_to': response.get('next_date_to'),
               'historical_availability': 'Unknown at original bar time; received_at is actual capture time, never fabricated as bar close.'}
    snapshot = {'schema': 'agent-snapshot-v1', 'symbol': response['symbol'],
                'synthetic': False, 'analysis_mode': 'historical_import',
                'source': f'{provider}; captured historical regular-session data',
                'as_of': fetched.isoformat(), 'complete_history_verified': not missing,
                'sessions': sessions, 'bars': bars, 'news': [], 'social': [],
                'provenance': summary}
    return snapshot, summary


def create_report(capture_path, rules_path, account_path, calendar_path):
    snapshot, summary = normalize_capture(load(capture_path), load(calendar_path))
    rules = load(rules_path)
    validation = validate_snapshot(snapshot, rules)
    summary['agent_data_errors'] = validation
    report = run_team(snapshot, rules, load(account_path))
    return snapshot, summary, report


def human_summary(summary, report):
    metrics = report['agents'][0].get('metrics', {})
    lines = ['MU TradingView 歷史資料接入報告',
             f"擷取時間 UTC：{summary['fetched_at']}",
             f"原始 K 線：{summary['raw_bar_count']}；可用完整小時線：{summary['usable_bar_count']}",
             f"完整小時線範圍 UTC：{summary['first_usable_start']} 至 {summary['latest_complete_bar_end']}",
             f"區間內缺失小時線：{summary['missing_expected_bar_count']}",
             f"排除紀錄：{json.dumps(summary['skipped'], ensure_ascii=False)}", '']
    for key, label in (('close', '最後完整小時線收盤價 USD'), ('rsi', 'RSI14'), ('macd', 'MACD'),
                       ('macd_signal', 'MACD 訊號線'), ('dma', 'DMA'), ('relative_volume', '同時段相對成交量')):
        value = metrics.get(key)
        lines.append(f'{label}：{value:.4f}' if finite(value) else f'{label}：未就緒')
    lines.append('')
    names = ['機會掃描員', '新聞分析員', '市場情緒員', '圖表分析員', '風險管理員', '最終決策員']
    for name, agent in zip(names, report['agents']):
        lines.append(f"{name}：{agent['status']}；原因：{', '.join(agent['reasons']) or '無錯誤'}")
    lines += ['', '這是歷史資料指標分析，不是目前報價、回測績效或可執行交易。',
              '沒有匯入新聞、社群或借券資料；來源資料權限及綜合成交量覆蓋未確認。',
              'received_at 保留實際擷取時間，沒有偽造當時可取得時間。',
              '未修改交易規則，未產生訂單，未啟動自動更新。']
    return '\n'.join(lines)


def main():
    # Windows redirected consoles may default to cp1252; Chinese reports are UTF-8.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Import saved TradingView OHLCV for historical analysis only; no network calls or orders.')
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--rules', type=Path, default=ROOT/'rules'/'draft-v0.3.json')
    parser.add_argument('--account', type=Path, default=ROOT/'ledger'/'account.json')
    parser.add_argument('--calendar', type=Path, default=ROOT/'data'/'calendars'/'nasdaq-2026.json')
    parser.add_argument('--save-prefix', help='New filename stem under data/normalized and reports; optional')
    parser.add_argument('--human', action='store_true', help='Display a concise Chinese report instead of JSON')
    args = parser.parse_args()
    try:
        snapshot, summary, report = create_report(args.capture, args.rules, args.account, args.calendar)
        if args.save_prefix:
            prefix = args.save_prefix
            if not prefix or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in prefix):
                raise ValueError('Save prefix must contain only letters, digits, hyphen or underscore')
            outputs = [(ROOT/'data'/'normalized'/f'{prefix}-snapshot.json', snapshot),
                       (ROOT/'reports'/f'{prefix}-quality.json', summary),
                       (ROOT/'reports'/f'{prefix}-agents.json', report)]
            if any(path.exists() for path, _ in outputs):
                raise ValueError('Output already exists; choose another prefix')
            for path, value in outputs:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('x', encoding='utf-8') as handle:
                    json.dump(value, handle, indent=2, ensure_ascii=False, allow_nan=False)
                    handle.write('\n')
        if args.human:
            print(human_summary(summary, report))
        else:
            print(json.dumps({'quality': summary, 'agent_states': [
                {'agent': agent['agent'], 'status': agent['status'], 'reasons': agent['reasons']}
                for agent in report['agents']], 'order_authorized': False}, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
        print(json.dumps({'status': 'BLOCKED', 'order_authorized': False, 'error': str(error)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
