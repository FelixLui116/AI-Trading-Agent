"""Read delayed, consolidated MU history using Alpaca market-data credentials."""
import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .agents import finite, timestamp
from .tradingview import ROOT, calendar_for, calendar_years, load, normalize_capture, session_for


def aggregate(rows, calendar, cutoff):
    """Pair complete 30-minute segments from the same regular session."""
    half = timedelta(minutes=30)
    zone = ZoneInfo(calendar['timezone'])
    segments = {}
    for row in rows:
        start = timestamp(row['t'])
        session = session_for(start.astimezone(zone).date(), calendar)
        if not session or not session[0] <= start < session[1]:
            continue
        if (start - session[0]) % half or start + half > min(session[1], cutoff):
            continue
        if start in segments:
            raise ValueError('Duplicate Alpaca segment')
        if any(not finite(row[k]) for k in ('o', 'h', 'l', 'c', 'v')):
            raise ValueError('Invalid Alpaca OHLCV')
        if not 0 < row['l'] <= min(row['o'], row['c']) <= max(row['o'], row['c']) <= row['h'] or row['v'] < 0:
            raise ValueError('Inconsistent Alpaca OHLCV')
        segments[start] = row
    hours = []
    for start, first in sorted(segments.items()):
        opened, closed = session_for(start.astimezone(zone).date(), calendar)
        if (start - opened) % timedelta(hours=1) or start + timedelta(hours=1) > min(closed, cutoff):
            continue
        second = segments.get(start + half)
        if second is None:
            continue
        hours.append(dict(t=int(start.timestamp()), o=first['o'], c=second['c'],
                          h=max(first['h'], second['h']), l=min(first['l'], second['l']),
                          v=first['v'] + second['v']))
    return hours


def fetch_capture(calendar):
    key = os.environ.get('APCA_API_KEY_ID')
    secret = os.environ.get('APCA_API_SECRET_KEY')
    if not key or not secret:
        raise ValueError('Set APCA_API_KEY_ID and APCA_API_SECRET_KEY in the runtime environment')
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=16)
    start = max(cutoff - timedelta(days=90), datetime(min(calendar_years(calendar)), 1, 2, tzinfo=timezone.utc))
    query = dict(timeframe='30Min', start=start.isoformat(), end=cutoff.isoformat(),
                 feed='sip', adjustment='split', limit=10000)
    rows, tokens = [], set()
    while True:
        request = Request('https://data.alpaca.markets/v2/stocks/MU/bars?' + urlencode(query),
                          headers={'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret})
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
        if result.get('symbol') != 'MU':
            raise ValueError('Unexpected Alpaca symbol')
        rows.extend(result.get('bars') or [])
        token = result.get('next_page_token')
        if not token:
            break
        if token in tokens or len(tokens) >= 10:
            raise ValueError('Incomplete Alpaca pagination')
        tokens.add(token)
        query['page_token'] = token
    bars = aggregate(rows, calendar, cutoff)
    return {'schema': 'alpaca-sip-ohlcv-capture-v1', 'provider': 'Alpaca SIP',
            'fetched_at': datetime.now(timezone.utc).isoformat(),
            'request': {'symbol': 'NASDAQ:MU', 'interval': '1h'},
            'response': {'success': True, 'symbol': 'NASDAQ:MU', 'interval': '1h',
                         'format': 'rows', 'count': len(bars), 'bars': bars,
                         'notice': 'Delayed SIP; split-adjusted; paired regular-session 30-minute bars.'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        calendar = calendar_for(datetime.now(timezone.utc))
        capture = fetch_capture(calendar)
        snapshot, summary = normalize_capture(capture, calendar)
        if not snapshot['complete_history_verified'] or len(snapshot['bars']) < 251:
            raise ValueError('Incomplete history or fewer than 251 full hourly bars')
        with args.output.open('x', encoding='utf-8') as handle:
            json.dump(capture, handle, allow_nan=False)
        print(json.dumps(summary, ensure_ascii=True))
    except HTTPError as error:
        parser.exit(2, f'Alpaca HTTP {error.code}\n')
    except (URLError, OSError, ValueError, KeyError) as error:
        parser.exit(2, f'Alpaca data unavailable: {error}\n')


if __name__ == '__main__':
    main()
