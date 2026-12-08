"""Six bounded agents. Numerical decisions use fixed rules, never LLM discretion."""
import hashlib
import json
import math
from datetime import datetime, timedelta

from .indicators import calculate
from .supervisor import TeamSupervisor


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Timestamp must include timezone')
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def finite(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def output(agent, status, reasons, **details):
    return {'agent': agent, 'status': status, 'reasons': reasons, **details}


# This adapter only implements the recorded MU pilot. Changed strategy expressions
# must be explicitly implemented, rather than silently evaluated or ignored.
LONG = ['50 <= RSI14 <= 70', 'MACD > signal', 'MACD_histogram > prior_histogram',
        'DMA > DMA_signal', 'DMA > 0', 'close > SMA50', 'relative_volume >= 1.5']
SHORT = ['30 <= RSI14 <= 50', 'MACD < signal', 'MACD_histogram < prior_histogram',
         'DMA < DMA_signal', 'DMA < 0', 'close < SMA50', 'relative_volume >= 1.5']


def validate_rules(rules):
    if rules['execution_mode'] != 'simulation_only' or rules['agent_can_modify_rules'] is not False:
        raise ValueError('Only read-only simulation rules supported')
    if rules['scope']['symbol'] != 'NASDAQ:MU':
        raise ValueError('This first adapter supports NASDAQ:MU only')
    if rules['entry']['long_all'] != LONG or rules['entry']['short_all'] != SHORT:
        raise ValueError('Changed condition expressions require an explicit strategy adapter')
    expected = {'rsi': {'period': 14, 'smoothing': 'Wilder', 'flat_series_value': 50},
                'macd': {'fast_ema': 12, 'slow_ema': 26, 'signal_ema': 9},
                'dma': {'fast_sma': 10, 'slow_sma': 50, 'signal_sma': 10},
                'relative_volume': {'lookback_sessions': 20, 'comparison': 'same_session_hour_slot', 'threshold': 1.5}}
    for key, value in expected.items():
        if rules['indicators'][key] != value:
            raise ValueError(f'Unsupported indicator definition: {key}')
    for key in ('per_trade_stop_risk_equity_fraction', 'max_open_stop_risk_equity_fraction',
                'max_group_stop_risk_equity_fraction', 'max_gross_notional_equity_fraction',
                'daily_loss_stop_fraction_of_day_start_equity', 'minimum_reward_risk_after_costs'):
        if not finite(rules['risk'][key]) or rules['risk'][key] <= 0:
            raise ValueError(f'Invalid positive risk parameter: {key}')
    for key in ('stop_fraction_of_fill_price', 'target_fraction_of_fill_price'):
        if not finite(rules['exit'][key]) or not 0 < rules['exit'][key] < 1:
            raise ValueError(f'Invalid exit fraction: {key}')
    for key in ('commission_usd_per_share_per_side', 'minimum_commission_usd_per_order',
                'adverse_spread_plus_slippage_fraction_per_side'):
        if not finite(rules['cost_assumptions'][key]) or rules['cost_assumptions'][key] < 0:
            raise ValueError(f'Invalid cost parameter: {key}')
    if rules['data']['news_sentiment_authority'] != 'reference_only; missing marked unknown':
        raise ValueError('News/sentiment execution filters are not implemented')


def validate_snapshot(snapshot, rules):
    errors = []
    try:
        asof = timestamp(snapshot['as_of'])
        if snapshot['symbol'] != rules['scope']['symbol']:
            errors.append('SYMBOL_MISMATCH')
        if not snapshot.get('source'):
            errors.append('SOURCE_MISSING')
        bars = snapshot['bars']
        if len(bars) < rules['indicators']['minimum_warmup_full_hour_bars'] + 1:
            errors.append('INSUFFICIENT_WARMUP')
        previous_end = None
        seen = set()
        sessions = snapshot['sessions']
        if snapshot.get('complete_history_verified') is not True:
            errors.append('HISTORY_COMPLETENESS_UNVERIFIED')
        for bar in bars:
            start, end, received = (timestamp(bar[k]) for k in ('start', 'end', 'received_at'))
            session = sessions[bar['session_date']]
            opened, closed = timestamp(session['open']), timestamp(session['close'])
            offset = (start-opened).total_seconds()
            if end-start != timedelta(hours=1) or start < opened or end > closed:
                errors.append('NOT_FULL_REGULAR_SESSION_HOUR')
            if offset < 0 or offset % 3600 != 0 or bar['slot'] != int(offset//3600):
                errors.append('BAR_SLOT_MISMATCH')
            if end > asof or received > asof or received < end:
                errors.append('FUTURE_OR_INVALID_AVAILABILITY')
            if previous_end is not None and start < previous_end:
                errors.append('UNSORTED_OR_OVERLAPPING_BARS')
            previous_end = end
            if (bar['session_date'], bar['slot']) in seen:
                errors.append('DUPLICATE_BAR')
            seen.add((bar['session_date'], bar['slot']))
            if any(not finite(bar[k]) for k in ('open', 'high', 'low', 'close', 'volume')):
                errors.append('NONFINITE_OHLCV')
                continue
            if min(bar[k] for k in ('open', 'high', 'low', 'close')) <= 0 or bar['volume'] < 0:
                errors.append('INVALID_OHLCV')
            if not (bar['low'] <= min(bar['open'], bar['close']) <= max(bar['open'], bar['close']) <= bar['high']):
                errors.append('INVALID_PRICE_RANGE')
        if bars:
            latest = bars[-1]
            delay = rules['data']['maximum_bar_delivery_delay_minutes']
            end, received = timestamp(latest['end']), timestamp(latest['received_at'])
            # Imported history can be measured now, but can NEVER be presented
            # as data observed at its original close or as executable live data.
            historical = snapshot.get('analysis_mode') == 'historical_import'
            if not historical and (asof-end > timedelta(minutes=delay) or received-end > timedelta(minutes=delay)):
                errors.append('STALE_OR_DELAYED_PRICE')
        else:
            errors.append('NO_BARS')
    except (KeyError, TypeError, ValueError, OverflowError):
        errors.append('INVALID_SNAPSHOT_FORMAT')
    return sorted(set(errors))


class OpportunityScanner:
    def run(self, snapshot, rules, validation):
        if validation:
            return output('opportunity', 'WAIT', validation)
        values = calculate(snapshot['bars'], rules['indicators'])
        now, prior = values[-1], values[-2]
        if any(x is None for x in now.values()) or any(x is None for x in prior.values()):
            return output('opportunity', 'WAIT', ['INDICATOR_OR_VOLUME_HISTORY_MISSING'])
        return output('opportunity', 'READY', [], symbol=snapshot['symbol'],
                      metrics=now, prior_metrics=prior,
                      previous_histogram=values[-3]['histogram'],
                      volume_alert=now['relative_volume'] >= 1.5,
                      price_change_fraction=now['close']/prior['close']-1)


class NewsAnalyst:
    def run(self, snapshot):
        usable, rejected = [], 0
        seen = set()
        for item in snapshot.get('news', []):
            try:
                key = item['url']
                if not key.startswith(('https://', 'http://')):
                    raise ValueError('URL required')
                if not timestamp(item['published_at']) <= timestamp(item['received_at']) <= timestamp(snapshot['as_of']):
                    raise ValueError('Unavailable news')
                if item['symbol'] != snapshot['symbol']:
                    raise ValueError('Unrelated symbol')
                if key in seen:
                    continue
                seen.add(key)
                record = {k: item.get(k) for k in ('title', 'url', 'published_at', 'received_at', 'event_type')}
                title = str(item.get('title', ''))
                text = title.lower()
                categories = {
                    'earnings': ('earnings', 'guidance', 'revenue', '財報', '業績', '營收'),
                    'policy': ('tariff', 'regulation', 'export control', '關稅', '政策', '出口管制'),
                    'corporate': ('acquisition', 'buyback', 'dividend', '併購', '回購', '股息'),
                    'legal': ('lawsuit', 'investigation', '訴訟', '調查'),
                }
                record['preliminary_categories'] = [label for label, terms in categories.items() if any(term in text for term in terms)]
                record['headline_excerpt'] = title[:180]
                record['verification'] = 'source_supplied_not_independently_verified'
                usable.append(record)
            except (KeyError, TypeError, ValueError, AttributeError):
                rejected += 1
        return output('news', 'REFERENCE' if usable else 'UNKNOWN',
                      [] if usable else ['NO_VALID_NEWS_INPUT'], items=usable,
                      rejected_items=rejected, trade_authority='none',
                      method='Source-linked supplied headlines, deduplication and preliminary keyword categories; no full-article reading, fact verification, live feed or LLM.')


class SentimentAnalyst:
    def run(self, snapshot):
        # An aggregate adapter, not a fabricated live social-media crawler.
        counts = {'positive': 0, 'negative': 0, 'neutral': 0, 'unclassified': 0}
        methods = {'supplied_label': 0, 'keyword_estimate': 0, 'unknown': 0}
        rejected, seen = 0, set()
        for item in snapshot.get('social', []):
            try:
                if not item['url'].startswith(('http://', 'https://')) or item['symbol'] != snapshot['symbol']:
                    raise ValueError('Invalid social record')
                if not timestamp(item['published_at']) <= timestamp(item['received_at']) <= timestamp(snapshot['as_of']):
                    raise ValueError('Unavailable social record')
                if item['url'] in seen:
                    continue
                seen.add(item['url'])
                label = item.get('label')
                if label in counts:
                    methods['supplied_label'] += 1
                else:
                    import re
                    text = str(item.get('text', '')).lower()
                    tokens = set(re.findall(r'[a-z]+', text))
                    positive = bool(tokens & {'bullish', 'optimistic', 'rally', 'upside'}) or any(word in text for word in ('看好', '看多', '樂觀'))
                    negative = bool(tokens & {'bearish', 'pessimistic', 'selloff', 'downside'}) or any(word in text for word in ('看淡', '看空', '悲觀'))
                    # Mixed or negated language is deliberately not assigned a tone.
                    uncertain = bool(tokens & {'not', 'never', 'no'}) or any(word in text for word in ('不看', '並非', '不是'))
                    if not uncertain and positive != negative:
                        label = 'positive' if positive else 'negative'
                        methods['keyword_estimate'] += 1
                    else:
                        label = 'unclassified'
                        methods['unknown'] += 1
                counts[label if label in counts else 'unclassified'] += 1
            except (KeyError, TypeError, ValueError, AttributeError):
                rejected += 1
        total = sum(counts.values())
        return output('sentiment', 'REFERENCE' if total else 'UNKNOWN',
                      [] if total else ['NO_VALID_SOCIAL_INPUT'], counts=counts,
                      sample_size=total, rejected_items=rejected, trade_authority='none',
                      classification_methods=methods, heat_status='UNKNOWN_NO_BASELINE',
                      narrative_risks=['UNREPRESENTATIVE_SAMPLE', 'UNVERIFIED_LABELS', 'BOT_ACTIVITY_NOT_CHECKED'],
                      method='Supplied labels or limited keyword estimates; mixed/negated text stays unclassified. No live feed, LLM, sarcasm interpretation or bot detection; unknown is not neutral.')


def conditions(metrics, previous_histogram, direction):
    if previous_histogram is None:
        return None
    long = direction == 'long'
    return {
        'rsi_band': 50 <= metrics['rsi'] <= 70 if long else 30 <= metrics['rsi'] <= 50,
        'macd_signal': metrics['macd'] > metrics['macd_signal'] if long else metrics['macd'] < metrics['macd_signal'],
        'histogram_direction': metrics['histogram'] > previous_histogram if long else metrics['histogram'] < previous_histogram,
        'dma_signal': metrics['dma'] > metrics['dma_signal'] if long else metrics['dma'] < metrics['dma_signal'],
        'dma_zero': metrics['dma'] > 0 if long else metrics['dma'] < 0,
        'price_trend': metrics['close'] > metrics['sma_slow'] if long else metrics['close'] < metrics['sma_slow'],
        'volume': metrics['relative_volume'] >= 1.5,
    }


class ChartAnalyst:
    def run(self, snapshot, rules, scan):
        if scan['status'] != 'READY':
            return output('chart', 'WAIT', ['SCANNER_NOT_READY'])
        checks, candidates = {}, []
        for direction in rules['scope']['directions']:
            if direction not in ('long', 'short'):
                return output('chart', 'WAIT', ['UNSUPPORTED_DIRECTION'])
            current = conditions(scan['metrics'], scan['prior_metrics']['histogram'], direction)
            prior = conditions(scan['prior_metrics'], scan['previous_histogram'], direction)
            checks[direction] = {'current': current, 'previous': prior}
            if current and prior and all(current.values()) and not all(prior.values()):
                candidates.append(direction)
        if len(candidates) != 1:
            return output('chart', 'NO_SIGNAL', ['NO_UNIQUE_NEW_TRIGGER'], checks=checks)
        latest = snapshot['bars'][-1]
        end = timestamp(latest['end'])
        opened = timestamp(snapshot['sessions'][latest['session_date']]['open'])
        closed = timestamp(snapshot['sessions'][latest['session_date']]['close'])
        # Compare elapsed session time, avoiding reliance on Windows tzdata.
        cutoff_h, cutoff_m = map(int, rules['entry']['last_signal_time_local'].split(':'))
        cutoff_offset = (cutoff_h*60+cutoff_m)-(9*60+30)
        if ((end-opened).total_seconds() > cutoff_offset*60 or
                (closed-end).total_seconds() < rules['entry']['minimum_time_to_close_minutes']*60):
            return output('chart', 'NO_SIGNAL', ['ENTRY_WINDOW_CLOSED'], checks=checks)
        direction = candidates[0]
        price = scan['metrics']['close']
        sign = 1 if direction == 'long' else -1
        return output('chart', 'CANDIDATE', [], checks=checks, direction=direction,
                      reference_price=price,
                      indicative_stop=price*(1-sign*rules['exit']['stop_fraction_of_fill_price']),
                      indicative_target=price*(1+sign*rules['exit']['target_fraction_of_fill_price']),
                      note='Indicative levels only; next available fill price and full risk checks required. No order created.')


class RiskManager:
    def run(self, snapshot, rules, account, chart):
        if chart['status'] != 'CANDIDATE':
            return output('risk', 'WAIT', ['NO_TRADE_CANDIDATE'])
        needed = ('equity', 'day_start_equity', 'day_pnl', 'gross_notional', 'open_stop_risk', 'group_stop_risk', 'entries_today')
        if (account.get('status') != 'initialized' or account.get('mode') != 'simulation_only'
                or account.get('base_currency') != 'USD'
                or any(not finite(account.get(k)) for k in needed)
                or account['equity'] <= 0 or account['day_start_equity'] <= 0
                or not isinstance(account.get('positions'), list)):
            return output('risk', 'WAIT', ['ACCOUNT_NOT_READY'])
        if account.get('session_date') != snapshot['bars'][-1]['session_date']:
            return output('risk', 'WAIT', ['ACCOUNT_SESSION_MISMATCH'])
        if (account.get('pending_orders') != [] or
                account.get('valuation_as_of') != snapshot['as_of']):
            return output('risk', 'WAIT', ['ACCOUNT_OR_PENDING_ORDER_STATE_UNVERIFIED'])
        risk, scope = rules['risk'], rules['scope']
        if account['day_pnl'] <= -account['day_start_equity']*risk['daily_loss_stop_fraction_of_day_start_equity']:
            return output('risk', 'REJECT', ['DAILY_LOSS_LIMIT'])
        if len(account['positions']) >= scope['max_positions'] or account['entries_today'] >= scope['max_entries_per_session']:
            return output('risk', 'REJECT', ['POSITION_OR_ENTRY_LIMIT'])
        if min(account[k] for k in ('gross_notional', 'open_stop_risk', 'group_stop_risk', 'entries_today')) < 0:
            return output('risk', 'WAIT', ['INVALID_ACCOUNT_TOTALS'])
        borrow_per_share = 0
        if chart['direction'] == 'short':
            borrow = snapshot.get('borrow', {})
            try:
                age = timestamp(snapshot['as_of'])-timestamp(borrow['verified_at'])
                if (borrow['symbol'] != scope['symbol'] or borrow['available'] is not True
                        or not borrow.get('source') or not finite(borrow['fee_per_share_for_session'])
                        or borrow['fee_per_share_for_session'] < 0
                        or not finite(borrow['available_shares']) or borrow['available_shares'] <= 0
                        or not timedelta(0) <= age <= timedelta(minutes=rules['data']['maximum_bar_delivery_delay_minutes'])):
                    raise ValueError('Borrow unavailable')
                borrow_per_share = borrow['fee_per_share_for_session']
            except (KeyError, TypeError, ValueError):
                return output('risk', 'REJECT', ['BORROW_UNVERIFIED'])
        equity = account['equity']
        budget = min(equity*risk['per_trade_stop_risk_equity_fraction'],
                     equity*risk['max_open_stop_risk_equity_fraction']-account['open_stop_risk'],
                     equity*risk['max_group_stop_risk_equity_fraction']-account['group_stop_risk'])
        capacity = equity*risk['max_gross_notional_equity_fraction']-account['gross_notional']
        price = chart['reference_price']
        costs = rules['cost_assumptions']
        slip = costs['adverse_spread_plus_slippage_fraction_per_side']
        stop_dist = price*rules['exit']['stop_fraction_of_fill_price']
        target_dist = price*rules['exit']['target_fraction_of_fill_price']
        sign = 1 if chart['direction'] == 'long' else -1
        stop_price, target_price = price-sign*stop_dist, price+sign*target_dist

        def amounts(quantity):
            commission = 2*max(costs['minimum_commission_usd_per_order'], quantity*costs['commission_usd_per_share_per_side'])
            stop_cost = commission + quantity*(slip*(price+stop_price)+borrow_per_share)
            target_cost = commission + quantity*(slip*(price+target_price)+borrow_per_share)
            loss = quantity*stop_dist+stop_cost
            profit = quantity*target_dist-target_cost
            reserve = quantity*price*(1+slip)+commission+quantity*borrow_per_share
            return loss, profit, reserve

        lo, hi = 0, max(0, math.floor(min(max(budget, 0)/stop_dist, max(capacity, 0)/price)))
        if chart['direction'] == 'short':
            hi = min(hi, math.floor(snapshot['borrow']['available_shares']))
        while lo < hi:
            middle = (lo+hi+1)//2
            loss, _, reserve = amounts(middle)
            if loss <= budget and reserve <= capacity:
                lo = middle
            else:
                hi = middle-1
        if lo == 0:
            return output('risk', 'REJECT', ['NO_RISK_CAPACITY'])
        loss, profit, reserve = amounts(lo)
        rr = profit/loss
        if rr < risk['minimum_reward_risk_after_costs']:
            return output('risk', 'REJECT', ['NET_REWARD_RISK_TOO_LOW'], net_reward_risk=rr)
        return output('risk', 'PASS_INDICATIVE', [], proposed_quantity=lo,
                      expected_stop_loss_usd=loss, expected_target_profit_usd=profit,
                      notional_with_reserve_usd=reserve, net_reward_risk=rr,
                      risk_budget_usd=budget,
                      note='Not an order; gap risk can exceed estimate. Recompute using actual execution price. Broker margin model not implemented.')


class FinalDecisionMaker:
    def run(self, rules, validation, chart, risk, historical=False):
        reasons = list(validation)
        if historical:
            reasons.append('HISTORICAL_IMPORT_NOT_EXECUTABLE')
        if rules['status'] != 'active':
            reasons.append('RULES_NOT_ACTIVE')
        # There is deliberately no activation API in this first version.
        if not rules.get('owner_approval'):
            reasons.append('RULE_ACTIVATION_NOT_RECORDED')
        if chart['status'] != 'CANDIDATE':
            reasons.extend(chart['reasons'])
        if risk['status'] != 'PASS_INDICATIVE':
            reasons.extend(risk['reasons'])
        # Future integrations must consume this only as analysis, never permission.
        reasons.append('EXECUTION_ADAPTER_NOT_IMPLEMENTED')
        return output('final', 'WAIT' if risk['status'] != 'REJECT' else 'REJECT',
                      sorted(set(reasons)), order_authorized=False,
                      next_action='Review report; no order or ledger mutation is performed.')


def run_team(snapshot, rules, account):
    """Copy inputs; return one auditable report, without modifying rules or ledger."""
    snapshot, rules, account = [json.loads(json.dumps(v, allow_nan=False)) for v in (snapshot, rules, account)]
    before = digest(rules)
    try:
        validate_rules(rules)
        validation = validate_snapshot(snapshot, rules)
    except (KeyError, ValueError, TypeError) as error:
        return {'status': 'BLOCKED', 'reasons': ['UNSUPPORTED_OR_INVALID_RULES'],
                'detail': str(error), 'order_authorized': False, 'rule_sha256': before}
    historical = snapshot.get('analysis_mode') == 'historical_import'
    agents, supervisor = TeamSupervisor().run([
        ('opportunity', (), lambda _: OpportunityScanner().run(snapshot, rules, validation)),
        ('news', (), lambda _: NewsAnalyst().run(snapshot)),
        ('sentiment', (), lambda _: SentimentAnalyst().run(snapshot)),
        ('chart', ('opportunity',), lambda results: ChartAnalyst().run(
            snapshot, rules, results['opportunity'])),
        ('risk', ('chart',), lambda results: RiskManager().run(
            snapshot, rules, account, results['chart'])),
        ('final', ('chart', 'risk'), lambda results: FinalDecisionMaker().run(
            rules, validation, results['chart'], results['risk'], historical=historical)),
    ])
    if digest(rules) != before:
        raise RuntimeError('Rule mutation detected')
    return {'report_schema': 'six-agent-report-v1',
            'mode': 'historical_analysis_only' if historical else 'analysis_only',
            'synthetic': snapshot.get('synthetic') is True,
            'as_of': snapshot.get('as_of'), 'symbol': snapshot.get('symbol'),
            'rule_version': rules['rule_version'], 'rule_sha256': before,
            'input_sha256': digest(snapshot), 'account_sha256': digest(account),
            'data_errors': validation, 'order_authorized': False,
            'data_provenance': snapshot.get('provenance'),
            'supervisor': supervisor,
            'agents': agents}
