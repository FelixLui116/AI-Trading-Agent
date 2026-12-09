"""Generate the office ranking from a saved Xiaosen scan or ranked screener response."""
import argparse
import json
import math
import csv
import re
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from trading_team.agents import timestamp
from trading_team.tradingview import calendar_for
from trading_team.market_scanner import confirm_history
from scanner.news_handoff import queue_ranking

ROOT = Path(__file__).resolve().parent.parent
EXCHANGES = {'NASDAQ', 'NYSE', 'AMEX'}
COMMON_NAME = re.compile(r'\b(?:common (?:stock|shares?)|ordinary (?:stock|shares?))\b', re.I)
OTHER_SECURITY = re.compile(r'\b(?:depositary|depository|preferred|units?|warrants?|rights?|notes?|debentures?|fund|trust units?)\b', re.I)


def listed_common_symbols(directory):
    symbols = set()
    for filename, column in (('nasdaqlisted-office.txt', 'Symbol'), ('otherlisted-office.txt', 'ACT Symbol')):
        with (directory / filename).open(encoding='utf-8-sig', newline='') as handle:
            for record in csv.DictReader(handle, delimiter='|'):
                name = record.get('Security Name') or ''
                if (record.get('ETF') == 'N' and record.get('Test Issue') == 'N'
                        and record.get('NextShares', 'N') == 'N'
                        and COMMON_NAME.search(name) and not OTHER_SECURITY.search(name)):
                    symbols.add(record[column])
    return symbols


def build(source, histories=(), policy=None, calendar=None, common_symbols=None):
    direct = 'observations' not in source
    if direct and (source.get('success') is not True or source.get('partial')
                   or source['data'].get('partial') or source['data'].get('ignored_filters')):
        raise ValueError('Incomplete TradingView screener response')
    as_of = source.get('capture_end') or source['fetched_at']
    cutoff = timestamp(as_of)
    rows = source['data']['rows'] if direct else source['observations']
    ranked = {}
    for row in rows:
        if row.get('type') != 'stock' or row.get('exchange') not in EXCHANGES:
            continue
        specs = row.get('typespecs') or []
        explicitly_common = 'common' in specs
        directory_match = common_symbols is not None and row['symbol'].split(':', 1)[-1] in common_symbols
        if not explicitly_common and (direct or not directory_match):
            continue
        price, volume = row.get('close'), row.get('volume')
        if not all(isinstance(n, (int, float)) and math.isfinite(n) and n > 0 for n in (price, volume)):
            continue
        ticker = row['symbol']
        ranked[ticker] = dict(symbol=ticker, name=row.get('description') or ticker,
                              price=price, volume=volume, value=price * volume,
                              review=row.get('hourly_confirmation') or {'status': 'NOT_REVIEWED'})
    top = sorted(ranked.values(), key=lambda r: (-r['value'], r['symbol']))[:50]
    captures = {capture['request']['symbol']: capture for capture in sorted(
        histories, key=lambda capture: timestamp(capture['fetched_at']))}
    for row in top:
        capture = captures.get(row['symbol'])
        if capture:
            row['review'] = confirm_history(capture, policy, calendar)
        review = row['review']
        if review.get('status') != 'REVIEWED':
            row['review'] = {'status': review['status'], 'reasons': review.get('reasons', [])}
            continue
        bar_end = review['latest_complete_bar_end']
        row['review'] = {
            'status': 'REVIEWED',
            'bar_end': bar_end,
            'relative_volume': review['metrics']['relative_volume'],
            'volume_spike': review['hourly_volume_spike'],
            'range_ratio': review['hourly_range_ratio'],
            'abnormal_range': review['hourly_abnormal_range'],
            'momentum': review['momentum_conditions_met'],
        }
        if timestamp(bar_end) > cutoff:
            row['review'] = {'status': 'WAIT', 'reasons': ['BAR_AFTER_RANKING_SNAPSHOT']}
    return dict(as_of=as_of,
                scope=source.get('scope', 'TradingView 成交額篩選結果') if direct else '小森已保存掃描範圍',
                partial=not direct or len(top) < 50,
                rows=top)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--histories', type=Path, help='Saved TradingView OHLCV history bundle')
    parser.add_argument('--hosted', action='store_true', help='Also write the Sites source copy')
    parser.add_argument('--listing-directory', type=Path, help='Nasdaq Trader files for classifying saved scan rows')
    args = parser.parse_args()
    histories = json.loads(args.histories.read_text(encoding='utf-8-sig'))['captures'] if args.histories else ()
    policy = json.loads((ROOT / 'scanner/policy-v1.json').read_text(encoding='utf-8-sig'))
    calendar = calendar_for(datetime.now(timezone.utc))
    common = listed_common_symbols(args.listing_directory) if args.listing_directory else None
    result = build(json.loads(args.source.read_text(encoding='utf-8-sig')), histories, policy, calendar, common)
    if not result['rows']:
        parser.error('No eligible stocks in source')
    publish(result, args.source, hosted=args.hosted)


def publish(result, source, hosted=False):
    names = ('pixel-ai-office', 'pixel-ai-office-site') if hosted else ('pixel-ai-office',)
    for name in names:
        target = ROOT / 'sites' / name / 'dist' / 'active-stocks-data.js'
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent,
                                         suffix='.tmp', delete=False) as handle:
            temp = Path(handle.name)
            handle.write('window.ACTIVE_STOCKS = ' + json.dumps(result, ensure_ascii=True, allow_nan=False) + ';\n')
        try:
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    queue_ranking(result, source)


if __name__ == '__main__':
    main()
