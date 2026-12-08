"""Artificial offline fixture. These are NOT MU historical market prices."""
import math
from datetime import datetime, timedelta, timezone


def make_demo():
    sessions, bars = {}, []
    day = datetime(2026, 7, 1, tzinfo=timezone.utc)
    index, previous = 0, 100.0
    while len(bars) < 275:
        if day.weekday() < 5:
            # Deliberately synthetic weekday calendar: not exchange-verified.
            opened = day.replace(hour=13, minute=30)
            key = day.date().isoformat()
            sessions[key] = {'open': opened.isoformat(), 'close': (opened+timedelta(hours=6, minutes=30)).isoformat()}
            for slot in range(6):
                if len(bars) >= 275:
                    break
                end = opened+timedelta(hours=slot+1)
                close = 100 + index*0.015 + math.sin(index*0.6)*0.8
                bars.append({'start': (end-timedelta(hours=1)).isoformat(),
                             'end': end.isoformat(), 'received_at': end.isoformat(),
                             'session_date': key, 'slot': slot, 'open': previous,
                             'high': max(previous, close)+0.2, 'low': min(previous, close)-0.2,
                             'close': close, 'volume': 100000 if index < 274 else 180000})
                previous = close
                index += 1
        day += timedelta(days=1)
    snapshot = {'symbol': 'NASDAQ:MU', 'synthetic': True,
                'source': 'ARTIFICIAL_TEST_FIXTURE_NOT_MARKET_DATA',
                'as_of': bars[-1]['end'], 'sessions': sessions, 'bars': bars,
                'complete_history_verified': True, 'news': [], 'social': []}
    account = {'account_id': 'SYNTHETIC-TEST-ONLY', 'status': 'initialized',
               'mode': 'simulation_only', 'base_currency': 'USD', 'equity': 100000,
               'day_start_equity': 100000, 'day_pnl': 0, 'gross_notional': 0,
               'open_stop_risk': 0, 'group_stop_risk': 0, 'entries_today': 0,
               'positions': [], 'pending_orders': [],
               'session_date': bars[-1]['session_date'], 'valuation_as_of': snapshot['as_of']}
    return snapshot, account
