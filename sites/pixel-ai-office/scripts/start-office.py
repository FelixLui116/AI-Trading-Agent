"""Start the loopback office server independently of this launcher, then open it."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[3]
URL = 'http://127.0.0.1:8774/sites/pixel-ai-office/dist/'
HEALTH = 'http://127.0.0.1:8774/__office_health'


def ready():
    try:
        with urlopen(HEALTH, timeout=1) as response:
            data = json.load(response)
        return data.get('service') == 'pixel-ai-office' and data.get('version') == 1
    except (OSError, ValueError):
        return False


def start():
    if ready():
        return False
    try:
        with socket.create_connection(('127.0.0.1', 8774), timeout=1):
            raise RuntimeError('Port 8774 is already in use by a different service; no process was stopped.')
    except OSError:
        pass
    logs = ROOT / 'reports'
    logs.mkdir(exist_ok=True)
    options = {'cwd': str(ROOT), 'stdin': subprocess.DEVNULL, 'close_fds': True}
    if os.name == 'nt':
        options['creationflags'] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        options['startupinfo'] = startup
    else:
        options['start_new_session'] = True
    script = Path(__file__).with_name('preview-office.py')
    with (logs / 'office-server.stdout.log').open('ab') as output, (logs / 'office-server.stderr.log').open('ab') as errors:
        process = subprocess.Popen([sys.executable, '-u', str(script), '--port', '8774'],
                                   stdout=output, stderr=errors, **options)
    for _ in range(24):
        if ready():
            record = {'pid': process.pid, 'started_at': datetime.now(timezone.utc).isoformat(),
                      'url': URL, 'host': '127.0.0.1', 'port': 8774,
                      'script': str(script), 'detached': True}
            (logs / 'office-server.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
            return True
        if process.poll() is not None:
            raise RuntimeError('Office server could not start; see reports/office-server.stderr.log')
        time.sleep(0.25)
    raise RuntimeError('Office server did not become ready; see reports/office-server.stderr.log')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        started = start()
        print(json.dumps({'status': 'READY', 'started_new_server': started, 'url': URL}), flush=True)
        if not args.no_browser:
            webbrowser.open(URL)
        return 0
    except (OSError, RuntimeError) as error:
        print(f'Office startup failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
