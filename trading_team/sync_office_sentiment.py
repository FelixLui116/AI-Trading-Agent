"""Connect a saved sentiment report to the local office; never fetch social data."""
import argparse
import html
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'sites/pixel-ai-office/dist'


def aware_time(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('Report times must include a timezone')
    return parsed


def source_link(url, label='查看來源 ↗'):
    parsed = urlparse(url or '')
    if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError('Source links must use HTTPS')
    return f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(label)}</a>'


def snapshot_from_report(path):
    path = Path(path).resolve()
    if path.parent != (ROOT / 'reports').resolve() or not path.is_file():
        raise ValueError('Use a JSON report directly inside project reports/')
    if not all(c.isascii() and (c.isalnum() or c in '-_.') for c in path.name) or path.suffix != '.json':
        raise ValueError('Use an ASCII report filename ending in .json')
    report = json.loads(path.read_text(encoding='utf-8-sig'))
    if (report.get('mode') != 'public_search_single_snapshot'
            or report.get('status') != 'PARTIAL_COVERAGE'
            or report.get('order_authorized') is not False
            or report.get('continuous_monitoring') is not False):
        raise ValueError('Only saved, partial-coverage research snapshots are supported')
    if aware_time(report['window_start']) >= aware_time(report['window_end']):
        raise ValueError('Invalid observation window')
    # This adapter must not turn missing classifications or baselines into scores.
    if report.get('sentiment_distribution') is not None or report.get('independently_verified_buzz_anomaly') is not None:
        raise ValueError('This report contract requires unknown sentiment and buzz scores')
    records = report['records']
    if not records or len({r['id'] for r in records}) != len(records):
        raise ValueError('Evidence IDs must be unique and nonempty')
    if any(type(r.get('strict_window_verified')) is not bool for r in records):
        raise ValueError('Every evidence record needs a verification flag')
    summary = report['office_summary']
    for key in ('headline', 'verdict', 'coverage_note', 'sentiment_note', 'buzz_note'):
        if not isinstance(summary.get(key), str) or not summary[key].strip():
            raise ValueError('Missing summary text: ' + key)
    if len(summary['topics']) != 3 or not summary['risks']:
        raise ValueError('Expected three topics and narrative risks')
    for topic in summary['topics']:
        source_link(topic['url'])
    for record in records:
        source_link(record['url'])
    snap = {
        'schema': 'office-sentiment-summary-v1', 'agent_id': 'sentiment',
        'run_id': path.stem, 'status': report['status'], 'symbol': report['symbol'],
        'window_start': report['window_start'], 'window_end': report['window_end'],
        'synced_at': datetime.now(timezone.utc).isoformat(),
        'sample_count': len(records),
        'strict_window_verified_count': sum(r['strict_window_verified'] for r in records),
        'sentiment_distribution': None, 'buzz_anomaly': None,
        'report_href': '../../../reports/' + path.with_suffix('.html').name,
        'data_href': '../../../reports/' + path.name,
        'continuous_monitoring': False, 'order_authorized': False,
        **{key: summary[key] for key in ('headline', 'verdict', 'topics', 'risks', 'coverage_note', 'sentiment_note', 'buzz_note')},
    }
    return snap, report, path


def render_report(snap, report, path):
    E = html.escape
    topics = ''.join(f'<article><h3>{E(t["title"])}</h3><p>{E(t["note"])}</p>{source_link(t["url"])}</article>' for t in snap['topics'])
    risks = ''.join(f'<li>{E(r)}</li>' for r in snap['risks'])
    records = ''.join(
        f'<tr><td>{E(r["id"])}</td><td>{E(r["source"])}<br>{E(r.get("author", ""))}</td>'
        f'<td>{E(r["summary"])}<br>{source_link(r["url"])}'
        + (f'<br>{source_link(r["observed_at_source"], "實際讀取的聚合摘錄 ↗")}' if r.get('observed_at_source') else '')
        + (f'<br>{source_link(r["crosspost_url"], "同文轉貼（不重複計數）↗")}' if r.get('crosspost_url') else '')
        + f'</td><td>{E(r.get("displayed_time", "未提供"))}<br>{"已核驗" if r["strict_window_verified"] else "完整發文時間未核驗"}</td></tr>'
        for r in report['records'])
    attention = report['external_attention_context']
    background_labels = {'dated_news_context_not_social_sample': '11 月 3 日新聞背景（不列為社群樣本）', 'official_background_outside_window': 'MU 公司公告（窗口外背景）'}
    background = ''.join(f'<li>{source_link(s["url"], background_labels.get(s["role"], "背景來源 ↗"))}</li>' for s in report['background_sources'])
    return f'''<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>米米 · MU 社群情緒試報</title><style>
:root{{color-scheme:light dark}}body{{margin:0;background:#f5f4ed;color:#293e35;font:15px/1.85 system-ui,sans-serif}}main{{max-width:1000px;margin:auto;padding:36px 22px}}h1{{font-size:28px}}h2{{font-size:20px;margin-top:30px}}h3{{font-size:16px}}a{{color:#37634e;overflow-wrap:anywhere}}.intro,article,details{{background:#fffef9;border:1px solid #dcded2;border-radius:10px;padding:20px;margin:14px 0}}.tag{{color:#8e4b54;font-weight:bold}}.topics{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}}.topics article{{margin:0}}table{{width:100%;border-collapse:collapse;font-size:13px}}th,td{{padding:12px;border-bottom:1px solid #dcded2;text-align:left;vertical-align:top}}.table-wrap{{overflow-x:auto}}.muted{{color:#68776d}}@media(max-width:700px){{.topics{{grid-template-columns:1fr}}h1{{font-size:23px}}}}@media(prefers-color-scheme:dark){{body{{background:#202d2a;color:#e4e8d7}}.intro,article,details{{background:#293a32;border-color:#536250}}a{{color:#c6d2a6}}.muted{{color:#b5c1b0}}.tag{{color:#e6b8bd}}}}</style></head>
<body><main><a href="../sites/pixel-ai-office/dist/index.html#realSentimentSection">← 返回 AI 辦公室</a>
<p class="tag">已保存試報 · 覆蓋不完整 · 非持續即時監控</p><h1>米米 · MU 社群情緒試報</h1>
<p>觀察窗口（倫敦／UTC）：{E(snap['window_start'])} 至 {E(snap['window_end'])}</p>
<div class="intro"><h2>{E(snap['headline'])}</h2><p>{E(snap['verdict'])}</p><p>{E(snap['coverage_note'])}</p><p>{E(snap['sentiment_note'])}</p></div>
<h2>目前在炒什麼</h2><div class="topics">{topics}</div><h2>傳聞及過熱跡象</h2><ul>{risks}</ul>
<p>「2027 售罄」及「20–25% 訂金鎖五年供應」未取得足以核對完整條款的原始披露；待查證不代表已判定為假。搜尋摘要不另計為貼文。</p>
<h2>熱度與覆蓋</h2><p>{E(snap['buzz_note'])}</p><p>{source_link(attention['url'], '第三方注意力統計 ↗')} 自報 {E(attention['source_displayed_update'])} 更新：MU {attention['reported_rolling_24h_mentions']} 次提及、較前期 +{attention['reported_change_percent']}%、第 {attention['reported_rank']} 名。這是資料商的滾動窗口，並非本報窗口；未獨立重建原始計數。</p>
<h2>代表性內容與證據</h2><p>{snap['sample_count']} 條質性閱讀紀錄；{snap['strict_window_verified_count']} 條完成嚴格窗口核驗。不是完整下載或隨機抽樣。</p><div class="table-wrap"><table><thead><tr><th>編號</th><th>來源／作者</th><th>內容摘要與連結</th><th>顯示時間／核驗</th></tr></thead><tbody>{records}</tbody></table></div>
<details open><summary>方法與資料限制</summary><p>個別頁面僅提供時分或相對時間，缺完整日期／時區；不把貼文內交易時間當作發文時間。部分 Stocktwits 時分若按 EST 解讀會晚於截止時間，僅作敘事背景。Reddit 目標評論未直接呈現時，依聚合摘錄描述。搜尋摘要與開啟頁面版本不同，不合併計數；舊版內容排除。</p><p>本次未取得可核實窗口內的 X 原帖，沒有同平台、同口徑歷史基準。情緒比例及獨立熱度異常狀態皆為 UNKNOWN，不等於中性；無法推論全市場代表性。</p></details>
<h2>背景資料與下一步</h2><ul>{background}</ul><p>優先核對 Apple 原始法說內容、MU 合約／售罄披露及期權成交來源。累積完整時間戳與同口徑歷史樣本後，再比較討論量、作者數及敘事變化。</p>
<p>{source_link('https://stocktwits.com/symbol/MU', 'Stocktwits 公開討論 ↗')} · <a href="{E(path.name)}">證據 JSON ↗</a> · <a href="{E(path.with_suffix('.md').name)}">原始 Markdown 試報 ↗</a></p><p class="muted">一次公開搜尋試報。頁面更新只重讀已保存結果，不蒐集新社群資料。</p></main></body></html>'''


def atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.sentiment-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    snap, report, path = snapshot_from_report(args.report)
    rendered = render_report(snap, report, path)
    encoded = json.dumps(snap, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    # Publish the summary only after its linked report exists.
    atomic_write(path.with_suffix('.html'), rendered)
    atomic_write(DIST / 'sentiment-data.js', 'window.OFFICE_SENTIMENT = ' + encoded + ';\n')
    print(json.dumps({'synced': True, 'run_id': snap['run_id'], 'sample_count': snap['sample_count']}, ensure_ascii=True))


if __name__ == '__main__':
    main()
