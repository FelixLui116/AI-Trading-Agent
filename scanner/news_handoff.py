"""Queue completed Xiaosen rankings and publish their news status to the local office."""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from trading_team.agents import timestamp

from .news_analysis import is_placeholder, normalize_analysis, pending_note
from .sync_office_news import atomic_write
from .sync_office_scan import DIST, ROOT, relative_link

QUEUE = ROOT / 'reports' / 'news-handoffs'
TICKER = re.compile(r'(?:NASDAQ|NYSE|AMEX):[A-Z0-9.\-]+')


def queue_ranking(result, source):
    # Legacy ranking imports cannot replace the current Stock Monitor handoff.
    return None


def queue_scanner(scanner):
    from scanner.office_pipeline import read_stage, stage_file, write_atomic
    symbols = [r['symbol'] for r in scanner['chart_queue']]
    if (scanner.get('handoff_version') != 'turnover-top10-v1'
            or symbols != [r['symbol'] for r in scanner['active50'][:10]]
            or scanner.get('news_symbols') != symbols or len(set(symbols)) != 10
            or not all(TICKER.fullmatch(s) for s in symbols)
            or scanner['coverage']['retrieval_completed'] is not True):
        raise ValueError('News requires the same complete turnover top ten as charts')
    identity = json.dumps([scanner['handoff_version'], scanner['scan_id'], scanner['research_scope_sha256']], separators=(',', ':'))
    batch = hashlib.sha256(identity.encode()).hexdigest()[:20]
    QUEUE.mkdir(exist_ok=True)
    path = QUEUE / f'{batch}.json'
    if not path.exists():
        atomic_write(path, json.dumps({'batch_id': batch, 'scan_as_of': scanner['captured_at'],
            'source_scan_id': scanner['scan_id'], 'source': scanner['local_report'],
            'handoff_version': scanner['handoff_version'], 'quote_dates': scanner['quote_dates'],
            'research_scope_sha256': scanner['research_scope_sha256'], 'symbols': symbols}, indent=2))
    prior = read_stage('news')
    if not prior or prior.get('batch_id') != batch:
        write_atomic(stage_file('news'), {
            'schema': 'office-pipeline-v1', 'stage': 'news', 'updated_at': datetime.now(timezone.utc).isoformat(),
            'policy_sha256': scanner['policy_sha256'], 'source_scan_id': scanner['scan_id'],
            'research_scope_sha256': scanner['research_scope_sha256'], 'batch_id': batch,
            'scan_as_of': scanner['captured_at'], 'symbols': symbols, 'status': 'PENDING',
            'records': {s: {'status': 'PENDING', 'sources': [],
                            'risk_note': pending_note(s, batch, scanner['captured_at'])} for s in symbols},
            'news_authority': 'reference_and_material_risk_notification_only', 'order_authorized': False})
    refresh_office()
    return load(path)


def pending_batches():
    from scanner.office_pipeline import read_stage
    workflow = read_stage('workflow')
    if workflow and workflow['roles']['news']['pending'] == 0:
        return []
    current = read_stage('news')
    if not current:
        return []
    return sorted((load(path) for path in QUEUE.glob('*.json')
                   if not path.name.endswith('.done.json')
                   and not path.with_suffix('.done.json').exists()
                   and path.stem == current['batch_id']
                   and load(path).get('handoff_version') == 'turnover-top10-v1'),
                  key=lambda item: timestamp(item['scan_as_of']))


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def refresh_office():
    from scanner.office_pipeline import read_stage
    result = read_stage('news')
    if not result:
        return
    for name in ('pixel-ai-office', 'pixel-ai-office-site'):
        atomic_write(ROOT / 'sites' / name / 'dist/news-handoff-data.js',
                     'window.NEWS_HANDOFF = ' + json.dumps(result, ensure_ascii=True).replace('<', '\\u003c') + ';\n')


def validate_coverage(batch, coverage, complete=False):
    if is_placeholder(coverage.get('batch_id')) or is_placeholder(coverage.get('source_scan_id')):
        raise ValueError('Coverage still has placeholder batch IDs; create it with --template from the active batch')
    if (coverage.get('schema') != 'news-coverage-v1' or coverage.get('batch_id') != batch['batch_id']
            or coverage.get('source_scan_id') != batch['source_scan_id']
            or set(coverage.get('records', {})) != set(batch['symbols'])):
        raise ValueError('Coverage must match all ten stocks and this scan batch')
    for symbol, record in coverage['records'].items():
        if record.get('status') not in ('CHECKED', 'GAP') or complete and record['status'] != 'CHECKED':
            raise ValueError('Coverage gaps cannot be marked complete')
        if timestamp(record['checked_at']) > datetime.now(timezone.utc):
            raise ValueError('Future news checks are invalid')
        if not record.get('risk_note') or not isinstance(record.get('sources'), list):
            raise ValueError('Each stock requires a judgment and source coverage')
        if record['status'] == 'CHECKED' and not record['sources']:
            raise ValueError('Completed checks require verifiable sources')
        for source in record['sources']:
            parsed = urlparse(source.get('url', ''))
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('News sources must be HTTPS links without credentials')
            if not source.get('name') or not source.get('coverage_note'):
                raise ValueError('Sources must explain coverage and limitations')
    return coverage['records']


def validate_news(batch, coverage, complete=False):
    """Batch checks plus per-stock news analysis (what/why/direction/when, sources and times)."""
    records = validate_coverage(batch, coverage, complete)
    errors, result = [], {}
    for symbol in batch['symbols']:
        record = dict(records[symbol])
        try:
            record['analysis'] = normalize_analysis(symbol, record)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if record['analysis'].get('gap'):
            record['gap'] = record['analysis']['gap']
        result[symbol] = record
    if errors:
        raise ValueError('；'.join(errors))
    return result


def check_records(coverage):
    """Dry run for researchers: list each stock's problems without saving or needing the local pipeline."""
    problems = {}
    for symbol, record in (coverage.get('records') or {}).items():
        try:
            normalize_analysis(symbol, record)
            if record.get('status') not in ('CHECKED', 'GAP'):
                raise ValueError(f'{symbol}：狀態須為 CHECKED 或 GAP')
        except ValueError as exc:
            problems[symbol] = str(exc)
    if is_placeholder(coverage.get('batch_id')) or is_placeholder(coverage.get('source_scan_id')):
        problems['_batch'] = 'batch_id／source_scan_id 仍是佔位符；保存前須用 --template 取得本批 ID'
    return problems


def template(batch):
    """Coverage skeleton bound to the active batch so researchers never hand-type batch IDs."""
    return {'schema': 'news-coverage-v1', 'batch_id': batch['batch_id'], 'source_scan_id': batch['source_scan_id'],
            'scan_as_of': batch['scan_as_of'], 'quote_dates': batch.get('quote_dates'),
            'records': {s: {'status': 'GAP', 'checked_at': None, 'risk_note': '', 'sources': [],
                            'analysis': {'headline': '', 'what_happened': '', 'why_it_matters': '',
                                         'direction': 'UNCLEAR', 'direction_basis': '', 'next_watch': '',
                                         'event_at': None, 'watch_from': None, 'sources': []},
                            'gap': {'missing': '', 'affects': '', 'attempted': []}}
                        for s in batch['symbols']}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--complete', metavar='BATCH_ID')
    parser.add_argument('--progress', metavar='BATCH_ID')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--coverage', type=Path)
    parser.add_argument('--template', type=Path, help='Write a coverage skeleton for the active batch')
    parser.add_argument('--check', type=Path, help='Validate a coverage file without saving')
    args = parser.parse_args()
    if args.check:
        problems = check_records(load(args.check))
        print(json.dumps({'ok': not problems, 'problems': problems}, ensure_ascii=False, indent=2))
        raise SystemExit(1 if problems else 0)
    if args.template:
        batches = pending_batches()
        if len(batches) != 1:
            parser.error('No single active news batch to template')
        if args.template.exists():
            parser.error('Template path already exists; choose a new file')
        atomic_write(args.template, json.dumps(template(batches[0]), ensure_ascii=False, indent=2))
        print(json.dumps({'template': str(args.template), 'batch_id': batches[0]['batch_id']}))
        return
    if not args.complete and not args.progress:
        print(json.dumps(pending_batches(), ensure_ascii=True))
        return
    batch_id = args.complete or args.progress
    if args.complete and args.progress:
        parser.error('Choose either progress or complete')
    if not re.fullmatch('[a-f0-9]{20}', batch_id):
        parser.error('Invalid batch ID')
    batch = QUEUE / f'{batch_id}.json'
    if not batch.is_file() or not args.report or not args.coverage:
        parser.error('A queued batch and saved report are required')
    report = args.report.resolve()
    if report.parent != ROOT / 'reports' or report.suffix != '.md' or not report.is_file():
        parser.error('Report must be a saved Markdown file directly inside reports/')
    coverage_path = args.coverage.resolve()
    if coverage_path.parent != ROOT / 'reports' or coverage_path.suffix != '.json' or not coverage_path.is_file():
        parser.error('Coverage must be a saved JSON file directly inside reports/')
    queued = load(batch)
    try:
        records = validate_news(queued, load(coverage_path), complete=bool(args.complete))
    except (KeyError, ValueError) as exc:
        parser.error(str(exc))
    done = QUEUE / f'{batch_id}.done.json'
    if args.complete and not done.exists():
        atomic_write(done, json.dumps({'report_href': relative_link(report),
                                      'checked_at': datetime.now(timezone.utc).isoformat()}))
    from scanner.office_pipeline import read_stage, stage_file, write_atomic, publish_local
    from scanner.research_cycle import batch_lock
    with batch_lock():
        current = read_stage('news')
        if current and current['batch_id'] == batch_id:
            current.update(updated_at=datetime.now(timezone.utc).isoformat(),
                           status='CHECKED' if args.complete else 'PARTIAL', records=records,
                           report_href=relative_link(report), report_text=report.read_text(encoding='utf-8')[:100000])
            write_atomic(stage_file('news'), current)
            refresh_office()
            publish_local()


if __name__ == '__main__':
    main()
