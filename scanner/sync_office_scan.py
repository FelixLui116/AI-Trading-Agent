"""Publish an existing, verified scan summary to the local pixel office.

Uses a classic JS data file so file:// works without fetch/CORS or a server.
Does not fetch prices, run agents, change trading rules, or upload anything.
"""
import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'sites/pixel-ai-office/dist'


def relative_link(path):
    return '/'.join(quote(p) for p in Path(os.path.relpath(path, DIST)).parts)


def snapshot_from_report(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT / 'reports'):
        raise ValueError('Use a report inside the project reports directory')
    report = json.loads(path.read_text(encoding='utf-8-sig'))
    if report.get('schema') != 'market-opportunity-report-v1' or report.get('mode') != 'market_watchlist_only' or report.get('order_authorized') is not False:
        raise ValueError('Only read-only market scan reports are accepted')
    captured = report.get('capture_end')
    datetime.fromisoformat(captured.replace('Z', '+00:00'))
    stem = path.stem.removesuffix('-details')
    html_path = path.with_name(stem + '.html')
    if not html_path.is_file():
        raise ValueError('The complete HTML report must exist before syncing')
    counts = report['counts']
    names = report['selected_history_symbols']
    candidates = []
    for row in report['observations']:
        if row['symbol'] not in names:
            continue
        h = row.get('hourly_confirmation', {})
        candidates.append({
            'symbol': row['symbol'], 'name': row.get('description', ''),
            'hourly_status': h.get('status', 'WAIT'), 'reasons': h.get('reasons', []),
            'all_three': h.get('all_three_conditions_met') is True,
            'hourly_volume': h.get('metrics', {}).get('relative_volume'),
            'hourly_range': h.get('hourly_range_ratio'),
            'hourly_end': h.get('latest_complete_bar_end') or h.get('quality', {}).get('latest_complete_bar_end'),
            'missing_hours': h.get('quality', {}).get('missing_expected_bar_count', 0),
            'daily_background': row.get('daily_context', {}).get('background', '未附日線背景'),
            'daily_date': row.get('daily_context', {}).get('date'),
        })
    if len(candidates) != len(names) or len(candidates) != counts['history_selected']:
        raise ValueError('Selected symbol count differs from report contents')
    if sum(x['hourly_status'] == 'REVIEWED' for x in candidates) != counts['history_reviewed']:
        raise ValueError('Reviewed count differs from candidate status')
    if sum(x['all_three'] for x in candidates) != counts['all_three_hourly_conditions_met']:
        raise ValueError('Confirmed count differs from candidate flags')
    return {
        'schema': 'office-scan-summary-v1', 'agent_id': 'scanner',
        'run_id': stem, 'status': 'completed', 'provider': 'TradingView MCP',
        'capture_start': report.get('capture_start'), 'capture_end': captured,
        'synced_at': datetime.now(timezone.utc).isoformat(),
        'market': '美股', 'horizon': report.get('observation_horizon', '未來數個交易日'),
        'counts': counts, 'coverage_complete': report.get('all_discovery_channels_retrieved') is True,
        'pages': sum(x['page_count'] for x in report.get('coverage', {}).values()),
        'report_href': relative_link(html_path), 'data_href': relative_link(path),
        'candidates': candidates,
        'quote_time_status': '篩選器逐筆報價時間與具體延遲未提供；擷取時間不是報價時間。',
        'hourly_note': report.get('latest_hourly_note', '完整小時線時間見候選明細。'),
        'order_authorized': False,
    }


def latest_report():
    candidates = []
    for path in (ROOT / 'reports').glob('*.json'):
        try:
            snap = snapshot_from_report(path)
            candidates.append((snap['capture_end'], path.stem.endswith('-details'), path, snap))
        except (ValueError, KeyError, TypeError, OSError):
            continue
    if not candidates:
        raise ValueError('No complete market scan report is available')
    return max(candidates, key=lambda item: item[:2])[3]


def write_snapshot(snapshot):
    DIST.mkdir(parents=True, exist_ok=True)
    # Escape script delimiters even though this is an external data script.
    encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    content = 'window.OFFICE_SCAN = ' + encoded + ';\n'
    fd, tmp = tempfile.mkstemp(dir=DIST, prefix='.scan-data-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.replace(tmp, DIST / 'scan-data.js')
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--report', type=Path)
    args = ap.parse_args()
    snap = snapshot_from_report(args.report) if args.report else latest_report()
    write_snapshot(snap)
    print(json.dumps({'synced': True, 'run_id': snap['run_id'], 'observations': snap['counts']['unique_observations']}, ensure_ascii=True))


if __name__ == '__main__':
    main()
