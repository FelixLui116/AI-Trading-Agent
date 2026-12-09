"""Read-only Xiaosen adapter for the installed, unmodified Stock Monitor screener.

Uses its native quick screen and MU history method as smoke checks, then extends
its yfinance data layer to a paginated US equity screen. No orders or rule edits.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import html
import importlib.util
import json
import math
import os
from pathlib import Path
import ssl
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from scanner.nasdaq_active import read_listing
from trading_team.agents import digest, finite, timestamp
from trading_team.alpaca_history import aggregate
from trading_team.market_scanner import confirm_history, select_history_symbols, validate_policy
from trading_team.tradingview import ROOT, calendar_for, load, session_for

INSTALL = ROOT / 'tools/stock-monitor/v5.10.0/stock_monitor'
PROVIDER = 'Stock Monitor / Yahoo Finance'
YAHOO_EXCHANGES = {'NMS': 'NASDAQ', 'NGM': 'NASDAQ', 'NCM': 'NASDAQ',
                   'NYQ': 'NYSE', 'ASE': 'AMEX'}


def save(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=True, indent=2, allow_nan=False)


def upstream():
    path = INSTALL / '_internal/screener.py'
    spec = importlib.util.spec_from_file_location('xiaosen_upstream_screener', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, hashlib.sha256(path.read_bytes()).hexdigest()


def configure_transport(cache_dir):
    """Keep TLS verification, including the computer's trusted Windows roots."""
    import certifi
    roots = ssl.create_default_context().get_ca_certs(binary_form=True)
    bundle = cache_dir / 'windows-ca.pem'
    bundle.write_text(Path(certifi.where()).read_text(encoding='ascii') + '\n'
                      + ''.join(ssl.DER_cert_to_PEM_cert(root) for root in roots), encoding='ascii')
    for key in ('REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'SSL_CERT_FILE'):
        os.environ[key] = str(bundle)
    return {'verification': 'enabled', 'additional_trusted_system_roots': len(roots)}


def expected_dates(now, calendar):
    """Expected last completed daily session and full hourly bar, independently."""
    day = now.astimezone(ZoneInfo(calendar['timezone'])).date()
    daily, hourly = None, None
    for _ in range(12):
        session = session_for(day, calendar)
        if session:
            opened, closed = session
            if daily is None and closed <= now:
                daily = day.isoformat()
            hours = int((min(now, closed) - opened).total_seconds() // 3600)
            if hourly is None and hours >= 1:
                hourly = opened + timedelta(hours=hours)
        if daily and hourly:
            return daily, hourly
        day -= timedelta(days=1)
    raise ValueError('No recent verified session')


def classify_quotes(quotes, listings, now, calendar):
    expected_day, _ = expected_dates(now, calendar)
    zone = ZoneInfo(calendar['timezone'])
    rows, rejected = [], Counter()
    seen = set()
    for q in quotes:
        ticker = q.get('symbol', '')
        # Yahoo uses hyphens for common share classes; exact matches win.
        listing_symbol = ticker if ticker in listings else ticker.replace('-', '.')
        exchange = listings.get(listing_symbol)
        if (exchange is None or YAHOO_EXCHANGES.get(q.get('exchange')) != exchange
                or q.get('quoteType') != 'EQUITY' or q.get('currency') != 'USD'):
            rejected['NOT_VERIFIED_LISTED_USD_COMMON'] += 1
            continue
        if listing_symbol in seen:
            rejected['DUPLICATE_VERIFIED_SYMBOL'] += 1
            continue
        seen.add(listing_symbol)
        price, volume, epoch = (q.get(k) for k in
                                ('regularMarketPrice', 'regularMarketVolume', 'regularMarketTime'))
        if not all(finite(v) and v > 0 for v in (price, volume, epoch)):
            rejected['MISSING_POSITIVE_PRICE_VOLUME_OR_TIME'] += 1
            continue
        quote_time = datetime.fromtimestamp(epoch, timezone.utc)
        quote_date = quote_time.astimezone(zone).date().isoformat()
        if quote_time > now + timedelta(minutes=2) or quote_date < expected_day:
            rejected['STALE_OR_FUTURE_QUOTE'] += 1
            continue
        average = q.get('averageDailyVolume10Day')
        relative = volume / average if finite(average) and average > 0 else None
        change = q.get('regularMarketChangePercent')
        change = change if finite(change) else None
        rows.append({'symbol': exchange + ':' + listing_symbol, 'yahoo_symbol': ticker,
                     'description': q.get('longName') or q.get('shortName') or ticker,
                     'exchange': exchange, 'type': 'stock', 'typespecs': ['common'],
                     'close': price, 'volume': volume, 'value': price * volume,
                     'change': change, 'daily_relative_volume_proxy': relative,
                     'quote_time': quote_time.isoformat(), 'quote_date': quote_date,
                     'reported_delay_minutes': q.get('exchangeDataDelayedBy'),
                     'hourly_confirmation': {'status': 'NOT_REVIEWED'},
                     'order_authorized': False})
    return rows, dict(rejected), sorted(set(listings) - seen)


def flag_observations(rows, policy):
    d = policy['discovery']
    for row in rows:
        rel, change = row['daily_relative_volume_proxy'], row['change']
        row['daily_volume_alert'] = (rel >= d['daily_relative_volume_min']) if rel is not None else None
        row['daily_price_move_alert'] = (abs(change) >= d['daily_abs_change_percent_min']) if change is not None else None
        row['priority_score'] = int(row['daily_volume_alert'] is True) + int(row['daily_price_move_alert'] is True)
        row['snapshot_momentum'] = 'UNKNOWN_PENDING_CLOSED_HOURLY_BARS'
    observations = [r for r in rows if r['daily_volume_alert'] is True or r['daily_price_move_alert'] is True]
    return sorted(observations, key=lambda r: (-r['priority_score'], -r['value'], r['symbol']))


def scan_quotes(yf, raw_dir, run_id):
    q = yf.EquityQuery('and', [yf.EquityQuery('eq', ['region', 'us']),
                              yf.EquityQuery('is-in', ['exchange', *YAHOO_EXCHANGES]),
                              yf.EquityQuery('gt', ['dayvolume', 0])])
    quotes, pages, seen = [], [], set()
    total, error, offset = None, None, 0
    while len(pages) < 80:
        try:
            result = yf.screen(q, offset=offset, size=250, sortField='ticker', sortAsc=True)
            acquired = datetime.now(timezone.utc).isoformat()
            save(raw_dir / f'{run_id}-quotes-{offset:05d}.json',
                 {'fetched_at': acquired, 'request': {'query': q.to_dict(), 'offset': offset,
                  'size': 250, 'sortField': 'ticker', 'sortAsc': True}, 'response': result})
            batch, reported = result.get('quotes'), result.get('total')
            if not isinstance(batch, list) or not isinstance(reported, int) or result.get('start') != offset:
                raise ValueError('Unverifiable page metadata')
            if total is None:
                total = reported
            if reported != total or len(batch) > 250 or len(batch) > total - offset:
                raise ValueError('Pagination coverage changed')
            symbols = [r.get('symbol') for r in batch]
            if any(not isinstance(s, str) for s in symbols) or len(set(symbols)) != len(symbols) or seen.intersection(symbols):
                raise ValueError('Repeated or missing page symbols')
            seen.update(symbols)
            pages.append({'offset': offset, 'count': len(batch), 'fetched_at': acquired})
            quotes.extend(batch)
            offset += len(batch)
            print(json.dumps({'phase': 'market_screen', 'received': offset, 'total': total}), flush=True)
            if offset == total:
                break
            if not batch:
                raise ValueError('Unexpected empty page')
            time.sleep(0.6)
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
            break
    completed = total is not None and len(quotes) == total and error is None
    return quotes, {'provider_reported_total': total, 'received': len(quotes),
                    'pages': pages, 'retrieval_completed': completed, 'error': error,
                    'atomic_snapshot': False}


def history_capture(yf, row, raw_dir, run_id, calendar):
    # 60 calendar days generally provides >250 full regular-session hours.
    # Provider-short histories remain WAIT; no synthetic extension.
    frame = yf.Ticker(row['yahoo_symbol']).history(period='60d', interval='1h',
                                                  auto_adjust=False, prepost=False, timeout=20)
    if frame is None or frame.empty or frame.index.tz is None:
        raise ValueError('No timezone-aware hourly OHLCV')
    split_handling = None
    if 'Stock Splits' in frame and any(float(v) != 0 for v in frame['Stock Splits']):
        # No adjustment formula is chosen: keep only bars from the last split
        # session onward, so every retained bar shares one price basis.
        events = [(index, float(v)) for index, v in frame['Stock Splits'].items() if float(v) != 0]
        last_split = events[-1][0]
        zone = ZoneInfo(calendar['timezone'])
        split_day = last_split.tz_convert(zone).date()
        frame = frame[[index.tz_convert(zone).date() >= split_day for index in frame.index]]
        if frame.empty:
            raise ValueError('No hourly bars after split')
        split_handling = {'method': 'POST_SPLIT_WINDOW_ONLY_NO_ADJUSTMENT_APPLIED',
                          'split_events': [{'bar_start': index.isoformat(), 'ratio': ratio} for index, ratio in events],
                          'retained_from_session': split_day.isoformat(),
                          'note': 'Bars before the last split session were excluded, not adjusted.'}
    bars = []
    for index, values in frame.iterrows():
        values = {short: float(values[full]) for short, full in
                  [('o', 'Open'), ('h', 'High'), ('l', 'Low'), ('c', 'Close'), ('v', 'Volume')]}
        if not all(math.isfinite(v) for v in values.values()):
            raise ValueError('Missing hourly OHLCV')
        bars.append({'t': int(index.timestamp()), **values})
    capture = {'schema': 'stock-monitor-yahoo-ohlcv-capture-v1', 'provider': PROVIDER,
               'fetched_at': datetime.now(timezone.utc).isoformat(),
               'request': {'symbol': row['symbol'], 'interval': '1h', 'yahoo_symbol': row['yahoo_symbol']},
               'response': {'success': True, 'symbol': row['symbol'], 'interval': '1h',
                            'format': 'rows', 'count': len(bars), 'bars': bars,
                            'notice': 'Unadjusted Yahoo OHLCV via installed Stock Monitor yfinance module; historical observation only.'}}
    if split_handling:
        capture['split_handling'] = split_handling
    save(raw_dir / f"{run_id}-history-{row['yahoo_symbol']}.json", capture)
    return capture


def review(capture, policy, calendar, now):
    result = confirm_history(capture, policy, calendar)
    _, expected_hour = expected_dates(now, calendar)
    actual = result.get('latest_complete_bar_end') or result.get('quality', {}).get('latest_complete_bar_end')
    if result['status'] == 'REVIEWED' and (not actual or timestamp(actual) != expected_hour):
        return {'status': 'WAIT', 'reasons': ['LATEST_EXPECTED_FULL_HOUR_NOT_AVAILABLE'],
                'expected_bar_end': expected_hour.isoformat(), 'actual_bar_end': actual,
                'historical_review': result}
    return result


def recheck_gaps(yf, capture, result, row, raw_dir, run_id, policy, calendar):
    """Bounded original-source checks; fill only bars actually returned by source."""
    missing = result.get('quality', {}).get('missing_expected_starts', [])
    if not missing or len(missing) > 2:
        return result
    zone = ZoneInfo(calendar['timezone'])
    dates = sorted({timestamp(t).astimezone(zone).date() for t in missing})
    wanted = {int(timestamp(t).timestamp()) for t in missing}
    original = {bar['t']: bar for bar in capture['response']['bars']}
    checks = []
    for day in dates:
        for interval in ('1h', '30m'):
            check = {'date': str(day), 'interval': interval}
            try:
                frame = yf.Ticker(row['yahoo_symbol']).history(
                    start=str(day), end=str(day + timedelta(days=1)), interval=interval,
                    auto_adjust=False, prepost=False, timeout=20)
                acquired = datetime.now(timezone.utc)
                if frame is None or frame.empty or frame.index.tz is None:
                    raise ValueError('No timezone-aware retry bars')
                if 'Stock Splits' in frame and any(float(v) != 0 for v in frame['Stock Splits']):
                    raise ValueError('Split adjustment review required')
                bars = [dict(t=int(index.timestamp()), **{short: float(values[full]) for short, full in
                        [('o', 'Open'), ('h', 'High'), ('l', 'Low'), ('c', 'Close'), ('v', 'Volume')]})
                        for index, values in frame.iterrows()]
                raw_path = raw_dir / f"{run_id}-gap-{row['yahoo_symbol']}-{day}-{interval}.json"
                save(raw_path, {'fetched_at': acquired.isoformat(), 'symbol': row['symbol'],
                                'date': str(day), 'interval': interval, 'bars': bars})
                check.update(raw_file=raw_path.name, returned_bars=len(bars), fetched_at=acquired.isoformat())
                if interval == '30m':
                    bars = aggregate([{**b, 't': datetime.fromtimestamp(b['t'], timezone.utc).isoformat()}
                                      for b in bars], calendar, acquired)
                recovered = [b for b in bars if b['t'] in wanted and b['t'] not in original]
                original.update({b['t']: b for b in recovered})
                wanted.difference_update(b['t'] for b in recovered)
                check['recovered_hours'] = len(recovered)
            except Exception as exc:
                check['error'] = f'{type(exc).__name__}: {exc}'
            checks.append(check)
            if not wanted:
                break
        if not wanted:
            break
    if len(original) > capture['response']['count']:
        merged = {**capture, 'fetched_at': datetime.now(timezone.utc).isoformat(),
                  'source_gap_checks': checks,
                  'response': {**capture['response'], 'bars': sorted(original.values(), key=lambda b: b['t']),
                               'count': len(original)}}
        save(raw_dir / f"{run_id}-history-{row['yahoo_symbol']}-rechecked.json", merged)
        result = review(merged, policy, calendar,
                        timestamp(merged['fetched_at']) - timedelta(minutes=15))
    return {**result, 'source_gap_checks': checks,
            'unrecovered_starts': [datetime.fromtimestamp(t, timezone.utc).isoformat() for t in sorted(wanted)]}


def render_report(report):
    esc = lambda value: html.escape(str(value))
    c = report['counts']
    status = ('初篩完成；小時覆核仍有待補資料' if c['history_waiting']
              else '初篩及優先覆核完成') if report['status'] == 'COMPLETED_WITH_LIMITATIONS' else '部分完成，請查看資料界限'
    if report.get('scan_only') and report['status'] == 'COMPLETED_WITH_LIMITATIONS':
        status = '小森初篩完成；小時覆核交由阿圖接續'
    quote_dates = '、'.join(sorted({r['quote_date'] for r in report['active50']})) or '未取得'
    top = []
    for i, r in enumerate(report['active50'], 1):
        top.append('<tr>' + ''.join(f'<td>{esc(v)}</td>' for v in
                   [i, r['symbol'], f"{r['close']:.4f}", f"{r['value']/1e9:.3f}",
                    r['quote_date'], r['hourly_confirmation']['status']]) + '</tr>')
    reviewed = []
    for r in report['observations']:
        h = r['hourly_confirmation']
        if h['status'] == 'NOT_REVIEWED':
            continue
        m = h.get('metrics', {})
        reason = ', '.join(h.get('reasons', []))
        if h.get('quality', {}).get('missing_expected_starts'):
            reason = '來源缺少完整小時線：' + ', '.join(h['quality']['missing_expected_starts'])
        reviewed.append('<tr>' + ''.join(f'<td>{esc(v)}</td>' for v in
                        [r['symbol'], h['status'], reason,
                         m.get('relative_volume', '—'), h.get('hourly_range_ratio', '—'),
                         h.get('momentum_conditions_met', '未確認'),
                         h.get('all_three_conditions_met', '未確認')]) + '</tr>')
    table = lambda headers, body: '<table><thead><tr>' + ''.join(f'<th>{esc(h)}</th>' for h in headers) + '</tr></thead><tbody>' + ''.join(body) + '</tbody></table>'
    issues = ''.join(f'<li>{esc(v)}</li>' for v in report['limitations'])
    return ('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>小森 Stock Monitor 試行</title>'
            '<style>body{font:16px system-ui;max-width:1200px;margin:40px auto;padding:0 20px;background:#101924;color:#e2eaf4}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:9px;border-bottom:1px solid #35475d;text-align:left}th{background:#21354d}p,li{line-height:1.8}h1,h2{color:#8ddac1}</style>'
            f'<h1>小森 · Stock Monitor 首次試行</h1><p>狀態：{esc(status)}<br>榜單行情交易日：{esc(quote_dates)}<br>擷取時間 UTC：{esc(report["capture_start"])} 至 {esc(report["capture_end"])}<br>'
            f'來源查詢：{c["raw_quotes"]} 筆；名錄核對及行情校驗後：{c["eligible_common"]} 隻；量價異動初篩：{c["daily_candidates"]} 隻。<br>'
            f'優先小時覆核：{c["history_selected"]}；完成：{c["history_reviewed"]}；等待：{c["history_waiting"]}；已確認三條件全符：{c["all_three"]}。尚未完成覆核者不算不符合。</p>'
            '<p>交易規則未修改；沒有產生訂單。日成交額為股價 × 成交股數的估算。最活躍榜全部保留，初篩異動榜獨立從整個已取得範圍選出。</p>'
            '<h2>資料界限</h2><ul>' + issues + '</ul><h2>最活躍 50 隻股票（首 30 名即最活躍 30）</h2>'
            + table(['排名', '股票', '價格 USD', '估算成交額 十億 USD', '報價交易日', '小時覆核'], top)
            + '<h2>量價異動優先覆核</h2>' + table(['股票', '狀態', '原因', '同時段量比', '波幅倍數', '動能條件', '三項全符'], reviewed)
            + '<p>完整候選及原始資料索引見同名 JSON。只有已完成的小時線用於覆核；未覆核不等於不符合。</p></html>')


def run(scan_only=False):
    start = datetime.now(timezone.utc)
    run_id = 'xiaosen-stock-monitor-' + start.strftime('%Y%m%d-%H%M%S')
    policy = load(ROOT / 'scanner/policy-v1.json')
    validate_policy(policy)
    before = digest(policy)
    rule_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / 'rules').glob('*.json')}
    calendar = calendar_for(start)
    raw_dir = ROOT / 'data/raw' / run_id
    raw_dir.mkdir()
    cache_dir = ROOT / 'tools/stock-monitor/market-cache'
    cache_dir.mkdir(exist_ok=True)
    transport = configure_transport(cache_dir)
    module, source_hash = upstream()
    module.yf.set_tz_cache_location(str(cache_dir))
    checks = {'installed_version': '5.10.0', 'screener_sha256': source_hash,
              'yfinance_version': module.yf.__version__, 'transport': transport}
    try:
        data = module._fetch_quick_data()
        save(raw_dir / 'native-quick-screen.json', data)
        checks['native_quick_screen'] = {'status': 'RECEIVED', 'generated_at': data.get('generated_at'),
                                         'index_count': len(data.get('data', {})),
                                         'use': 'installation check only; not market-wide scan'}
    except Exception as exc:
        checks['native_quick_screen'] = {'status': 'UNAVAILABLE', 'reason': f'{type(exc).__name__}: {exc}'}
    worker = module.ScreenerWorker(['MU'], None, None, None, False, False)
    check = worker._fetch_one('MU')
    checks['native_mu_history'] = {'status': 'RECEIVED' if check else 'UNAVAILABLE', 'result': check,
                                   'use': 'native 1-year performance check only; not a trading signal'}
    save(raw_dir / 'upstream-checks.json', checks)
    listings = {}
    for name, is_nasdaq in [('nasdaqlisted', True), ('otherlisted', False)]:
        url = f'https://www.nasdaqtrader.com/dynamic/symdir/{name}.txt'
        request = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urlopen(request, timeout=25) as response:
            body = response.read()
        path = raw_dir / f'{name}.txt'
        path.write_bytes(body)
        listings.update(read_listing(path, is_nasdaq))
    if len(listings) < 1000:
        raise ValueError('Incomplete common-stock listing directories')
    quotes, coverage = scan_quotes(module.yf, raw_dir, run_id)
    rows, rejections, missing = classify_quotes(quotes, listings, datetime.now(timezone.utc), calendar)
    observations = flag_observations(rows, policy)
    selected = select_history_symbols(observations, policy)
    by_symbol = {r['symbol']: r for r in rows}
    for symbol in ([] if scan_only else selected):
        row = by_symbol[symbol]
        try:
            capture = history_capture(module.yf, row, raw_dir, run_id, calendar)
            row['hourly_confirmation'] = review(capture, policy, calendar,
                                                 timestamp(capture['fetched_at']) - timedelta(minutes=15))
            row['hourly_confirmation'] = recheck_gaps(
                module.yf, capture, row['hourly_confirmation'], row, raw_dir, run_id, policy, calendar)
        except Exception as exc:
            row['hourly_confirmation'] = {'status': 'WAIT', 'reasons': ['HISTORY_UNAVAILABLE'],
                                          'detail': f'{type(exc).__name__}: {exc}'}
        print(json.dumps({'phase': 'hourly_review', 'symbol': symbol,
                          'status': row['hourly_confirmation']['status']}), flush=True)
        time.sleep(0.6)
    end = datetime.now(timezone.utc)
    active = sorted(rows, key=lambda r: (-r['value'], r['symbol']))[:50]
    counts = {'raw_quotes': len(quotes), 'official_common_listings': len(listings),
              'eligible_common': len(rows), 'daily_candidates': len(observations),
              'active50': len(active), 'history_selected': len(selected),
              'history_reviewed': sum(r['hourly_confirmation']['status'] == 'REVIEWED' for r in observations),
              'history_waiting': sum(r['hourly_confirmation']['status'] == 'WAIT' for r in observations),
              'all_three': sum(r['hourly_confirmation'].get('all_three_conditions_met') is True for r in observations),
              'missing_daily_volume_baseline': sum(r['daily_relative_volume_proxy'] is None for r in rows)}
    if digest(load(ROOT / 'scanner/policy-v1.json')) != before or any(
            hashlib.sha256((ROOT / 'rules' / name).read_bytes()).hexdigest() != sha for name, sha in rule_hashes.items()):
        raise RuntimeError('Rules or scanner policy changed during run')
    report = {'schema': 'stock-monitor-xiaosen-trial-v1', 'agent': 'opportunity',
              'status': 'COMPLETED_WITH_LIMITATIONS' if coverage['retrieval_completed'] and len(active) == 50 else 'PARTIAL',
              'provider': PROVIDER, 'software_checks': checks,
              'capture_start': start.isoformat(), 'capture_end': end.isoformat(),
              'policy_sha256': before, 'trade_rule_sha256': rule_hashes,
              'order_authorized': False, 'schedule_changed': False,
              'scan_only': scan_only, 'selected_history_symbols': selected,
              'coverage': {**coverage, 'scope': 'Yahoo US positive-volume equities on NASDAQ/NYSE/AMEX; official common-stock verification',
                           'directory_symbols_not_in_quotes': missing, 'rejections': rejections},
              'counts': counts, 'active50': active, 'observations': observations,
              'all_eligible_quotes': rows, 'raw_directory': str(raw_dir.relative_to(ROOT)),
              'limitations': [
                  '分批取得，並非同一瞬間完整市場快照；報價時間逐股列出，擷取時間不等於行情時間。',
                  '此榜涵蓋來源可取得並經官方名錄核對的普通股；名錄未匹配、缺失、零成交、過期或錯誤行情不會冒充已完成覆蓋。',
                  '成交額為普通股常規時段報價 × 回報成交股數的估算，不是逐筆成交金額總和；不含 ETF、外匯及 OTC。',
                  '日放量初篩 = 回報日成交量 / Yahoo averageDailyVolume10Day；供應商代理定義不等於已確認的同時段小時量比。缺基準列為未知。',
                  '門檻沿用既有 1.5 倍日量或 ±3% 日漲跌；每輪最多優先 6 隻，其他股票保留未覆核狀態。',
                  '小時覆核使用已完成正規時段完整小時線：20 日同時段量比、前 20 小時波幅，以及既定 RSI14/MACD/DMA；未來趨勢未獲保證。',
                  'Yahoo 小時價採未調整資料；如區間有拆股會等待核對；行情綜合成交量權限及實際交付延遲未獨立證實。',
                  '本輪是歷史觀察試行；沒有改規則、產生訂單、觸發新聞交接或新增排程。']}
    destination = ROOT / 'reports' / run_id
    save(destination.with_suffix('.json'), report)
    destination.with_suffix('.html').write_text(render_report(report), encoding='utf-8')
    latest = ROOT / 'tools/stock-monitor/latest-trial.json'
    temporary = latest.with_suffix('.tmp')
    temporary.write_text(json.dumps({'report': str(destination.with_suffix('.json'))}), encoding='utf-8')
    temporary.replace(latest)
    print(json.dumps({'status': report['status'], 'counts': counts, 'coverage_completed': coverage['retrieval_completed'],
                      'report': str(destination.with_suffix('.html')), 'json': str(destination.with_suffix('.json'))}), flush=True)
    return 0 if report['status'] == 'COMPLETED_WITH_LIMITATIONS' else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-only', action='store_true', help='Discover stocks; leave hourly reviews to Chart Analyst')
    args = parser.parse_args()
    try:
        return run(scan_only=args.scan_only)
    except Exception as exc:
        print(json.dumps({'status': 'BLOCKED', 'order_authorized': False,
                          'error': f'{type(exc).__name__}: {exc}'}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
