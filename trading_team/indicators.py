"""Deterministic indicators; no network or model calls."""
from statistics import mean


def sma(values, period):
    return [None if i < period - 1 else mean(values[i-period+1:i+1])
            for i in range(len(values))]


def ema(values, period):
    result = [None] * len(values)
    if len(values) < period:
        return result
    result[period - 1] = mean(values[:period])
    alpha = 2 / (period + 1)
    for i in range(period, len(values)):
        result[i] = alpha * values[i] + (1-alpha) * result[i-1]
    return result


def rsi(values, period, flat=50):
    result = [None] * len(values)
    if len(values) <= period:
        return result
    changes = [b-a for a, b in zip(values, values[1:])]
    gain = mean(max(x, 0) for x in changes[:period])
    loss = mean(max(-x, 0) for x in changes[:period])

    def score():
        return flat if gain == loss == 0 else (100 if loss == 0 else 100-100/(1+gain/loss))

    result[period] = score()
    for i in range(period+1, len(values)):
        gain = (gain*(period-1) + max(changes[i-1], 0))/period
        loss = (loss*(period-1) + max(-changes[i-1], 0))/period
        result[i] = score()
    return result


def calculate(bars, config):
    closes = [bar['close'] for bar in bars]
    m, d, r = config['macd'], config['dma'], config['rsi']
    fast, slow = ema(closes, m['fast_ema']), ema(closes, m['slow_ema'])
    macd = [None if a is None or b is None else a-b for a, b in zip(fast, slow)]
    first = next((i for i, value in enumerate(macd) if value is not None), len(macd))
    signal = [None]*first + ema(macd[first:], m['signal_ema'])
    ma_fast, ma_slow = sma(closes, d['fast_sma']), sma(closes, d['slow_sma'])
    dma = [None if a is None or b is None else a-b for a, b in zip(ma_fast, ma_slow)]
    first_dma = next((i for i, value in enumerate(dma) if value is not None), len(dma))
    dma_signal = [None]*first_dma + sma(dma[first_dma:], d['signal_sma'])
    strength = rsi(closes, r['period'], r['flat_series_value'])
    result = []
    n = config['relative_volume']['lookback_sessions']
    for i, bar in enumerate(bars):
        prior = [b['volume'] for b in bars[:i]
                 if b['slot'] == bar['slot'] and b['session_date'] < bar['session_date']][-n:]
        base = mean(prior) if len(prior) == n else None
        result.append({
            'close': closes[i], 'rsi': strength[i], 'macd': macd[i],
            'macd_signal': signal[i],
            'histogram': None if signal[i] is None else macd[i]-signal[i],
            'dma': dma[i], 'dma_signal': dma_signal[i], 'sma_slow': ma_slow[i],
            'relative_volume': bar['volume']/base if base and base > 0 else None,
        })
    return result
