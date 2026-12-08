"""US-market watchlist from captured TradingView screens and bounded OHLCV review.

No network credentials, order routing, account changes or rule activation.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import mean

from .agents import OpportunityScanner, conditions, digest, finite, timestamp, validate_snapshot
from .tradingview import load, normalize_capture

ROOT = Path(__file__).resolve().parent.parent
CHANNELS = ('volume_spike', 'price_up', 'price_down')


def validate_policy(policy):
    if (policy['purpose'] != 'observation_only_not_trade_rules'
            or policy['execution_authority'] != 'none' or policy['automatic_parameter_changes'] is not False
            or policy['market'] != 'america' or policy['instrument_types'] != ['stock']):
        raise ValueError('Only read-only US-stock observation policies supported')
    for value in (policy['discovery']['daily_relative_volume_min'],
                  policy['discovery']['daily_abs_change_percent_min'],
                  policy['history_review']['hour_volume_multiple'],
                  policy['history_review']['hour_range_multiple']):
        if not finite(value) or value <= 0:
            raise ValueError('Invalid scanner threshold')
    # Momentum conditions below implement this specific indicator contract.
    supported = {'rsi': {'period': 14, 'smoothing': 'Wilder', 'flat_series_value': 50},
                 'macd': {'fast_ema': 12, 'slow_ema': 26, 'signal_ema': 9},
                 'dma': {'fast_sma': 10, 'slow_sma': 50, 'signal_sma': 10}}
    if any(policy['indicators'][key] != value for key, value in supported.items()):
        raise ValueError('Changed momentum indicator contract requires an explicit adapter')
    if (not isinstance(policy['history_review']['max_symbols_per_run'], int)
            or not 1 <= policy['history_review']['max_symbols_per_run'] <= 50
            or not isinstance(policy['history_review']['hour_range_baseline_bars'], int)
            or policy['history_review']['hour_range_baseline_bars'] < 1):
        raise ValueError('Invalid review budget or range baseline')


def expected_filters(channel, policy):
    d = policy['discovery']
    return {'volume_spike': {'relative_volume_10d_calc': [d['daily_relative_volume_min'], None]},
            'price_up': {'change': [d['daily_abs_change_percent_min'], None]},
            'price_down': {'change': [None, -d['daily_abs_change_percent_min']]}}[channel]


def passes_filters(row, filters):
    for field, bounds in filters.items():
        if not isinstance(bounds, list) or len(bounds) != 2:
            return False
        value = row.get(field)
        if (not finite(value) or (bounds[0] is not None and value < bounds[0])
                or (bounds[1] is not None and value > bounds[1])):
            return False
    return True


def snapshot_momentum(row):
    rsi, macd, signal = (row.get(k) for k in ('RSI|60', 'MACD.macd|60', 'MACD.signal|60'))
    if not all(finite(v) for v in (rsi, macd, signal)) or not 0 <= rsi <= 100:
        return 'UNKNOWN'
    if 50 <= rsi <= 70 and macd > signal:
        return 'LONG_SNAPSHOT_ONLY'
    if 30 <= rsi <= 50 and macd < signal:
        return 'SHORT_SNAPSHOT_ONLY'
    return 'UNCONFIRMED'


def collect_observations(bundle, policy):
    validate_policy(policy)
    if bundle.get('schema') != 'tradingview-market-scan-bundle-v1':
        raise ValueError('Unknown market capture bundle')
    observations, channel_stats = {}, {}
    rejected = Counter()
    for channel in CHANNELS:
        pages = [page for page in bundle['pages'] if page['channel'] == channel]
        invalid, matched = 0, 0
        filters_ignored = set()
        completed = False
        previous_cursor = None
        previous_min_volume = None
        for index, page in enumerate(pages):
            request, response = page['request'], page['response']
            data = response.get('data', {})
            acquired = timestamp(page['fetched_at'])
            if (request.get('market') != 'america' or request.get('symbol_types') != ['stock']
                    or request.get('symbolset')):
                raise ValueError('Capture is not a US market-wide stock screen')
            if not all(request.get('filters', {}).get(k) == v for k, v in expected_filters(channel, policy).items()):
                raise ValueError('Capture filters differ from fixed scanner policy')
            if set(request.get('filters', {})) - set(expected_filters(channel, policy)) - {'volume'}:
                raise ValueError('Unexpected extra filter narrows market coverage')
            if request.get('sort_by') != 'volume' or request.get('sort_order') != 'desc':
                raise ValueError('Volume cursor requires descending volume sort')
            ignored = set(data.get('ignored_filters', [])) | set(response.get('ignored_filters', []))
            filters_ignored.update(ignored)
            if response.get('success') is not True or response.get('partial') or data.get('partial'):
                invalid += 1
                continue
            rows = data.get('rows')
            if not isinstance(rows, list):
                invalid += 1
                continue
            # Inclusive volume cursor deliberately overlaps page boundaries.
            cursor = request.get('filters', {}).get('volume')
            if index and (not cursor or cursor[0] != 1 or not finite(cursor[1])
                          or cursor[1] != previous_min_volume
                          or (previous_cursor is not None and cursor[1] >= previous_cursor)):
                invalid += 1
            if index == 0 and cursor not in (None, [1, None]):
                invalid += 1
            if cursor:
                previous_cursor = cursor[1]
            required = {k: v for k, v in request.get('filters', {}).items() if k not in ignored}
            for row in rows:
                if not isinstance(row, dict):
                    rejected['INVALID_ROW'] += 1
                    invalid += 1
                    continue
                if not passes_filters(row, required):
                    rejected['LOCAL_FILTER_MISMATCH'] += 1
                    invalid += 1
                    continue
                # Ignored conditions are still rechecked locally; never certify them.
                if not passes_filters(row, request.get('filters', {})):
                    rejected['IGNORED_FILTER_LOCAL_REJECT'] += 1
                    continue
                if (not isinstance(row.get('symbol'), str) or ':' not in row['symbol']
                        or not finite(row.get('close')) or row['close'] <= 0
                        or not finite(row.get('volume')) or row['volume'] < policy['minimum_reported_volume']):
                    rejected['INVALID_OR_INACTIVE_SECURITY'] += 1
                    continue
                matched += 1
                symbol = row['symbol']
                existing = observations.get(symbol)
                channels = set(existing['discovery_channels'] if existing else []) | {channel}
                if existing is None or acquired >= timestamp(existing['observed_at']):
                    observations[symbol] = {**row, 'observed_at': page['fetched_at'],
                                            'discovery_channels': sorted(channels)}
                else:
                    existing['discovery_channels'] = sorted(channels)
            positive_volumes = [r.get('volume') for r in rows if isinstance(r, dict)
                                and finite(r.get('volume')) and r['volume'] >= 1]
            previous_min_volume = min(positive_volumes) if positive_volumes else None
            total = data.get('totalCount')
            if not isinstance(total, int) or total < len(rows):
                invalid += 1
            if isinstance(total, int) and total == len(rows) and (len(rows) < request['limit'] or not positive_volumes):
                completed = index == len(pages)-1
        channel_stats[channel] = {'page_count': len(pages), 'matched_observations_before_dedup': matched,
                                  'first_reported_count': pages[0]['response'].get('data', {}).get('totalCount') if pages else None,
                                  'last_page_rows': len(pages[-1]['response'].get('data', {}).get('rows', [])) if pages else 0,
                                  'ignored_filters': sorted(filters_ignored), 'invalid_pages_or_rows': invalid,
                                  'retrieval_completed': bool(pages) and completed and not invalid and not filters_ignored}
    rows = []
    for symbol, row in observations.items():
        volume_alert = finite(row.get('relative_volume_10d_calc')) and row['relative_volume_10d_calc'] >= policy['discovery']['daily_relative_volume_min']
        price_alert = finite(row.get('change')) and abs(row['change']) >= policy['discovery']['daily_abs_change_percent_min']
        row['daily_volume_alert'] = volume_alert
        row['daily_price_move_alert'] = price_alert
        row['snapshot_momentum'] = snapshot_momentum(row)
        change = row.get('change')
        row['price_direction'] = ('up' if change > 0 else 'down' if change < 0 else 'flat') if finite(change) else 'unknown'
        aligned = (row['price_direction'] == 'up' and row['snapshot_momentum'] == 'LONG_SNAPSHOT_ONLY'
                   or row['price_direction'] == 'down' and row['snapshot_momentum'] == 'SHORT_SNAPSHOT_ONLY')
        row['priority_score'] = int(volume_alert) + int(price_alert) + int(aligned)
        row['data_quality_flags'] = []
        if row.get('exchange') == 'OTC':
            row['data_quality_flags'].append('OTC')
        if row['close'] < policy['history_review']['priority_min_price']:
            row['data_quality_flags'].append('LOW_PRICE')
        if row['volume'] < policy['history_review']['priority_min_daily_volume']:
            row['data_quality_flags'].append('LOW_REPORTED_VOLUME')
        if finite(row.get('relative_volume_10d_calc')) and row['relative_volume_10d_calc'] > 50:
            row['data_quality_flags'].append('EXTREME_RELATIVE_VOLUME_REQUIRES_REVIEW')
        if finite(row.get('change')) and abs(row['change']) > 100:
            row['data_quality_flags'].append('EXTREME_PRICE_CHANGE_REQUIRES_REVIEW')
        row['timeliness'] = 'PROVIDER_BAR_TIME_AND_DELAY_UNVERIFIED'
        row['order_authorized'] = False
        row['hourly_confirmation'] = {'status': 'NOT_REVIEWED'}
        rows.append(row)
    rows.sort(key=lambda r: (-r['priority_score'], -r['volume']*r['close'], r['symbol']))
    return rows, channel_stats, dict(rejected)


def select_history_symbols(rows, policy):
    p = policy['history_review']
    return [row['symbol'] for row in rows if row.get('exchange') in p['priority_exchanges']
            and row['close'] >= p['priority_min_price'] and row['volume'] >= p['priority_min_daily_volume']][:p['max_symbols_per_run']]


def confirm_history(capture, policy, calendar):
    symbol = capture['request']['symbol']
    try:
        snapshot, quality = normalize_capture(capture, calendar, expected_symbol=symbol)
        validation_rules = {'scope': {'symbol': symbol}, 'indicators': policy['indicators'], 'data': policy['data']}
        errors = validate_snapshot(snapshot, validation_rules)
        scan = OpportunityScanner().run(snapshot, validation_rules, errors)
        if scan['status'] != 'READY':
            return {'status': 'WAIT', 'reasons': scan['reasons'], 'quality': quality}
        bars = snapshot['bars']
        n = policy['history_review']['hour_range_baseline_bars']
        if len(bars) < n+1:
            return {'status': 'WAIT', 'reasons': ['RANGE_BASELINE_MISSING'], 'quality': quality}
        base_range = mean(b['high']-b['low'] for b in bars[-n-1:-1])
        if base_range <= 0:
            return {'status': 'WAIT', 'reasons': ['ZERO_RANGE_BASELINE'], 'quality': quality}
        ratio = (bars[-1]['high']-bars[-1]['low'])/base_range
        checks = {direction: conditions(scan['metrics'], scan['prior_metrics']['histogram'], direction)
                  for direction in ('long', 'short')}
        momentum = {}
        for direction, direction_checks in checks.items():
            momentum[direction] = bool(direction_checks and all(v for k, v in direction_checks.items() if k != 'volume'))
        volume_alert = scan['metrics']['relative_volume'] >= policy['history_review']['hour_volume_multiple']
        price_alert = ratio >= policy['history_review']['hour_range_multiple']
        confirmed = volume_alert and price_alert and any(momentum.values())
        return {'status': 'REVIEWED', 'reasons': [], 'latest_complete_bar_end': bars[-1]['end'],
                'captured_at': snapshot['as_of'], 'usable_bars': len(bars), 'metrics': scan['metrics'],
                'hourly_volume_spike': volume_alert, 'hourly_range_ratio': ratio,
                'hourly_abnormal_range': price_alert, 'momentum_checks': checks,
                'momentum_conditions_met': momentum, 'all_three_conditions_met': confirmed,
                'order_authorized': False,
                'limitation': 'Closed-bar historical observation only, not a new-entry trigger or proof of future trend continuation.',
                'quality': quality}
    except (ValueError, KeyError, TypeError, OverflowError) as error:
        return {'status': 'WAIT', 'reasons': ['HISTORY_IMPORT_FAILED'], 'detail': str(error)}


def build_market_report(bundle, policy, history_bundle, calendar):
    before = digest(policy)
    rows, coverage, rejected = collect_observations(bundle, policy)
    selected = select_history_symbols(rows, policy)
    histories = {}
    if history_bundle.get('schema') != 'tradingview-history-bundle-v1':
        raise ValueError('Unknown historical bundle schema')
    for capture in history_bundle.get('captures', []):
        symbol = capture.get('request', {}).get('symbol')
        if symbol in histories:
            raise ValueError('Duplicate history capture for one symbol')
        histories[symbol] = capture
    for row in rows:
        if row['symbol'] in selected:
            capture = histories.get(row['symbol'])
            row['hourly_confirmation'] = confirm_history(capture, policy, calendar) if capture else {
                'status': 'WAIT', 'reasons': ['SELECTED_HISTORY_NOT_AVAILABLE']}
    times = sorted(page['fetched_at'] for page in bundle['pages'])
    reviewed = [r for r in rows if r['hourly_confirmation']['status'] == 'REVIEWED']
    report = {'schema': 'market-opportunity-report-v1', 'agent': 'opportunity',
              'mode': 'market_watchlist_only', 'policy_version': policy['policy_version'],
              'policy_sha256': before, 'market_capture_sha256': digest(bundle),
              'history_capture_sha256': digest(history_bundle),
              'capture_start': times[0] if times else None, 'capture_end': times[-1] if times else None,
              'scope': 'TradingView america stock universe, positive reported volume; OTC included and labelled',
              'coverage': coverage, 'all_discovery_channels_retrieved': all(v['retrieval_completed'] for v in coverage.values()),
              'atomic_market_snapshot': False,
              'counts': {'unique_observations': len(rows), 'history_selected': len(selected),
                         'history_reviewed': len(reviewed),
                         'history_waiting': sum(r['hourly_confirmation']['status'] == 'WAIT' for r in rows),
                         'not_reviewed': sum(r['hourly_confirmation']['status'] == 'NOT_REVIEWED' for r in rows),
                         'all_three_hourly_conditions_met': sum(r['hourly_confirmation'].get('all_three_conditions_met') is True for r in rows)},
              'local_rejections': rejected, 'selected_history_symbols': selected,
              'warnings': ['DISCOVERY_IS_DAILY_PROXY_NOT_EXHAUSTIVE_HOURLY_SCREEN',
                           'PAGINATED_NON_ATOMIC_MARKET_DATA', 'MOST_SYMBOLS_NOT_HISTORICALLY_REVIEWED',
                           'FEED_TIMELINESS_AND_VOLUME_COVERAGE_UNVERIFIED',
                           'NEW_MARKET_SYMBOLS_NOT_AUTHORIZED_FOR_TRADING'],
              'order_authorized': False, 'schedule_enabled': False, 'observations': rows}
    if digest(policy) != before:
        raise RuntimeError('Scanner policy changed during analysis')
    return report


def render_markdown(report):
    c = report['counts']
    lines = ['# 美股全市場機會掃描', '',
             f"擷取區間 UTC：{report['capture_start']} 至 {report['capture_end']}", '',
             '範圍：TradingView 美股 stock 市場，納入有回報成交量的股票，包括 OTC；非單一 MU 自選清單。', '',
             '初篩觀察參數：日相對成交量 ≥ 1.5，或當日漲幅 ≥ 3%，或當日跌幅 ≤ −3%。這些是獨立觀察參數，沒有改動交易規則。', '',
             f"去重後觀察標的：**{c['unique_observations']}**。優先查歷史：{c['history_selected']}；成功覆核：{c['history_reviewed']}；等待資料：{c['history_waiting']}；未覆核：{c['not_reviewed']}。", '',
             f"三條初篩通道均讀至末批：{'是' if report['all_discovery_channels_retrieved'] else '否，覆蓋不完整'}。分批期間行情會變動，並非同一瞬間的完整市場快照。", '',
             '| 初篩通道 | 批次數 | 讀至末批且校驗通過 |', '|---|---:|---|']
    for channel, stats in report['coverage'].items():
        lines.append(f"| {channel} | {stats['page_count']} | {'是' if stats['retrieval_completed'] else '否'} |")
    lines += ['', '## 優先歷史覆核', '',
              '此表是資料及條件核對結果，不是買賣推薦。日相對量與同時段小時相對量定義不同。', '',
              '| 股票 | 狀態 | 完整小時同時段量比 | 小時波幅倍數 | 動能條件 | 三項全符 |', '|---|---|---:|---:|---|---|']
    for row in report['observations']:
        h = row['hourly_confirmation']
        if h['status'] == 'NOT_REVIEWED':
            continue
        vol = h.get('metrics', {}).get('relative_volume')
        span = h.get('hourly_range_ratio')
        momentum = '/'.join(k for k, v in h.get('momentum_conditions_met', {}).items() if v) or '未確認'
        state = h['status'] + (': '+', '.join(h['reasons']) if h.get('reasons') else '')
        lines.append(f"| {row['symbol']} | {state} | {f'{vol:.2f}' if finite(vol) else '—'} | {f'{span:.2f}' if finite(span) else '—'} | {momentum} | {'是' if h.get('all_three_conditions_met') else '否／未確認'} |")
    lines += ['', '## 使用界限', '',
              '- 初篩是每日量價異動的聯集，不能保證找齊每一隻僅小時線突然放量的股票。',
              '- 小時確認：本小時成交量／過去 20 日同時段均量 ≥ 1.5；本小時高低波幅／前 20 根完整小時平均波幅 ≥ 2；動能用固定 RSI、MACD、DMA 條件。',
              '- 僅優先覆核主要交易所、股價至少 USD 5、當日量至少 500,000 股的前 6 隻。其他標的仍在完整 JSON 中，未確認不等於不符合。',
              '- 歷史不足、缺線、來源或時段異常時標示等待；不補造行情。動能符合不保證未來趨勢延續。',
              '- 日內篩選器數值可能來自尚未完成 K 線，所以只能作初篩；歷史覆核使用已完成 K 線。',
              '- 未更改 MU 交易規則，沒有對新股票下單的授權；沒有產生訂單、回測績效或啟動定時刷新。',
              '- 雙擊 run_market_scan.cmd 只重算本次已保存的市場資料，不會自動下載新行情。']
    return '\n'.join(lines)+'\n'


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Market-wide observation scan from saved TradingView captures; never submits orders.')
    parser.add_argument('--capture', type=Path, default=ROOT/'data/raw/tradingview-market-scan-20261028.json')
    parser.add_argument('--histories', type=Path, default=ROOT/'data/raw/tradingview-market-histories-20261028.json')
    parser.add_argument('--policy', type=Path, default=ROOT/'scanner/policy-v1.json')
    parser.add_argument('--calendar', type=Path, default=ROOT/'data/calendars/nasdaq-2026.json')
    parser.add_argument('--save-prefix')
    args = parser.parse_args()
    try:
        report = build_market_report(load(args.capture), load(args.policy), load(args.histories), load(args.calendar))
        rendered = render_markdown(report)
        if args.save_prefix:
            stem = args.save_prefix
            if not stem or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in stem):
                raise ValueError('Invalid output filename stem')
            targets = [ROOT/'reports'/f'{stem}.json', ROOT/'reports'/f'{stem}.md']
            if any(path.exists() for path in targets):
                raise ValueError('Report exists; use a new save prefix')
            targets[0].parent.mkdir(parents=True, exist_ok=True)
            with targets[0].open('x', encoding='utf-8') as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            with targets[1].open('x', encoding='utf-8') as handle:
                handle.write(rendered)
        print(rendered)
        return 0
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
        print(json.dumps({'status': 'BLOCKED', 'order_authorized': False, 'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
