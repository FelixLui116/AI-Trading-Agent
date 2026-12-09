from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError

from scanner import social_sources as ss

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 9, 17, tzinfo=timezone.utc)


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def opener_for(results, calls):
    def opener(request, timeout):
        calls.append(request.full_url)
        result = results.pop(0)
        if isinstance(result, int):
            headers = {'Retry-After': '3'} if result == 429 else {}
            raise HTTPError(request.full_url, result, 'x', headers, None)
        return Response(result.encode())
    return opener


class SocialSourceTests(unittest.TestCase):
    def fetcher(self, directory, results, calls, sleeps):
        return ss.Fetcher(directory, opener=opener_for(results, calls), sleep=sleeps.append,
                          clock=lambda: 1000.0 + len(calls) * 100, now=lambda: NOW)

    def test_forbidden_is_not_retried_and_blocks_host_for_run(self):
        calls, sleeps = [], []
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as d:
            f = self.fetcher(d, [403], calls, sleeps)
            with self.assertRaises(ss.SourceError) as first:
                f.get('https://www.reddit.com/r/stocks/search.json?q=MU')
            with self.assertRaises(ss.SourceError):
                f.get('https://www.reddit.com/r/wallstreetbets/search.json?q=MU')
        self.assertEqual(first.exception.status, 'BLOCKED')
        self.assertEqual(len(calls), 1)

    def test_rate_limit_backs_off_with_retry_after_then_caches(self):
        calls, sleeps = [], []
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as d:
            f = self.fetcher(d, [429, '{"ok":1}'], calls, sleeps)
            body, _, cached = f.get('https://api.example.test/x')
            self.assertEqual((body, cached), ('{"ok":1}', False))
            self.assertIn(3, sleeps)
            body, _, cached = f.get('https://api.example.test/x')
            self.assertTrue(cached)
        self.assertEqual(len(calls), 2)

    def test_repeated_rate_limit_stops_after_bounded_retries(self):
        calls, sleeps = [], []
        with tempfile.TemporaryDirectory(dir=ROOT / 'reports/qa') as d:
            f = self.fetcher(d, [429, 429, 429], calls, sleeps)
            with self.assertRaises(ss.SourceError) as err:
                f.get('https://api.example.test/y')
        self.assertEqual(err.exception.status, 'RATE_LIMITED')
        self.assertEqual(len(calls), ss.MAX_RETRIES + 1)

    def post(self, source, ident, minutes, text, kind='social_post', url=None):
        return ss.item(source, kind, ident, url or f'https://example.test/{source}/{ident}', 'a',
                       (NOW - timedelta(minutes=minutes)).isoformat(), text, NOW.isoformat())

    def test_one_failing_source_keeps_others_and_dedupes_reposts(self):
        text = '$MU buyback limits expired today and the stock is moving hard on volume'

        def good(fetch, ticker, name):
            return [self.post('stocktwits', 1, 5, text), self.post('stocktwits', 2, 4, text),
                    self.post('stocktwits', 3, 60 * 30, '$MU older than the window, kept but unverified')], 'https://x.test', False

        def bad(fetch, ticker, name):
            raise ss.SourceError('BLOCKED', 403, 'refused')
        result = ss.collect_symbol(None, 'NASDAQ:MU', None, NOW - ss.WINDOW, NOW, {'stocktwits': good, 'reddit': bad})
        self.assertEqual(result['source_status']['reddit']['status'], 'BLOCKED')
        self.assertEqual(result['source_status']['stocktwits']['in_window'], 2)
        self.assertEqual(len(result['items']), 2)
        kept = {i['id']: i for i in result['items']}
        self.assertEqual(set(kept), {'stocktwits:1', 'stocktwits:3'})
        self.assertEqual(kept['stocktwits:1']['duplicate_copies'], 1)
        self.assertTrue(kept['stocktwits:1']['strict_window_verified'])
        self.assertFalse(kept['stocktwits:3']['strict_window_verified'])

    def test_cashtag_match_avoids_plain_word_false_positives(self):
        self.assertTrue(ss.mentions('Loading $MU here', 'MU'))
        self.assertFalse(ss.mentions('mu is a greek letter; $MUX moved', 'MU'))

    def test_coverage_is_balanced_keeps_unknown_sentiment_and_states_each_source(self):
        items = [self.post('stocktwits', i, i, f'$MU stocktwits post number {i} with distinct words') for i in range(20)]
        items += [self.post('bluesky', i, 100 + i, f'$MU bluesky post number {i} different content') for i in range(3)]
        items += [self.post('google_news', 'n1', 10, 'Micron jumps on buyback', 'news_headline')]
        for i in items:
            i['strict_window_verified'] = True
        status = {'stocktwits': {'status': 'OK', 'url': 'https://x.test', 'returned': 20, 'in_window': 20},
                  'reddit': {'status': 'BLOCKED', 'http_status': 403, 'note': 'refused'}}
        collection = {'schema': 'mimi-source-collection-v1', 'batch_id': 'b', 'source_scan_id': 's',
                      'collected_at': NOW.isoformat(), 'window_start': (NOW - ss.WINDOW).isoformat(),
                      'window_end': NOW.isoformat(),
                      'symbols': {'NASDAQ:MU': {'source_status': status, 'items': items}}}
        record = ss.coverage_from_collection(collection, NOW)['records']['NASDAQ:MU']
        self.assertEqual(record['sentiment'], 'UNKNOWN')
        self.assertIsNone(record['buzz_change'])
        self.assertEqual(record['sample_count'], ss.MAX_SOCIAL_EVIDENCE)
        self.assertEqual(sum(e['source'] == 'bluesky' for e in record['evidence']), 3)
        self.assertTrue(all(e['kind'] == 'social_post' for e in record['evidence']))
        self.assertEqual(len(record['media_context']), 1)
        self.assertIn('Reddit：被拒 HTTP 403', record['source_status_line'])

    def test_too_few_posts_stay_gap_without_scores(self):
        collection = {'schema': 'mimi-source-collection-v1', 'batch_id': 'b', 'source_scan_id': 's',
                      'collected_at': NOW.isoformat(), 'window_start': (NOW - ss.WINDOW).isoformat(),
                      'window_end': NOW.isoformat(),
                      'symbols': {'NASDAQ:MOD': {'source_status': {}, 'items': []}}}
        record = ss.coverage_from_collection(collection, NOW)['records']['NASDAQ:MOD']
        self.assertEqual(record['status'], 'GAP')
        self.assertEqual(record['sample_count'], 0)
        self.assertIn('不等於零討論', record['risk_note'])


if __name__ == '__main__':
    unittest.main()
