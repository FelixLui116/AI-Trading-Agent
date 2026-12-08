"""Expose saved MU chart analysis and read-only risk/decision gates to the office.

The market snapshot remains historical. No rule activation or ledger writes.
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .agents import run_team

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'sites/pixel-ai-office/dist'


def build_team_snapshot():
    source = ROOT / 'data/normalized/MU-tradingview-20261028-snapshot.json'
    snapshot = json.loads(source.read_text(encoding='utf-8-sig'))
    rules = json.loads((ROOT / 'rules/draft-v0.3.json').read_text(encoding='utf-8-sig'))
    account = json.loads((ROOT / 'ledger/account.json').read_text(encoding='utf-8-sig'))
    if snapshot.get('synthetic') is not False or snapshot.get('analysis_mode') != 'historical_import':
        raise ValueError('Expected a verified non-synthetic historical market snapshot')
    result = run_team(snapshot, rules, account)
    if result.get('order_authorized') is not False or 'agents' not in result:
        raise ValueError('Read-only team analysis did not produce a valid result')
    roles = {x['agent']: x for x in result['agents']}
    needed = ['equity', 'day_start_equity', 'day_pnl', 'gross_notional', 'open_stop_risk', 'group_stop_risk', 'entries_today', 'valuation_as_of', 'session_date']
    return {
        'schema': 'office-team-connections-v1',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'historical': True, 'synthetic': False, 'symbol': snapshot['symbol'],
        'analysis_as_of': snapshot['as_of'], 'last_bar_end': snapshot['bars'][-1]['end'],
        'source_href': '../../../reports/MU-tradingview-20261028-agents.json',
        'source_note': '既有 MU 真實歷史資料，非本次最新市場訊號。',
        'chart': roles['chart'], 'risk': roles['risk'], 'decision': roles['final'],
        'metrics': roles['opportunity'].get('metrics', {}),
        'bars': [{'end': b['end'], 'close': b['close']} for b in snapshot['bars'][-60:]],
        'account': {'status': account.get('status'), 'initialized': account.get('status') == 'initialized',
                    'missing_fields': [k for k in needed if account.get(k) is None]},
        'rules': {'version': rules['rule_version'], 'status': rules['status'],
                  'symbol': rules['scope']['symbol'], 'per_trade_risk_fraction': rules['risk']['per_trade_stop_risk_equity_fraction'],
                  'minimum_net_reward_risk': rules['risk']['minimum_reward_risk_after_costs']},
        'order_authorized': False,
    }


def main():
    data = build_team_snapshot()
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    fd, temp = tempfile.mkstemp(dir=DIST, prefix='.team-data-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('window.OFFICE_TEAM = ' + encoded + ';\n')
        os.replace(temp, DIST / 'team-data.js')
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print(json.dumps({'synced': True, 'symbol': data['symbol'], 'historical': True,
                      'chart': data['chart']['status'], 'risk': data['risk']['status'],
                      'decision': data['decision']['status'], 'order_authorized': False}))


if __name__ == '__main__':
    main()
