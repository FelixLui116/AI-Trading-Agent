"""Fetch the previous US trading day's common-stock ranking and historical bars."""
import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from trading_team.agents import finite
from trading_team.alpaca_history import aggregate
from trading_team.tradingview import ROOT, load, session_for
from .sync_active_stocks import build, publish

HOST = 'api.massive.com'
EXCHANGES = {'XNAS': 'NASDAQ', 'XNYS': 'NYSE', 'XASE': 'AMEX'}


class BasicClient:
    def __init__(self, key):
        self.key = key
        self.next_request = 0.0

    def get(self, path, **params):
        url = f'https://{HOST}{path}' if path.startswith('/') else path
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc != HOST:
            raise ValueError('Unexpected Massive pagination host')
        if params:
            url += '?' + urlencode(params)
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 12.5
        with urlopen(Request(url, headers={'Authorization': f'Bearer {self.key}'}), timeout=30) as response:
            result = json.load(response)
        if result.get('status') != 'OK':
            raise ValueError('Massive response did not report OK')
        return result

    def rows(self, path, **params):
        seen = set()
        page = self.get(path, **params)
        yield from page.get('results', [])
        while (cursor := page.get('next_url')):
            if cursor in seen:
                raise ValueError('Repeated Massive pagination cursor')
            seen.add(cursor)
            page = self.get(cursor)
            yield from page.get('results', [])


def previous_session(now, calendar):
    day = now.astimezone(ZoneInfo(calendar['timezone'])).date() - timedelta(days=1)
    while session_for(day, calendar) is None:
        day -= timedelta(days=1)
    return day


def ranking_rows(reference, daily):
    stocks = {row['ticker']: row for row in reference
              if row.get('type') == 'CS' and row.get('active') is True
              and row.get('market') == 'stocks' and row.get('locale') == 'us'
              and row.get('currency_name', '').lower() == 'usd'
              and row.get('primary_exchange') in EXCHANGES}
    result = []
    for bar in daily:
        ticker = bar.get('T')
        stock = stocks.get(ticker)
        if not stock or not all(finite(bar.get(k)) and bar[k] > 0 for k in ('c', 'v')):
            continue
        exchange = EXCHANGES[stock['primary_exchange']]
        result.append(dict(symbol=f'{exchange}:{ticker}', exchange=exchange,
                           description=stock['name'], type='stock', typespecs=['common'],
                           close=bar['c'], volume=bar['v']))
    return result


def history(client, symbol, day, calendar):
    first = max(day - timedelta(days=95), day.replace(month=1, day=1))
    ticker = quote(symbol.split(':', 1)[1], safe='')
    raw = client.rows(f'/v2/aggs/ticker/{ticker}/range/30/minute/{first}/{day}',
                      adjusted='true', sort='asc', limit=50000)
    segments = ({**row, 't': datetime.fromtimestamp(row['t']/1000, timezone.utc).isoformat()}
                for row in raw)
    opened, closed = session_for(day, calendar)
    hours = aggregate(segments, calendar, closed)
    end_of_last_full_hour = opened + int((closed-opened).total_seconds() // 3600) * timedelta(hours=1)
    if not hours or hours[-1]['t'] != int((end_of_last_full_hour-timedelta(hours=1)).timestamp()):
        raise ValueError('Missing final complete hourly bar of requested trading day')
    return {'schema': 'massive-basic-ohlcv-capture-v1', 'provider': 'Massive Basic',
            'fetched_at': datetime.now(timezone.utc).isoformat(),
            'request': {'symbol': symbol, 'interval': '1h'},
            'response': {'success': True, 'symbol': symbol, 'interval': '1h', 'format': 'rows',
                         'count': len(hours), 'bars': hours,
                         'notice': 'Historical split-adjusted 30-minute bars aggregated within regular session.'}}


def save(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=True, allow_nan=False), encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    key = os.getenv('MASSIVE_API_KEY')
    if not key:
        parser.exit(2, 'Set MASSIVE_API_KEY in the local runtime environment.\n')
    now = datetime.now(timezone.utc)
    year = now.astimezone(ZoneInfo('America/New_York')).year
    try:
        calendar = load(ROOT / f'data/calendars/nasdaq-{year}.json')
        day = previous_session(now, calendar)
        client = BasicClient(key)
        destination = ROOT / 'data/raw'
        ranking_path = destination / f'massive-basic-ranking-{day}.json'
        history_path = destination / f'massive-basic-history-{day}.json'
        if ranking_path.exists():
            rank = load(ranking_path)
        else:
            reference = list(client.rows('/v3/reference/tickers', market='stocks', type='CS',
                                         active='true', date=str(day), limit=1000))
            daily = list(client.rows(f'/v2/aggs/grouped/locale/us/market/stocks/{day}',
                                     adjusted='true', include_otc='false'))
            rows = ranking_rows(reference, daily)
            if len(rows) < 50:
                raise ValueError('Fewer than 50 classified stocks in the grouped daily response')
            rank = {'success': True, 'fetched_at': datetime.now(timezone.utc).isoformat(),
                    'scope': f'Massive Basic · {day} 美股交易日收市榜',
                    'trading_date': str(day), 'data': {'rows': rows}}
            save(ranking_path, rank)
        bundle = load(history_path) if history_path.exists() else {'captures': [], 'issues': {}}
        captured = {item['request']['symbol'] for item in bundle['captures']}
        for row in build(rank)['rows']:
            symbol = row['symbol']
            if symbol not in captured:
                try:
                    bundle['captures'].append(history(client, symbol, day, calendar))
                    bundle['issues'].pop(symbol, None)
                except HTTPError as error:
                    bundle['issues'][symbol] = f'HTTP {error.code}'
                    if error.code in (401, 403, 429):
                        save(history_path, bundle)
                        break
                except (URLError, ValueError, KeyError) as error:
                    bundle['issues'][symbol] = type(error).__name__
                save(history_path, bundle)
        result = build(rank, bundle['captures'], load(ROOT / 'scanner/policy-v1.json'), calendar)
        for row in result['rows']:
            if row['symbol'] in bundle['issues'] and row['review']['status'] == 'NOT_REVIEWED':
                row['review'] = {'status': 'WAIT', 'reasons': [bundle['issues'][row['symbol']]]}
        publish(result, ranking_path)
        print(json.dumps({'trading_date': str(day), 'ranking': str(ranking_path), 'history': str(history_path),
                          'history_captures': len(bundle['captures']), 'issues': bundle['issues']}, ensure_ascii=True))
    except HTTPError as error:
        parser.exit(2, f'Massive HTTP {error.code}\n')
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f'Massive run unavailable: {type(error).__name__}. Check the calendar and local settings.\n')


if __name__ == '__main__':
    main()
