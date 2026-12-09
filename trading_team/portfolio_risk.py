"""小盾（多股）與最終決策員：只按 portfolio-risk-v2 已記錄的使用者規則計算。

不產生訂單、不寫帳本、不補任何未定義的數值。
"""
import json
import math
from datetime import timedelta
from pathlib import Path

from .agents import digest, finite, output, timestamp

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / 'rules/portfolio-risk-v2.json'
ENTRY_STATUS = 'mu_draft_v0.3_conditions_applied'
ACCOUNT_FIELDS = ('equity', 'day_start_equity', 'day_pnl')


def load_rules(path=RULES_PATH):
    rules = json.loads(Path(path).read_text(encoding='utf-8'))
    validate_rules(rules)
    return rules


def validate_rules(rules):
    if rules.get('execution_mode') != 'simulation_only' or rules.get('agent_can_modify_rules') is not False:
        raise ValueError('Only read-only simulation rules supported')
    if rules.get('rule_version') != 'portfolio-risk-v2':
        raise ValueError('Unsupported portfolio rule version')
    risk = rules['risk']
    for key in ('per_trade_stop_risk_equity_fraction', 'max_open_stop_risk_equity_fraction',
                'max_gross_notional_equity_fraction', 'daily_loss_stop_fraction_of_day_start_equity',
                'minimum_reward_risk_after_costs'):
        if not finite(risk[key]) or risk[key] <= 0:
            raise ValueError(f'Invalid positive risk parameter: {key}')
    for key in ('stop_fraction_of_fill_price', 'target_fraction_of_fill_price'):
        if not finite(rules['exit'][key]) or not 0 < rules['exit'][key] < 1:
            raise ValueError(f'Invalid exit fraction: {key}')
    costs = rules['cost_assumptions']
    for key in ('commission_usd_per_share_per_side', 'minimum_commission_usd_per_order',
                'adverse_spread_plus_slippage_fraction_per_side'):
        if not finite(costs[key]) or costs[key] < 0:
            raise ValueError(f'Invalid cost parameter: {key}')
    scope = rules['scope']
    if not isinstance(scope['max_positions'], int) or scope['max_positions'] <= 0:
        raise ValueError('Invalid max_positions')
    if scope['max_entries_per_session'] is not None:
        raise ValueError('Daily entry cap is not implemented for this rule version')
    if rules['entry']['status'] not in (ENTRY_STATUS, 'not_defined_for_multi_stock'):
        raise ValueError('Unsupported entry definition')
    if rules['correlation']['action'] != 'alert_only_no_sizing_effect':
        raise ValueError('Only alert-only correlation is implemented')


def entry_rules_for(symbol, rules):
    """MU draft-v0.3 entry conditions with only the symbol substituted (owner decision 2026-12-09)."""
    if rules['entry']['status'] != ENTRY_STATUS:
        return None
    source = json.loads((ROOT / rules['entry']['source_rule_file']).read_text(encoding='utf-8'))
    if source.get('rule_version') != 'draft-v0.3':
        raise ValueError('Entry source rule version changed')
    return {'rule_version': f"{rules['rule_version']}+{source['rule_version']}-entry",
            'scope': {**source['scope'], 'symbol': symbol,
                      'directions': [d for d in source['scope']['directions'] if d in rules['scope']['directions']]},
            'indicators': source['indicators'], 'entry': source['entry'], 'data': source['data'],
            'exit': {**source['exit'], **rules['exit']}}


def trade_amounts(rules, price, direction, quantity, borrow_per_share=0.0, slip_multiplier=1):
    """Stop loss, target profit and cash reserve for one quantity, costs included."""
    costs = rules['cost_assumptions']
    slip = costs['adverse_spread_plus_slippage_fraction_per_side']*slip_multiplier
    stop_dist = price*rules['exit']['stop_fraction_of_fill_price']
    target_dist = price*rules['exit']['target_fraction_of_fill_price']
    sign = 1 if direction == 'long' else -1
    stop_price, target_price = price-sign*stop_dist, price+sign*target_dist
    commission = 2*max(costs['minimum_commission_usd_per_order'], quantity*costs['commission_usd_per_share_per_side'])
    stop_cost = commission + quantity*(slip*(price+stop_price)+borrow_per_share)
    target_cost = commission + quantity*(slip*(price+target_price)+borrow_per_share)
    loss = quantity*stop_dist+stop_cost
    profit = quantity*target_dist-target_cost
    reserve = quantity*price*(1+slip)+commission+quantity*borrow_per_share
    return {'loss': loss, 'profit': profit, 'reserve': reserve,
            'stop_price': stop_price, 'target_price': target_price}


def size_quantity(rules, price, direction, budget, capacity, borrow_per_share=0.0, max_shares=None):
    stop_dist = price*rules['exit']['stop_fraction_of_fill_price']
    lo, hi = 0, max(0, math.floor(min(max(budget, 0)/stop_dist, max(capacity, 0)/price)))
    if max_shares is not None:
        hi = min(hi, math.floor(max_shares))
    while lo < hi:
        middle = (lo+hi+1)//2
        a = trade_amounts(rules, price, direction, middle, borrow_per_share)
        if a['loss'] <= budget and a['reserve'] <= capacity:
            lo = middle
        else:
            hi = middle-1
    return lo


def check_borrow(candidate, rules, as_of):
    borrow = candidate.get('borrow') or {}
    try:
        age = timestamp(as_of)-timestamp(borrow['verified_at'])
        limit = timedelta(minutes=rules['short_gate']['maximum_borrow_evidence_age_minutes'])
        if (borrow['symbol'] != candidate['symbol'] or borrow['available'] is not True
                or not borrow.get('source') or not finite(borrow['fee_per_share_for_session'])
                or borrow['fee_per_share_for_session'] < 0
                or not finite(borrow['available_shares']) or borrow['available_shares'] <= 0
                or not timedelta(0) <= age <= limit):
            return None
        return borrow
    except (KeyError, TypeError, ValueError):
        return None


def pearson(xs, ys):
    n = len(xs)
    mx, my = sum(xs)/n, sum(ys)/n
    sxy = sum((x-mx)*(y-my) for x, y in zip(xs, ys))
    sxx = sum((x-mx)**2 for x in xs)
    syy = sum((y-my)**2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sxy/math.sqrt(sxx*syy)


def correlation_report(rules, legs, daily_closes):
    """legs: [(symbol, direction)]. daily_closes: {symbol: [{'date','close'}]}. Alert only."""
    cfg = rules['correlation']
    base = {'action': cfg['action'], 'method': cfg['method'],
            'lookback_common_sessions': cfg['lookback_common_sessions'],
            'alert_threshold': cfg['alert_threshold'], 'affects_sizing': False}
    symbols = [s for s, _ in legs]
    if len(symbols) < 2:
        return {**base, 'status': 'NOT_APPLICABLE', 'reasons': ['FEWER_THAN_TWO_POSITIONS']}
    series = {}
    for symbol in symbols:
        rows = (daily_closes or {}).get(symbol) or []
        series[symbol] = {r['date']: r['close'] for r in rows
                          if isinstance(r.get('date'), str) and finite(r.get('close')) and r['close'] > 0}
    common = sorted(set.intersection(*(set(v) for v in series.values())))
    need = cfg['lookback_common_sessions']+1
    if len(common) < need:
        return {**base, 'status': 'WAITING_FOR_DATA', 'reasons': ['INSUFFICIENT_COMMON_SESSIONS'],
                'common_sessions': len(common), 'required_closes': need}
    dates = common[-need:]
    returns = {s: [series[s][b]/series[s][a]-1 for a, b in zip(dates, dates[1:])] for s in symbols}
    sign = {s: 1 if d == 'long' else -1 for s, d in legs}
    pairs = []
    for i, a in enumerate(symbols):
        for b in symbols[i+1:]:
            r = pearson(returns[a], returns[b])
            pairs.append({'a': a, 'b': b, 'correlation': r,
                          'direction_adjusted': None if r is None else r*sign[a]*sign[b],
                          'alert': False})
    return {**base, 'status': 'COMPUTED', 'reasons': [], 'from_date': dates[0], 'to_date': dates[-1],
            'effective_samples': cfg['lookback_common_sessions'], 'pairs': pairs}


class PortfolioRiskManager:
    """小盾：同批十股的候選按排名逐一核算，額度依序扣減。"""

    def run(self, rules, batch, account, candidates=(), daily_closes=None):
        symbols = list(batch['symbols'])
        records = {s: None for s in symbols}
        entry_defined = rules['entry']['status'] == ENTRY_STATUS
        account_state, reason = self._account(rules, batch, account)
        by_symbol = {}
        extra = []
        for c in candidates or ():
            if c.get('batch_id') != batch['batch_id'] or c.get('research_scope_sha256') != batch['research_scope_sha256']:
                extra.append(output('risk', 'REJECT', ['CROSS_BATCH_CANDIDATE'], symbol=c.get('symbol')))
            elif c.get('symbol') not in records:
                extra.append(output('risk', 'REJECT', ['SYMBOL_OUTSIDE_BATCH'], symbol=c.get('symbol')))
            elif c['symbol'] in by_symbol:
                extra.append(output('risk', 'REJECT', ['DUPLICATE_CANDIDATE'], symbol=c['symbol']))
            else:
                by_symbol[c['symbol']] = c
        if account_state:
            budget_left = account_state['equity']*rules['risk']['max_open_stop_risk_equity_fraction']-account_state['open_stop_risk']
            capacity_left = account_state['equity']*rules['risk']['max_gross_notional_equity_fraction']-account_state['gross_notional']
            count = len(account_state['positions'])
            held = {p['symbol'] for p in account_state['positions']}
        legs = [(p['symbol'], p['direction']) for p in (account_state or {}).get('positions', [])]
        for symbol in symbols:
            c = by_symbol.get(symbol)
            if c is None:
                records[symbol] = output('risk', 'NO_CANDIDATE',
                                         ['NO_TRADE_CANDIDATE'] if entry_defined else ['ENTRY_RULES_NOT_DEFINED_FOR_MULTI_STOCK'],
                                         symbol=symbol)
                continue
            if not account_state:
                records[symbol] = output('risk', 'WAIT', [reason], symbol=symbol)
                continue
            result = self._evaluate(rules, batch, account_state, c, held, count, budget_left, capacity_left)
            records[symbol] = result
            if result['status'] == 'PASS_INDICATIVE':
                budget_left -= result['expected_stop_loss_usd']
                capacity_left -= result['notional_with_reserve_usd']
                count += 1
                held.add(symbol)
                legs.append((symbol, c['direction']))
        summary = None
        if account_state:
            eq = account_state['equity']
            summary = {'equity_usd': eq, 'day_start_equity_usd': account_state['day_start_equity'],
                       'day_pnl_usd': account_state['day_pnl'],
                       'open_stop_risk_usd': account_state['open_stop_risk'],
                       'open_stop_risk_limit_usd': eq*rules['risk']['max_open_stop_risk_equity_fraction'],
                       'remaining_stop_risk_after_passes_usd': budget_left,
                       'gross_notional_usd': account_state['gross_notional'],
                       'gross_notional_limit_usd': eq*rules['risk']['max_gross_notional_equity_fraction'],
                       'remaining_gross_after_passes_usd': capacity_left,
                       'positions': len(account_state['positions']), 'positions_after_passes': count}
        return {'agent': 'risk', 'rule_version': rules['rule_version'], 'rule_sha256': digest(rules),
                'batch_id': batch['batch_id'], 'research_scope_sha256': batch['research_scope_sha256'],
                'as_of': batch['as_of'], 'account_status': 'READY' if account_state else reason,
                'records': records, 'rejected_inputs': extra, 'summary': summary,
                'correlation': correlation_report(rules, legs, daily_closes),
                'order_authorized': False}

    def _account(self, rules, batch, account):
        account = account or {}
        if (account.get('status') != 'initialized' or account.get('mode') != 'simulation_only'
                or account.get('base_currency') != 'USD'
                or any(not finite(account.get(k)) for k in ACCOUNT_FIELDS)
                or account['equity'] <= 0 or account['day_start_equity'] <= 0
                or not isinstance(account.get('positions'), list)):
            return None, 'ACCOUNT_NOT_READY'
        if account.get('valuation_as_of') != batch['as_of']:
            return None, 'ACCOUNT_VALUATION_NOT_SAME_TIME'
        if account.get('pending_orders') != []:
            return None, 'PENDING_ORDERS_PRESENT'
        positions = account['positions']
        for p in positions:
            if (not isinstance(p, dict) or p.get('direction') not in ('long', 'short')
                    or not finite(p.get('notional_usd'))
                    or not finite(p.get('stop_risk_usd')) or p['stop_risk_usd'] < 0):
                return None, 'INVALID_POSITION_RECORD'
        if len({p['symbol'] for p in positions}) != len(positions):
            return None, 'INVALID_POSITION_RECORD'
        return {**account, 'open_stop_risk': sum(p['stop_risk_usd'] for p in positions),
                'gross_notional': sum(abs(p['notional_usd']) for p in positions)}, None

    def _evaluate(self, rules, batch, account, c, held, count, budget_left, capacity_left):
        symbol, risk = c['symbol'], rules['risk']
        if account['day_pnl'] <= -account['day_start_equity']*risk['daily_loss_stop_fraction_of_day_start_equity']:
            return output('risk', 'REJECT', ['DAILY_LOSS_LIMIT'], symbol=symbol)
        if c.get('direction') not in rules['scope']['directions']:
            return output('risk', 'REJECT', ['DIRECTION_NOT_ALLOWED'], symbol=symbol)
        if symbol in held:
            return output('risk', 'REJECT', ['SYMBOL_ALREADY_HELD'], symbol=symbol)
        if count >= rules['scope']['max_positions']:
            return output('risk', 'REJECT', ['MAX_POSITIONS'], symbol=symbol)
        price = c.get('reference_price')
        if not finite(price) or price <= 0:
            return output('risk', 'WAIT', ['REFERENCE_PRICE_MISSING'], symbol=symbol)
        borrow_fee, max_shares = 0.0, None
        if c['direction'] == 'short':
            borrow = check_borrow(c, rules, batch['as_of'])
            if borrow is None:
                return output('risk', 'REJECT', ['BORROW_UNVERIFIED'], symbol=symbol)
            borrow_fee, max_shares = borrow['fee_per_share_for_session'], borrow['available_shares']
        budget = min(account['equity']*risk['per_trade_stop_risk_equity_fraction'], budget_left)
        quantity = size_quantity(rules, price, c['direction'], budget, capacity_left, borrow_fee, max_shares)
        if quantity == 0:
            return output('risk', 'REJECT', ['NO_RISK_CAPACITY'], symbol=symbol,
                          risk_budget_usd=budget, gross_capacity_usd=capacity_left)
        a = trade_amounts(rules, price, c['direction'], quantity, borrow_fee)
        rr = a['profit']/a['loss']
        stress = {f'{m}x': trade_amounts(rules, price, c['direction'], quantity, borrow_fee, m)
                  for m in rules['cost_assumptions']['stress_slippage_multipliers']}
        stress = {k: {'expected_stop_loss_usd': v['loss'], 'net_reward_risk': v['profit']/v['loss']}
                  for k, v in stress.items()}
        if rr < risk['minimum_reward_risk_after_costs']:
            return output('risk', 'REJECT', ['NET_REWARD_RISK_TOO_LOW'], symbol=symbol,
                          net_reward_risk=rr, minimum_required=risk['minimum_reward_risk_after_costs'])
        return output('risk', 'PASS_INDICATIVE', [], symbol=symbol, direction=c['direction'],
                      proposed_quantity=quantity, reference_price=price,
                      stop_price=a['stop_price'], target_price=a['target_price'],
                      expected_stop_loss_usd=a['loss'], expected_target_profit_usd=a['profit'],
                      notional_with_reserve_usd=a['reserve'], net_reward_risk=rr,
                      risk_budget_usd=budget, slippage_stress=stress,
                      note='Not an order; gap risk can exceed estimate. Recompute using actual execution price.')


class PortfolioFinalDecision:
    """最終決策員：核對同批研究與小盾結果；只形成模擬判斷，永不授權訂單。"""

    def run(self, rules, batch, risk_report, stages):
        records = {}
        stale = (risk_report.get('batch_id') != batch['batch_id']
                 or risk_report.get('research_scope_sha256') != batch['research_scope_sha256'])
        for symbol in batch['symbols']:
            reasons = []
            if stale:
                reasons.append('RISK_RESULT_NOT_SAME_BATCH')
            for name in ('chart', 'news', 'sentiment'):
                stage = stages.get(name) or {}
                if (stage.get('source_scan_id') != batch['source_scan_id']
                        or stage.get('research_scope_sha256') != batch['research_scope_sha256']):
                    reasons.append(f'{name.upper()}_NOT_SAME_BATCH')
            chart = ((stages.get('chart') or {}).get('records') or {}).get(symbol, {})
            if chart.get('review', {}).get('status') != 'REVIEWED':
                reasons.append('CHART_INDICATORS_NOT_REVIEWED')
            risk = (risk_report.get('records') or {}).get(symbol) or output('risk', 'WAIT', ['RISK_NOT_RUN'])
            reasons.extend(risk['reasons'])
            if risk['status'] == 'REJECT':
                status = 'REJECT'
            elif risk['status'] == 'PASS_INDICATIVE' and not reasons:
                status = 'SIMULATION_CANDIDATE'
                reasons.append('SIMULATION_LEDGER_NOT_CONNECTED')
            else:
                status = 'WAIT'
            records[symbol] = output('final', status, sorted(set(reasons)), symbol=symbol,
                                     order_authorized=False)
        return {'agent': 'final', 'rule_version': rules['rule_version'], 'batch_id': batch['batch_id'],
                'records': records, 'order_authorized': False,
                'note': '模擬判斷，不是訂單；新聞及社群只作參考，不能批准或阻止交易。'}


def new_cash_account(rules, created_at):
    """Owner-approved (2026-12-09) cash-only simulation account; no positions, no orders."""
    equity = rules['risk']['initial_equity_usd']
    return {'status': 'initialized', 'mode': 'simulation_only', 'base_currency': 'USD',
            'created_at': created_at, 'rule_version': rules['rule_version'],
            'equity': equity, 'day_start_equity': equity, 'day_pnl': 0, 'cash': equity,
            'positions': [], 'pending_orders': [], 'valuation_as_of': created_at,
            'note': 'Simulation cash only. Not a broker account; no orders are placed.'}


def mark_cash_only(account, as_of):
    """A cash-only account's value does not depend on quotes, so it is valid at any batch time."""
    if (account and account.get('positions') == [] and account.get('pending_orders') == []
            and finite(account.get('cash')) and account.get('cash') == account.get('equity')
            and account.get('day_pnl') == 0):
        return {**account, 'valuation_as_of': as_of}
    return account


def init_cash_account(path, created_at):
    path = Path(path)
    if path.exists():
        raise FileExistsError(f'{path} already exists; not overwritten')
    account = new_cash_account(load_rules(), created_at)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(account, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return account


def run_portfolio(rules, batch, account, stages, candidates=(), daily_closes=None):
    """複製輸入後執行小盾及最終決策員；若規則被改動即報錯。"""
    rules, account = [json.loads(json.dumps(v, allow_nan=False)) for v in (rules, account)]
    before = digest(rules)
    validate_rules(rules)
    risk = PortfolioRiskManager().run(rules, batch, account, candidates, daily_closes)
    final = PortfolioFinalDecision().run(rules, batch, risk, stages)
    if digest(rules) != before:
        raise RuntimeError('Rule mutation detected')
    return {'risk': risk, 'final': final, 'order_authorized': False}


if __name__ == '__main__':
    import argparse
    from datetime import datetime, timezone
    parser = argparse.ArgumentParser(description='Initialise the cash-only simulation account (never overwrites).')
    parser.add_argument('command', choices=['init-account'])
    parser.add_argument('--path', default=str(ROOT / 'reports/office-pipeline/sim-account.json'))
    args = parser.parse_args()
    print(json.dumps(init_cash_account(args.path, datetime.now(timezone.utc).isoformat()), ensure_ascii=False))
