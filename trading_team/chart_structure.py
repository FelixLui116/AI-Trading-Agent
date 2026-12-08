"""Auditable, local-window chart observations and unapproved scenario price drafts.

Never supplies executable candidates or relaxes the existing full-history gate.
"""
from statistics import mean
from datetime import timedelta

from .agents import digest, finite, timestamp


def atr_estimate(bars, period):
    ranges = [max(b['high']-b['low'], abs(b['high']-a['close']), abs(b['low']-a['close']))
              for a, b in zip(bars, bars[1:])]
    if len(ranges) < period:
        return None
    value = mean(ranges[:period])
    for span in ranges[period:]:
        value = (value * (period-1) + span) / period
    return value


def confirmed_swings(bars, left, right):
    highs, lows = [], []
    for i in range(left, len(bars)-right):
        bar = bars[i]
        neighbours = bars[i-left:i] + bars[i+1:i+right+1]
        if all(bar['high'] > n['high'] for n in neighbours):
            highs.append({'price': bar['high'], 'bar_end': bar['end'], 'kind': 'confirmed_swing_high',
                          'confirmed_at': bars[i+right]['end']})
        if all(bar['low'] < n['low'] for n in neighbours):
            lows.append({'price': bar['low'], 'bar_end': bar['end'], 'kind': 'confirmed_swing_low',
                         'confirmed_at': bars[i+right]['end']})
    return highs, lows


def complete_window(snapshot, count):
    bars = snapshot['bars'][-count:]
    if len(bars) < count:
        return None, ['INSUFFICIENT_LOCAL_STRUCTURE_BARS']
    first, last = timestamp(bars[0]['start']), timestamp(bars[-1]['start'])
    actual = {timestamp(b['start']) for b in bars}
    expected = set()
    for session in snapshot['sessions'].values():
        cursor, close = timestamp(session['open']), timestamp(session['close'])
        while cursor + timedelta(hours=1) <= close:
            if first <= cursor <= last:
                expected.add(cursor)
            cursor += timedelta(hours=1)
    if expected != actual or len(actual) != count:
        return None, ['GAP_IN_LOCAL_STRUCTURE_WINDOW']
    return bars, []


def scenarios(supports, resistances, atr, method, trend):
    plans = []
    s = supports[0]['price'] if supports else None
    r = resistances[0]['price'] if resistances else None
    width, buffer = atr*method['entry_band_atr_fraction'], atr*method['stop_buffer_atr_fraction']

    def make(name, direction, level, lo, hi, stop, observed, invalidation):
        if not 0 < stop or lo <= 0 or hi < lo:
            return
        long = direction == 'long'
        worst = hi if long else lo
        risk = worst-stop if long else stop-worst
        if risk <= 0:
            return
        eligible = [v for v in observed if (v > hi if long else v < lo)]
        target = (min(eligible) if long else max(eligible)) if eligible else (
            worst + method['projection_r_multiple']*risk*(1 if long else -1))
        if target <= 0:
            return
        reward = target-worst if long else worst-target
        multiple = reward/risk
        plans.append({'name': name, 'direction': direction, 'entry_zone': [lo, hi],
                      'reference_level': level, 'stop_draft': stop, 'target_draft': target,
                      'target_basis': 'observed_chart_level' if eligible else 'illustrative_2R_projection_not_observed',
                      'reward_risk_before_costs': multiple,
                      'reward_risk_note': ('OBSERVED_TARGET_BELOW_2R' if multiple < 2 else 'OBSERVED_TARGET_AT_LEAST_2R')
                          if eligible else 'PROJECTION_ONLY_NOT_QUALIFIED',
                      'trend_context': 'aligned' if (long and trend=='UP' or not long and trend=='DOWN') else 'unconfirmed_or_countertrend',
                      'invalidation': invalidation,
                      'prerequisites': ['Wait for new completed hourly price confirmation at the zone',
                                        'Existing volume/momentum data checks must pass',
                                        'User must define or approve applicable symbol entry/exit rules',
                                        'Risk, costs, current data, and short borrow checks remain required'],
                      'validity': 'Historical reference; rebuild with current-session data before any decision',
                      'state': 'DRAFT_FOR_USER_REVIEW', 'order_authorized': False})

    if r is not None:
        make('long_breakout', 'long', r, r, r+width, r-buffer,
             [p['price'] for p in resistances[1:]],
             {'completed_hour_close_below': r, 'stop_reference_below': r-buffer})
        if s is not None:
            make('short_rally', 'short', r, r-width, r, r+buffer, [s],
                 {'completed_hour_close_above': r, 'stop_reference_above': r+buffer})
    if s is not None:
        make('short_breakdown', 'short', s, s-width, s, s+buffer,
             [p['price'] for p in supports[1:]],
             {'completed_hour_close_above': s, 'stop_reference_above': s+buffer})
        if r is not None:
            make('long_pullback', 'long', s, s, s+width, s-buffer, [r],
                 {'completed_hour_close_below': s, 'stop_reference_below': s-buffer})
    return plans


def analyze_structure(snapshot, method):
    if (method['status'] != 'draft_for_user_review' or method['execution_authority'] != 'none'
            or method['changes_trade_rules'] is not False):
        raise ValueError('Only non-executable chart proposals supported')
    supported = {'window_full_hours':60,'sma_fast':20,'sma_slow':50,'sma_slope_bars':5,
                 'swing_left_bars':2,'swing_right_bars':2,'atr_period':14,
                 'level_zone_atr_fraction':0.1,'entry_band_atr_fraction':0.25,
                 'stop_buffer_atr_fraction':0.5,'projection_r_multiple':2.0,'max_levels_each_side':3,
                 'include_last_hour_extremes':True,'plot_ohlc':True}
    if any(method.get(key) != value for key,value in supported.items()):
        raise ValueError('Changed proposal methodology requires an explicit reviewed adapter')
    base = {'version': method['version'], 'method_sha256': digest(method),
            'status': 'WAIT', 'symbol': snapshot['symbol'], 'data_received_at': snapshot['as_of'],
            'trade_rules_changed': False, 'order_authorized': False,
            'usage': 'Historical chart observation and price proposal only; not an entry signal'}
    bars, errors = complete_window(snapshot, method['window_full_hours'])
    if errors:
        return {**base, 'reasons': errors, 'available_bars': len(snapshot['bars'])}
    atr = atr_estimate(bars, method['atr_period'])
    if not finite(atr) or atr <= 0:
        return {**base, 'reasons': ['NO_POSITIVE_LOCAL_ATR']}
    closes = [b['close'] for b in bars]
    fast, slow = mean(closes[-20:]), mean(closes[-50:])
    prior_fast = mean(closes[-25:-5])
    price = closes[-1]
    trend = 'UP' if price > fast > slow and fast > prior_fast else (
        'DOWN' if price < fast < slow and fast < prior_fast else 'MIXED')
    highs, lows = confirmed_swings(bars, method['swing_left_bars'], method['swing_right_bars'])
    structure = 'INSUFFICIENT_SWINGS'
    if len(highs) >= 2 and len(lows) >= 2:
        if highs[-1]['price'] > highs[-2]['price'] and lows[-1]['price'] > lows[-2]['price']:
            structure = 'HIGHER_HIGHS_HIGHER_LOWS'
        elif highs[-1]['price'] < highs[-2]['price'] and lows[-1]['price'] < lows[-2]['price']:
            structure = 'LOWER_HIGHS_LOWER_LOWS'
        else:
            structure = 'MIXED_SWINGS'
    if lows and price < lows[-1]['price']:
        structure = 'BREAK_BELOW_LAST_SWING_LOW'
    elif highs and price > highs[-1]['price']:
        structure = 'BREAK_ABOVE_LAST_SWING_HIGH'
    low_bar, high_bar = min(bars,key=lambda b:b['low']), max(bars,key=lambda b:b['high'])
    low_points = lows + [{'price':low_bar['low'],'bar_end':low_bar['end'],'kind':'observed_window_low'}]
    high_points = highs + [{'price':high_bar['high'],'bar_end':high_bar['end'],'kind':'observed_window_high'}]
    low_points.append({'price':bars[-1]['low'],'bar_end':bars[-1]['end'],'kind':'observed_last_full_hour_low'})
    high_points.append({'price':bars[-1]['high'],'bar_end':bars[-1]['end'],'kind':'observed_last_full_hour_high'})

    def levels(points, support):
        result, seen = [], set()
        eligible = [p for p in points if p['price'] <= price] if support else [p for p in points if p['price'] >= price]
        for point in sorted(eligible,key=lambda p:p['price'],reverse=support):
            rounded = round(point['price'],6)
            if rounded in seen:
                continue
            seen.add(rounded)
            radius = atr*method['level_zone_atr_fraction']
            result.append({**point, 'zone':[max(0.000001,point['price']-radius),point['price']+radius],
                           'interpretation':'Observed reference level; future hold/rejection unconfirmed'})
            if len(result) == method['max_levels_each_side']:
                break
        return result
    support, resistance = levels(low_points,True), levels(high_points,False)
    earlier_gaps = [g for g in snapshot.get('provenance',{}).get('missing_expected_starts',[])
                    if timestamp(g) < timestamp(bars[0]['start'])]
    plans = scenarios(support,resistance,atr,method,trend)
    return {**base, 'status':'AVAILABLE', 'reasons':[], 'bar_end':bars[-1]['end'],
            'window_start':bars[0]['start'],'window_full_hours':len(bars),
            'reference_close':price,'trend':trend,'market_structure':structure,
            'plot_bars':[{k:b[k] for k in ('end','open','high','low','close')} for b in bars],
            'sma20':fast,'sma50':slow,'sma20_five_bars_ago':prior_fast,
            'atr14_local_estimate':atr,'atr_basis':'Wilder smoothing seeded within the displayed 60 complete regular-session full hours',
            'swing_evidence':{'last_two_highs':highs[-2:],'last_two_lows':lows[-2:]},
            'supports':support,'resistances':resistance,'scenarios':plans,
            'data_limits':{'local_window_complete':True,'older_missing_hours':earlier_gaps,
                           'full_indicator_gate_unchanged':True},
            'risk_note':'2% per-trade account risk is not a 2% chart stop distance; no position sizing or order approved',
            'sources':[
                {'title':'Historical OHLCV capture','provider':snapshot.get('provenance',{}).get('provider'),
                 'capture_sha256':snapshot.get('provenance',{}).get('capture_sha256')},
                {'title':'ATR definition — Fidelity','url':'https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr'}]}
