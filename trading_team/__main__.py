import argparse
import json
import sys
from pathlib import Path

from .agents import run_team
from .demo import make_demo


ROOT = Path(__file__).resolve().parent.parent


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def main():
    parser = argparse.ArgumentParser(description='Six-agent local analysis only. No order execution.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--demo', action='store_true', help='Artificial data; never real MU quotes')
    source.add_argument('--input', type=Path, help='Supplied snapshot JSON; see docs/agents.md')
    parser.add_argument('--rules', type=Path, default=ROOT/'rules'/'draft-v0.3.json')
    parser.add_argument('--account', type=Path, default=ROOT/'ledger'/'account.json')
    parser.add_argument('--output', type=Path, help='Optional JSON report under reports/ only')
    args = parser.parse_args()
    try:
        if args.demo:
            snapshot, account = make_demo()
        else:
            snapshot, account = load(args.input), load(args.account)
        report = run_team(snapshot, load(args.rules), account)
        rendered = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.output:
            target = args.output.resolve()
            report_root = (ROOT/'reports').resolve()
            if not target.is_relative_to(report_root) or target.suffix.lower() != '.json':
                raise ValueError('Output must be a .json file inside this project reports/ directory')
            if target.exists():
                raise ValueError('Report already exists; choose a new filename to preserve audit history')
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('x', encoding='utf-8') as handle:
                handle.write(rendered+'\n')
        print(rendered)
        return 0
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
        print(json.dumps({'status': 'BLOCKED', 'order_authorized': False,
                          'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
