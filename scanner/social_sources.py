"""米米：從多個免費公開來源取得同批十股的原帖與媒體標題（唯讀、不繞過存取限制）。

每個來源獨立：失敗只記錄狀態，不影響其他來源。遇 403 視為拒絕、不重試；
遇 429／5xx 依 Retry-After 有上限地退避，最多重試兩次。結果按來源與網址快取，
快取有效期內不重抓。這裏只蒐集與整理證據；情緒分數保持 UNKNOWN。

用法：
  python -B -m scanner.social_sources collect   # 為目前社群批次蒐集，存 reports/mimi-sources-*.json
  python -B -m scanner.social_sources coverage --collection reports/mimi-sources-*.json
"""
import argparse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / 'data/raw/social-cache'
USER_AGENT = 'AI-Trading-Agent-research/1.0 (personal read-only research; low volume)'
CACHE_TTL = timedelta(minutes=30)
MIN_INTERVAL_SECONDS = 1.5
# Stocktwits answers a quick burst with a Cloudflare 403; space requests further apart.
HOST_INTERVAL_SECONDS = {'api.stocktwits.com': 8.0}
MAX_RETRIES = 2
MAX_RETRY_AFTER = 60
WINDOW = timedelta(hours=24)
MIN_VERIFIED_FOR_CHECKED = 5
MAX_SOCIAL_EVIDENCE = 15
MAX_HEADLINES = 8
REDDIT_SUBS = ('stocks', 'wallstreetbets', 'investing')
SOURCE_NAMES = {'stocktwits': 'Stocktwits', 'bluesky': 'Bluesky', 'mastodon': 'Mastodon',
                'reddit': 'Reddit', 'google_news': 'Google News RSS', 'yahoo_rss': 'Yahoo Finance RSS'}


class SourceError(Exception):
    def __init__(self, status, http_status=None, note=''):
        super().__init__(note or status)
        self.status, self.http_status, self.note = status, http_status, note


class Fetcher:
    """Polite HTTP GET with per-host spacing, bounded backoff and a file cache."""

    def __init__(self, cache_dir=CACHE, opener=urlopen, sleep=time.sleep, clock=time.monotonic, now=None):
        self.cache_dir, self.opener, self.sleep, self.clock = Path(cache_dir), opener, sleep, clock
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.last_hit, self.blocked = {}, {}

    def cache_path(self, url):
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + '.json')

    def get(self, url):
        host = urlparse(url).hostname
        path = self.cache_path(url)
        if path.is_file():
            saved = json.loads(path.read_text(encoding='utf-8'))
            if self.now() - datetime.fromisoformat(saved['fetched_at']) < CACHE_TTL:
                return saved['body'], saved['fetched_at'], True
        if host in self.blocked:
            # One refusal per host per run is enough; do not keep knocking.
            raise SourceError(*self.blocked[host])
        for attempt in range(MAX_RETRIES + 1):
            wait = HOST_INTERVAL_SECONDS.get(host, MIN_INTERVAL_SECONDS) - (self.clock() - self.last_hit.get(host, -1e9))
            if wait > 0:
                self.sleep(wait)
            self.last_hit[host] = self.clock()
            try:
                with self.opener(Request(url, headers={'User-Agent': USER_AGENT, 'Accept': '*/*'}), timeout=20) as response:
                    body = response.read().decode('utf-8', 'replace')
                fetched = self.now().isoformat()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({'url': url, 'fetched_at': fetched, 'body': body}), encoding='utf-8')
                return body, fetched, False
            except HTTPError as exc:
                if exc.code in (401, 403):
                    self.blocked[host] = ('BLOCKED', exc.code, f'HTTP {exc.code}：來源拒絕未登入存取，沒有繞過')
                    raise SourceError(*self.blocked[host])
                if exc.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                    retry_after = exc.headers.get('Retry-After') if exc.headers else None
                    delay = int(retry_after) if retry_after and retry_after.isdigit() else 2 ** (attempt + 1)
                    if delay > MAX_RETRY_AFTER:
                        break
                    self.sleep(delay)
                    continue
                status = 'RATE_LIMITED' if exc.code == 429 else 'ERROR'
                self.blocked[host] = (status, exc.code, f'HTTP {exc.code}：已退避 {attempt} 次後停止')
                raise SourceError(*self.blocked[host])
            except (URLError, TimeoutError, OSError) as exc:
                raise SourceError('ERROR', None, f'{type(exc).__name__}: {exc}')
        self.blocked[host] = ('RATE_LIMITED', 429, 'Retry-After 過長，停止本輪')
        raise SourceError(*self.blocked[host])


def clean(text, limit=280):
    text = html.unescape(re.sub(r'<[^>]+>', ' ', text or ''))
    text = re.sub(r'\s+', ' ', text).strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


def mentions(text, ticker):
    return re.search(r'(?<![A-Za-z0-9])\$' + re.escape(ticker) + r'(?![A-Za-z0-9])', text or '', re.I) is not None


def https(url):
    parsed = urlparse(url or '')
    return parsed.scheme == 'https' and bool(parsed.hostname) and not parsed.username and not parsed.password


def iso(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    if parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat()


def item(source, kind, ident, url, author, published, text, fetched, extra=None):
    return {'id': f'{source}:{ident}', 'source': source, 'kind': kind, 'url': url, 'author': author,
            'published_at': iso(published), 'fetched_at': fetched, 'excerpt': clean(text), **(extra or {})}


def stocktwits(fetch, ticker, name):
    url = f'https://api.stocktwits.com/api/2/streams/symbol/{quote(ticker)}.json'
    body, fetched, cached = fetch.get(url)
    data = json.loads(body)
    out = []
    for m in data.get('messages', []):
        user = (m.get('user') or {}).get('username') or 'unknown'
        tag = ((m.get('entities') or {}).get('sentiment') or {}).get('basic')
        out.append(item('stocktwits', 'social_post', m['id'], f'https://stocktwits.com/{quote(user)}/message/{m["id"]}',
                        user, m.get('created_at'), m.get('body'), fetched, {'self_tag': tag}))
    return out, url, cached


def bluesky(fetch, ticker, name):
    url = 'https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?' + urlencode({'q': '$' + ticker, 'sort': 'latest', 'limit': 50})
    body, fetched, cached = fetch.get(url)
    out = []
    for p in json.loads(body).get('posts', []):
        text = (p.get('record') or {}).get('text', '')
        if not mentions(text, ticker):
            continue
        handle = (p.get('author') or {}).get('handle', 'unknown')
        rkey = p['uri'].rsplit('/', 1)[-1]
        out.append(item('bluesky', 'social_post', rkey, f'https://bsky.app/profile/{quote(handle)}/post/{quote(rkey)}',
                        handle, (p.get('record') or {}).get('createdAt'), text, fetched))
    return out, url, cached


def mastodon(fetch, ticker, name):
    url = f'https://mastodon.social/api/v1/timelines/tag/{quote(ticker)}?limit=40'
    body, fetched, cached = fetch.get(url)
    out = []
    for p in json.loads(body):
        text = clean(p.get('content'), 2000)
        if not mentions(text, ticker) or not https(p.get('url')):
            continue
        out.append(item('mastodon', 'social_post', p['id'], p['url'], (p.get('account') or {}).get('acct', 'unknown'),
                        p.get('created_at'), text, fetched))
    return out, url, cached


def reddit(fetch, ticker, name):
    out, urls, cached_all = [], [], True
    for sub in REDDIT_SUBS:
        url = f'https://www.reddit.com/r/{sub}/search.json?' + urlencode(
            {'q': ticker, 'restrict_sr': 1, 'sort': 'new', 't': 'day', 'limit': 25})
        urls.append(url)
        body, fetched, cached = fetch.get(url)
        cached_all &= cached
        for child in json.loads(body).get('data', {}).get('children', []):
            d = child.get('data', {})
            text = (d.get('title') or '') + ' ' + (d.get('selftext') or '')
            if not (mentions(text, ticker) or re.search(r'\b' + re.escape(ticker) + r'\b', d.get('title') or '')):
                continue
            created = datetime.fromtimestamp(d['created_utc'], timezone.utc).isoformat() if d.get('created_utc') else None
            out.append(item('reddit', 'social_post', d.get('id'), 'https://www.reddit.com' + d.get('permalink', ''),
                            d.get('author', 'unknown'), created, text, fetched, {'community': 'r/' + sub}))
    return out, urls[0], cached_all


def rss_items(body):
    root = ET.fromstring(body)
    for node in root.iter('item'):
        yield {k: (node.findtext(k) or '').strip() for k in ('title', 'link', 'pubDate', 'guid', 'source')}


def google_news(fetch, ticker, name):
    query = f'"{name}" OR "${ticker}" stock when:2d' if name else f'"{ticker}" stock when:2d'
    url = 'https://news.google.com/rss/search?' + urlencode({'q': query, 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})
    body, fetched, cached = fetch.get(url)
    out = []
    for n in rss_items(body):
        if https(n['link']):
            ident = hashlib.sha256(n['link'].encode()).hexdigest()[:16]
            out.append(item('google_news', 'news_headline', ident, n['link'], n['source'] or 'Google News',
                            n['pubDate'], n['title'], fetched))
    return out, url, cached


def yahoo_rss(fetch, ticker, name):
    url = 'https://feeds.finance.yahoo.com/rss/2.0/headline?' + urlencode({'s': ticker, 'region': 'US', 'lang': 'en-US'})
    body, fetched, cached = fetch.get(url)
    out = []
    for n in rss_items(body):
        if https(n['link']):
            out.append(item('yahoo_rss', 'news_headline', n['guid'] or n['link'], n['link'], 'Yahoo Finance',
                            n['pubDate'], n['title'], fetched))
    return out, url, cached


SOURCES = {'stocktwits': stocktwits, 'bluesky': bluesky, 'mastodon': mastodon, 'reddit': reddit,
           'google_news': google_news, 'yahoo_rss': yahoo_rss}


def fingerprint(text):
    text = re.sub(r'https?://\S+|\$[A-Za-z]+|[^a-z0-9 ]', ' ', (text or '').lower())
    return ' '.join(text.split())[:120]


def dedupe(items):
    """Drop repeated IDs and verbatim reposts; keep the earliest, count the copies."""
    seen_ids, by_text, result = set(), {}, []
    for it in sorted(items, key=lambda i: i['published_at'] or '9999'):
        if it['id'] in seen_ids:
            continue
        seen_ids.add(it['id'])
        key = (it['kind'], fingerprint(it['excerpt']))
        if len(key[1]) >= 25 and key in by_text:
            by_text[key]['duplicate_copies'] = by_text[key].get('duplicate_copies', 0) + 1
            continue
        by_text[key] = it
        result.append(it)
    return result


def collect_symbol(fetch, symbol, name, window_start, window_end, sources=SOURCES):
    ticker = symbol.split(':')[-1]
    status, items = {}, []
    for key, fn in sources.items():
        try:
            found, url, cached = fn(fetch, ticker, name)
            inside = [i for i in found if i['published_at'] and window_start <= datetime.fromisoformat(i['published_at']) <= window_end]
            status[key] = {'status': ('CACHED' if cached else 'OK') if found else 'EMPTY', 'url': url,
                           'returned': len(found), 'in_window': len(inside)}
            items.extend(found)
        except SourceError as exc:
            status[key] = {'status': exc.status, 'http_status': exc.http_status, 'note': exc.note}
        except (ValueError, KeyError, ET.ParseError) as exc:
            status[key] = {'status': 'ERROR', 'note': f'回應格式無法解析：{type(exc).__name__}'}
    items = [i for i in dedupe(items) if https(i['url'])]
    for i in items:
        i['strict_window_verified'] = bool(i['published_at'] and window_start <= datetime.fromisoformat(i['published_at']) <= window_end)
    return {'symbol': symbol, 'source_status': status, 'items': items}


def collect(batch, names, now=None, fetch=None):
    now = now or datetime.now(timezone.utc)
    fetch = fetch or Fetcher()
    start = now - WINDOW
    return {'schema': 'mimi-source-collection-v1', 'batch_id': batch['batch_id'],
            'source_scan_id': batch['source_scan_id'], 'collected_at': now.isoformat(),
            'window_start': start.isoformat(), 'window_end': now.isoformat(),
            'symbols': {s: collect_symbol(fetch, s, names.get(s), start, now) for s in batch['symbols']},
            'order_authorized': False}


def status_line(status):
    labels = {'OK': '已取得', 'CACHED': '快取', 'EMPTY': '沒有相關內容', 'BLOCKED': '被拒', 'RATE_LIMITED': '限流', 'ERROR': '失敗'}
    parts = []
    for key, s in status.items():
        text = labels.get(s['status'], s['status'])
        if s['status'] in ('OK', 'CACHED'):
            text += f" {s['returned']} 則（24 小時內 {s['in_window']}）"
        elif s.get('http_status'):
            text += f" HTTP {s['http_status']}"
        parts.append(f"{SOURCE_NAMES.get(key, key)}：{text}")
    return '；'.join(parts)


def balanced(items, limit):
    """Newest first within each platform, taken in turn so one busy feed cannot fill the sample."""
    queues = {}
    for it in sorted(items, key=lambda i: i['published_at'], reverse=True):
        queues.setdefault(it['source'], []).append(it)
    picked = []
    while len(picked) < limit and any(queues.values()):
        for key in sorted(queues):
            if queues[key] and len(picked) < limit:
                picked.append(queues[key].pop(0))
    return sorted(picked, key=lambda i: i['published_at'], reverse=True)


def coverage_from_collection(collection, now=None):
    """Mechanical sentiment-coverage-v1: evidence + per-source status, aggregate sentiment UNKNOWN."""
    now = now or datetime.now(timezone.utc)
    records = {}
    for symbol, data in collection['symbols'].items():
        social = [i for i in data['items'] if i['kind'] == 'social_post']
        evidence = balanced([i for i in social if i['strict_window_verified']], MAX_SOCIAL_EVIDENCE)
        headlines = sorted([i for i in data['items'] if i['kind'] == 'news_headline' and i['strict_window_verified']],
                           key=lambda i: i['published_at'], reverse=True)[:MAX_HEADLINES]
        verified = sum(e['strict_window_verified'] for e in evidence)
        line = status_line(data['source_status'])
        platforms = sorted({SOURCE_NAMES[e['source']] for e in evidence})
        if verified >= MIN_VERIFIED_FOR_CHECKED:
            note = f"24 小時內可核時原帖 {verified} 則（{'、'.join(platforms)}）；只是公開樣本，不代表整體情緒。"
        elif evidence:
            note = f"只取得 {verified} 則可核時原帖，樣本不足，不作整體判斷。"
        else:
            note = '各社群來源本輪都沒有可歸屬這隻股票的 24 小時內原帖；不等於零討論。'
        sources = [{'name': SOURCE_NAMES[k], 'url': v['url'],
                    'coverage_note': f"{collection['collected_at']} 取得；{v['returned']} 則，24 小時內 {v['in_window']} 則"}
                   for k, v in data['source_status'].items() if v.get('url') and v['status'] in ('OK', 'CACHED', 'EMPTY')]
        records[symbol] = {
            'status': 'CHECKED' if verified >= MIN_VERIFIED_FOR_CHECKED else 'GAP',
            'checked_at': collection['collected_at'], 'window_start': collection['window_start'],
            'window_end': collection['window_end'], 'sample_count': len(evidence), 'verified_sample_count': verified,
            'sentiment': 'UNKNOWN', 'buzz_change': None,
            'evidence': [{**e, 'summary': e['excerpt']} for e in evidence],
            'media_context': headlines, 'source_status': data['source_status'], 'source_status_line': line,
            'risk_note': note + ' 來源狀態：' + line, 'sources': sources}
    return {'schema': 'sentiment-coverage-v1', 'batch_id': collection['batch_id'],
            'source_scan_id': collection['source_scan_id'], 'generated_at': now.isoformat(),
            'collection_schema': collection['schema'], 'records': records, 'order_authorized': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['collect', 'coverage'])
    parser.add_argument('--collection', type=Path)
    parser.add_argument('--rerun-active', action='store_true',
                        help='Re-collect for the active fixed batch even if social research was already returned')
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    if args.action == 'collect':
        from scanner.research_cycle import social_pending
        from scanner import office_pipeline as p
        pending = social_pending()
        if not pending and args.rerun_active:
            w, scan = p.read_stage('workflow'), p.read_stage('scanner')
            if w and scan and w['source_scan_id'] == scan['scan_id']:
                pending = [{'batch_id': w['cycle_id'], 'source_scan_id': w['source_scan_id'], 'symbols': w['symbols']}]
        if not pending:
            print(json.dumps({'status': 'NO_PENDING_SOCIAL_BATCH'}))
            return
        batch = pending[0]
        names = {r['symbol']: r.get('description') for r in p.read_stage('scanner')['chart_queue']}
        result = collect(batch, names)
        target = ROOT / 'reports' / f"mimi-sources-{batch['batch_id']}-{stamp}.json"
        target.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
        print(json.dumps({'status': 'SAVED', 'collection': str(target.relative_to(ROOT)),
                          'items_per_symbol': {s: len(d['items']) for s, d in result['symbols'].items()}}))
    else:
        path = args.collection.resolve()
        if path.parent != ROOT / 'reports' or path.suffix != '.json':
            parser.error('Collection must be a JSON file directly inside reports/')
        coverage = coverage_from_collection(json.loads(path.read_text(encoding='utf-8')))
        target = ROOT / 'reports' / f"mimi-social-{coverage['batch_id']}-{stamp}.json"
        target.write_text(json.dumps(coverage, ensure_ascii=False, indent=1), encoding='utf-8')
        print(json.dumps({'status': 'SAVED', 'coverage': str(target.relative_to(ROOT)),
                          'checked': sum(r['status'] == 'CHECKED' for r in coverage['records'].values())}))


if __name__ == '__main__':
    main()
