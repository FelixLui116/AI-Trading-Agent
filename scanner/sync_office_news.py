"""Connect an existing single-run news review to the local office; no news fetching."""
import argparse
import html
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .sync_office_scan import DIST, ROOT, relative_link

STATUS = {
    'NO_CONFIRMED_NEW_POSITIVE_CATALYST': ('持續風險 · 新催化劑未明', 'risk'),
    'CONFIRMED_COMPANY_RELEASE': ('公司原文已核實', 'confirmed'),
    'REPORTED_NOT_COMPANY_CONFIRMED': ('媒體報道 · 交易未確認', 'reported'),
    'CONFIRMED_RESULTS_CONSENSUS_PROVIDER_SPECIFIC': ('實績已核實 · 共識有差異', 'confirmed'),
    'BOARD_PROPOSAL_CORROBORATED_NOT_COMPLETED': ('董事會提案 · 尚未交割', 'proposal'),
}


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Times must include timezone')
    return result


def london(value):
    return timestamp(value).astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m-%d %H:%M %Z')


def snapshot_from_report(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT / 'reports'):
        raise ValueError('Use a saved report inside reports/')
    r = json.loads(path.read_text(encoding='utf-8-sig'))
    if (r.get('schema') != 'awen-news-catalyst-review-v1'
            or r.get('run_mode') != 'single_run_chat_research'
            or r.get('order_authorized') is not False or r.get('schedule_enabled') is not False):
        raise ValueError('Only read-only single-run news reviews are supported')
    start, end, checked = [timestamp(r[k]) for k in ('window_start', 'as_of', 'last_checked_at')]
    if start >= end or checked < end:
        raise ValueError('Invalid review window')
    events = r['events']
    if not events or len({e['ticker'] for e in events}) != len(events):
        raise ValueError('Review requires distinct stock tickers')
    if r['symbols'] != ['NASDAQ:' + e['ticker'] for e in events]:
        raise ValueError('Symbol list differs from events')
    headlines = [h for row in r['headline_coverage'] for h in row['window_headlines']]
    if len(headlines) != r['window_headline_count'] or any(not start <= timestamp(h['published_at']) <= end for h in headlines):
        raise ValueError('Headline count or timestamps differ from evidence')
    for e in events:
        if e['status'] not in STATUS or not e['facts'] or not e['next_check'] or not e['sources']:
            raise ValueError('Incomplete review')
        for source in e['sources']:
            u = urlsplit(source['url'])
            if u.scheme != 'https' or not u.netloc or u.username or u.password:
                raise ValueError('Source must be a public HTTPS URL')
    events = [{**e, 'status_label': STATUS[e['status']][0], 'tone': STATUS[e['status']][1]} for e in events]
    return {
        'schema': 'office-news-summary-v1', 'agent_id': 'news', 'status': 'completed',
        'run_id': path.stem, 'as_of': r['as_of'], 'window_start': r['window_start'],
        'last_checked_at': r['last_checked_at'], 'synced_at': datetime.now(timezone.utc).isoformat(),
        'window_hours': (end - start).total_seconds() / 3600,
        'counts': {'stocks': len(events), 'headlines': len(headlines),
                   'company_verified': sum(e['tone'] == 'confirmed' for e in events),
                   'unconfirmed_reports': sum(e['tone'] == 'reported' for e in events)},
        'events': events, 'report_href': relative_link(path.with_suffix('.html')),
        'data_href': relative_link(path), 'order_authorized': False, 'schedule_enabled': False,
    }


def render_report(s):
    esc = lambda value: html.escape(str(value), quote=True)
    cards = []
    for e in s['events']:
        facts = ''.join('<li>' + esc(f) + '</li>' for f in e['facts'])
        sources = ''.join(f'<li><a href="{esc(x["url"])}" target="_blank" rel="noopener noreferrer">{esc(x["name"])} ↗</a> <small>（' + ('已讀全文' if x['access'] == 'full_text' else '搜尋擷取／轉載，原始全文讀取有限') + '）</small></li>' for x in e['sources'])
        timing = london(e['published_at']) if e.get('published_at') else e.get('source_date', '見來源')
        background = '窗口內消息' if e['in_window'] else '窗口外背景 · 持續風險'
        deadline = f'<p class="deadline">文件所列期限：{esc(london(e["event_deadline"]))}。此為報告記錄，最新申請及上市狀態需重新核查。</p>' if e.get('event_deadline') else ''
        cards.append(f'<article class="event {esc(e["tone"])}" id="{esc(e["ticker"])}"><header><div><b class="ticker">{esc(e["ticker"])}</b><h2>{esc(e["issuer"])}</h2></div><span class="badge">{esc(e["status_label"])}</span></header><p class="muted">{esc(timing)} · {background}</p>{deadline}<h3>事實／報道</h3><ul>{facts}</ul><h3>阿聞判斷</h3><p>{esc(e["judgment"])}</p><h3>下一項核查</h3><p>{esc(e["next_check"])}</p><details><summary>來源與讀取範圍</summary><ul>{sources}</ul></details></article>')
    nav = ''.join(f'<a href="#{esc(e["ticker"])}">{esc(e["ticker"])}</a>' for e in s['events'])
    c = s['counts']
    return f'''<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>阿聞 · 六股新聞催化劑核查</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f4ed;color:#293e35;font:15px/1.85 system-ui,"Microsoft JhengHei",sans-serif}}main{{max-width:1120px;margin:auto;padding:38px 24px 60px}}a{{color:#37634e;text-underline-offset:3px}}h1{{font-size:clamp(25px,4vw,38px);margin:6px 0 12px}}h2{{font-size:17px;margin:4px 0}}h3{{font-size:13px;margin:18px 0 6px}}p{{margin:8px 0}}.eyebrow{{color:#a77c3e;font-size:12px;letter-spacing:2px}}.muted,small{{color:#66756b;font-size:12px}}.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:24px 0}}.stats>div,.event,.context{{background:#fffef9;border:1px solid #dce1d3;border-radius:10px;padding:20px}}.stats b{{font-size:28px;display:block}}.stats span{{font-size:12px;color:#66756b}}nav{{display:flex;gap:10px;flex-wrap:wrap;margin:24px 0}}nav a{{background:#edf2e8;padding:5px 14px;border-radius:5px;text-decoration:none;font-size:13px}}.events{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}}.event{{border-top:3px solid #7c9c68;scroll-margin-top:20px;overflow-wrap:anywhere}}.risk{{border-top-color:#b56349}}.reported,.proposal{{border-top-color:#a77c3e}}header{{display:flex;justify-content:space-between;align-items:flex-start;gap:14px}}.ticker{{letter-spacing:1px;font-size:20px}}.badge{{font-size:11px;padding:4px 8px;background:#edf2e8;border-radius:4px;max-width:150px}}ul{{padding-left:21px;margin:6px 0}}li{{margin:6px 0}}details{{border-top:1px dashed #dce1d3;padding-top:12px;margin-top:18px;font-size:12px}}summary{{cursor:pointer;color:#37634e}}.deadline{{background:#fbf0e4;padding:12px;border-radius:6px;font-size:13px}}.context{{margin:22px 0}}.back{{display:inline-block;margin-bottom:20px;font-size:12px}}footer{{border-top:1px solid #dce1d3;margin-top:28px;padding-top:18px}}@media(max-width:700px){{.events{{grid-template-columns:1fr}}.stats{{grid-template-columns:repeat(2,1fr)}}main{{padding:24px 16px}}header{{flex-wrap:wrap}}}}
</style></head><body><main><a class="back" href="../sites/pixel-ai-office/dist/index.html#realNewsSection">← 返回 AI 辦公室</a><div class="eyebrow">阿聞 / NEWS ANALYST</div><h1>六股新聞催化劑核查</h1><p>新聞截止 <strong>{esc(london(s['as_of']))}</strong> · 最近 {s['window_hours']:g} 小時 · 已完成單次查核</p><p class="muted">窗口起點 {esc(london(s['window_start']))}；核查完成 {esc(london(s['last_checked_at']))}。本頁為已保存的研究快照，非持續即時監控。</p><div class="stats"><div><b>{c['stocks']}</b><span>研究股票</span></div><div><b>{c['company_verified']}</b><span>實績經公司原文核實</span></div><div><b>{c['unconfirmed_reports']}</b><span>未確認交易報道</span></div><div><b>{c['headlines']}</b><span>窗口內標題（含轉載）</span></div></div><div class="context"><h2>先看結論</h2><p>PARA 應優先核查上市狀態；AEHR、BLZE 有財報及上調指引；SHOP 要看預期差；SPCX 的洽談報道仍待公司確認；MU 的供應鏈資金安排須區分提案與交割。</p><p class="muted">選自小森保存掃描前五個優先覆核標的，再加 MU。新聞時間早於異動，只支持候選解釋，不能證明單一因果。</p></div><nav aria-label="股票報告索引">{nav}</nav><div class="events">{''.join(cards)}</div><section class="context"><h2>市場脈絡</h2><p>當日市場報道聚焦美國中期選舉、油價與科技公司業績分化。阿聞判斷：需要分開公司實績、指引及宏觀風險，不宜把所有事件統一歸因於 AI 題材。</p><a href="https://uk.investing.com/news/stock-market-news/us-stock-futures-steady-ahead-of-midterms-apple-dips-after-mixed-earnings-4950997" target="_blank" rel="noopener noreferrer">Investing.com 當日市場報道 ↗</a></section><footer class="muted"><p>本次主要來源：公司／SEC 原文、Yahoo Finance、Investing.com，以及 TradingView 新聞索引。部分文章只有搜尋擷取；CNBC 受 robots.txt 限制，Bloomberg 與 Investor’s Business Daily 未取得可核實的相關全文。MU 使用公告轉載，原始 MOPS 尚未直接讀取。</p><p>128 則為窗口內標題數，含同事件轉載，並非 128 宗獨立事件。行情延遲、共識及價格反應未全面獨立核實；沒有估值、買賣指示、排程或訂單。</p><a href="{esc(Path(s['data_href']).name)}">來源及核查 JSON</a></footer></main></body></html>'''


def atomic_write(path, content):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.news-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    path = parser.parse_args().report.resolve()
    snapshot = snapshot_from_report(path)
    atomic_write(path.with_suffix('.html'), render_report(snapshot))
    encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    atomic_write(DIST / 'news-data.js', 'window.OFFICE_NEWS = ' + encoded + ';\n')
    print(json.dumps({'synced': True, 'run_id': snapshot['run_id'], 'stocks': len(snapshot['events'])}))


if __name__ == '__main__':
    main()
