"""Loopback preview limited to office assets and saved research reports."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[3]
SITE = ROOT / 'sites/pixel-ai-office/dist'


class OfficePreview(SimpleHTTPRequestHandler):
    def do_GET(self):
        requested = unquote(urlsplit(self.path).path)
        if requested == '/__office_health':
            body = json.dumps({'service': 'pixel-ai-office', 'version': 1}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
            return
        target = (ROOT / requested.lstrip('/')).resolve()
        allowed = target.is_relative_to(SITE) or (
            target.parent == ROOT / 'reports' and target.suffix in ('.html', '.json', '.md'))
        if not allowed or '..' in Path(requested).parts:
            self.send_error(404)
            return
        self.directory = str(ROOT)
        super().do_GET()

    def list_directory(self, path):
        self.send_error(404)
        return None


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8774)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), OfficePreview)
    print(f'Local preview: http://127.0.0.1:{args.port}/sites/pixel-ai-office/dist/', flush=True)
    server.serve_forever()
