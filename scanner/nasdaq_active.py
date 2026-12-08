"""Rank a captured Nasdaq stock download against official listing directories."""
import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .sync_active_stocks import COMMON_NAME, OTHER_SECURITY, build


def read_listing(path, nasdaq):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        records = list(csv.DictReader(handle, delimiter='|'))
    result = {}
    exchange_codes = {'N': 'NYSE', 'A': 'AMEX', 'P': 'NYSEARCA', 'Z': 'BATS', 'V': 'IEX'}
    for row in records:
        name = row.get('Security Name') or ''
        if (row.get('ETF') != 'N' or row.get('Test Issue') != 'N'
                or row.get('NextShares', 'N') != 'N'
                or not COMMON_NAME.search(name) or OTHER_SECURITY.search(name)):
            continue
        exchange = 'NASDAQ' if nasdaq else exchange_codes.get(row.get('Exchange'))
        if exchange not in ('NASDAQ', 'NYSE', 'AMEX'):
            continue
        symbol = row['Symbol' if nasdaq else 'ACT Symbol']
        result[symbol] = exchange
    return result


def make_ranking(download, timecheck, listings, acquired_at):
    if download.get('status', {}).get('rCode') != 200 or timecheck.get('status', {}).get('rCode') != 200:
        raise ValueError('Nasdaq source failure')
    raw = download['data']['rows']
    if len(raw) != int(timecheck['data']['totalrecords']):
        raise ValueError('Download and coverage metadata differ')
    by_symbol = {row['symbol']: row for row in raw}
    if len(by_symbol) != len(raw):
        raise ValueError('Duplicate Nasdaq symbols')
    for row in timecheck['data']['table']['rows']:
        if row['lastsale'] != by_symbol[row['symbol']]['lastsale']:
            raise ValueError('Price-date check differs from downloaded snapshot')
    excluded = Counter()
    rows = []
    for row in raw:
        exchange = listings.get(row['symbol'])
        if exchange is None:
            excluded['not_verified_listed_common'] += 1
            continue
        try:
            price = float(row['lastsale'].replace('$', '').replace(',', ''))
            volume = float(str(row['volume']).replace(',', ''))
        except (ValueError, TypeError, KeyError):
            excluded['missing_price_or_volume'] += 1
            continue
        rows.append({'symbol': exchange+':'+row['symbol'], 'exchange': exchange,
                     'description': row['name'], 'type': 'stock', 'typespecs': ['common'],
                     'close': price, 'volume': volume})
    source = {'success': True, 'fetched_at': acquired_at,
              'scope': 'Nasdaq 全下載清單經官方名錄核對的普通股', 'data': {'rows': rows}}
    result = build(source)
    result.update(provider='Nasdaq public screener + Nasdaq Trader directories',
                  reported_price_date=timecheck['data'].get('asof'),
                  raw_record_count=len(raw), eligible_record_count=len(rows),
                  excluded=dict(excluded), volume_session_verified=False,
                  ranking_provisional=True,
                  coverage_note='Source download covered; reported prices are dated, volume session unverified. All hourly reviews pending.')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', required=True, type=Path)
    parser.add_argument('--timecheck', required=True, type=Path)
    parser.add_argument('--nasdaqlisted', required=True, type=Path)
    parser.add_argument('--otherlisted', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    listings = read_listing(args.nasdaqlisted, True)
    listings.update(read_listing(args.otherlisted, False))
    result = make_ranking(json.loads(args.download.read_text(encoding='utf-8-sig')),
                          json.loads(args.timecheck.read_text(encoding='utf-8-sig')),
                          listings, datetime.now(timezone.utc).isoformat())
    if len(result['rows']) < 30:
        raise ValueError('Fewer than 30 eligible records')
    with args.output.open('x', encoding='utf-8') as handle:
        json.dump(result, handle, ensure_ascii=True, indent=2, allow_nan=False)
    print(json.dumps({key: result[key] for key in ('reported_price_date','raw_record_count','eligible_record_count','excluded')}))
    for i, row in enumerate(result['rows'][:30], 1):
        print(f"{i:2} {row['symbol']:15} {row['value']/1e9:8.3f} billion USD")


if __name__ == '__main__':
    main()
