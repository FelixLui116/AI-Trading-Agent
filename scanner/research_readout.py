"""Evidence-led presentation of an existing fixed research batch; no trade rules."""
from math import isfinite
from urllib.parse import urlparse


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) else None


def links(sources, keep=False):
    result = []
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        url = source.get('url', '')
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and url not in {s['url'] for s in result}:
            item = {'name': str(source.get('name') or source.get('source') or '原始來源'), 'url': url}
            if keep:
                item.update({k: source[k] for k in ('kind', 'access', 'kind_label', 'access_label',
                                                    'published_at', 'retrieved_at') if source.get(k)})
            result.append(item)
    return result[:5]


def news_view(news):
    """阿聞逐股顯示：發生甚麼、為何影響、可能方向（推論）、何時追蹤、時間與來源；缺資料時寫明缺甚麼。"""
    from scanner.news_analysis import DIRECTIONS, normalize_analysis, source_rank, ACCESS, SOURCE_KINDS
    status = news.get('status', 'PENDING')
    try:
        na = normalize_analysis('本股', news) if status in ('CHECKED', 'GAP') else {}
    except ValueError:
        na = {}  # 舊資料不完整：仍顯示可用欄位，不當作已分析
    raw = news.get('analysis') or {}
    pick = lambda *keys: next((v for v in (na.get(k) or raw.get(k) for k in keys) if isinstance(v, str) and v.strip()), None)
    gap = na.get('gap') or news.get('gap')
    if status == 'PENDING' or not news:
        fact = news.get('risk_note') or '本批新聞研究未交回：未有公司公告、SEC 文件或財報事件的核查結果，不能排除重大風險。'
        headline = '本批新聞研究未交回'
    else:
        headline = pick('headline') or ('資料缺口：' + gap['missing'] if gap else '已交回，但沒有事件標題')
        fact = pick('what_happened', 'event_summary') or news.get('risk_note') or '已交回，但沒有事件內容。'
    why = pick('why_it_matters', 'interpretation')
    if not why and gap:
        why = '因缺' + gap['missing'] + '，' + gap['affects'] + '。'
    direction = na.get('direction') or raw.get('direction')
    sources = sorted((dict(s) for s in (na.get('sources') or [])), key=source_rank) or [
        dict(s) for s in links(raw.get('sources') or news.get('sources'))]
    for s in sources:
        s['kind_label'] = SOURCE_KINDS.get(s.get('kind'), '')
        s['access_label'] = ACCESS.get(s.get('access'), '')
    sources = links(sources, keep=True)
    return {'status': status, 'headline': headline, 'fact': fact,
            'interpretation': why or '未有可回查的公司影響分析。',
            'direction': direction if direction in DIRECTIONS else None,
            'direction_label': DIRECTIONS.get(direction, '未判斷方向') + '（推論）',
            'direction_basis': na.get('direction_basis') or raw.get('direction_basis'),
            'event_date': na.get('event_at') or na.get('event_note') or raw.get('event_date'),
            'event_note': na.get('event_note'), 'published_at': na.get('published_at'),
            'retrieved_at': na.get('retrieved_at') or news.get('checked_at'),
            'watch_from': na.get('watch_from'), 'no_new_event': bool(na.get('no_new_event')),
            'next_watch': pick('next_watch') or ('補齊：' + gap['missing'] if gap else
                                                 '取得最近一份公司公告或 SEC 文件正文，核對事件日期與業績／指引影響。'),
            'gap': gap, 'sources': sources, 'checked_at': na.get('retrieved_at') or news.get('checked_at'),
            'authority': '只作參考及風險提示，不批准或阻止交易'}


def build_readout(quote, chart, news, social):
    draft = chart.get('analysis_draft', {})
    local = draft.get('status') == 'AVAILABLE'
    price, change, ratio = [number(quote.get(k)) for k in ('close', 'change', 'daily_relative_volume_proxy')]
    facts = []
    if price is not None:
        facts.append(f"收市 ${price:,.2f}")
    if change is not None:
        facts.append(f"當日 {change:+.2f}%")
    if ratio is not None:
        facts.append(f"成交股數／10日均量 {ratio:.2f} 倍")
    trend = {'UP': '最近60根完整小時線偏上行', 'DOWN': '最近60根完整小時線偏下行', 'MIXED': '最近60根完整小時線方向未一致'}.get(draft.get('trend'))
    support = number((draft.get('supports') or [{}])[0].get('price')) if local else None
    resistance = number((draft.get('resistances') or [{}])[0].get('price')) if local else None
    ref = number(draft.get('reference_close'))
    description = []
    if change is not None and ratio is not None:
        movement = '上漲' if change > 0 else '下跌' if change < 0 else '持平'
        volume = '高於' if ratio > 1 else '低於' if ratio < 1 else '等於'
        description.append(f"當日{movement}，成交股數{volume}10日均量；這是全日量比較，不能當作同時段放量確認。")
    if local and trend:
        description.append(trend+'。')
        if price is not None and ref is not None:
            drift = (price / ref - 1) * 100 if ref else None
            if drift is not None:
                description.append(f"收市報價較圖表最後完整小時收價 ${ref:,.2f} {drift:+.2f}%；兩個截止時間不同。")
        if price is not None and resistance is not None and price > resistance:
            description.append(f"後續收市報價已高於舊壓力 ${resistance:,.2f}，該價只作歷史參考，須更新結構。")
        elif price is not None and support is not None and price < support:
            description.append(f"後續收市報價已低於舊支撐 ${support:,.2f}，該價只作歷史參考，須更新結構。")
    quality = chart.get('quality') or chart.get('review', {}).get('quality', {})
    limitations = []
    missing = quality.get('missing_expected_starts', [])
    if missing:
        limitations.append(f"歷史缺 {quality.get('missing_expected_bar_count', len(missing))} 根小時線（首個 {missing[0]}）；完整 RSI／MACD／DMA 未獲驗證。")
    if not local:
        available = draft.get('available_bars', quality.get('usable_bar_count'))
        limitations.append(f"僅有 {available if available is not None else '未確認數量的'} 根可用完整小時線，不能建立60根局部結構。")
    elif chart.get('review', {}).get('status') != 'REVIEWED' and not missing:
        limitations.append('局部價格結構可描述，但完整指標資料尚未驗證。')
    ca = chart.get('research_analysis') or {}
    if ca.get('summary') and ca.get('interpretation'):
        facts = [ca['summary']]
        # Keep the timeframe explanation generated above alongside the candle analysis.
        description = [ca['interpretation']] + [v for v in description if '截止時間' in v or '舊壓力' in v or '舊支撐' in v]
        limitations = ca.get('limitations') or limitations
    na = news.get('analysis') or {}
    sa = social.get('analysis') or {}
    evidence = social.get('evidence', [])
    summaries = list(dict.fromkeys(e.get('summary') for e in evidence if e.get('summary')))
    social_summary = sa.get('summary') or '；'.join(summaries[:2]) or '本輪未取得可歸屬這隻股票的原帖內容。'
    social_interpretation = sa.get('interpretation') or ('這些只是個別作者的說法；不能判斷市場整體偏多或偏空。' if summaries else '沒有可用內容，不判定零討論或市場冷淡。')
    if not social.get('verified_sample_count'):
        social_interpretation += ' 原帖時間未核實，不能判斷是否屬本輪新增熱度。'
    news_readout = news_view(news)
    if news_readout.get('gap'):
        limitations.append('新聞缺口：缺' + news_readout['gap']['missing'] + '；影響：' + news_readout['gap']['affects'])
    return {'version': 'research-readout-v2',
            'data': {'facts': '；'.join(facts) or '本輪尚未有可用行情。', 'interpretation': ''.join(description),
                     'quote_time': quote.get('quote_time'), 'quote_date': quote.get('quote_date'),
                     'price': price, 'change_pct': change, 'volume_multiple': ratio,
                     'turnover': number(quote.get('value')), 'support': support, 'resistance': resistance,
                     'chart_end': quality.get('latest_complete_bar_end'), 'reference_close': ref},
            'news': news_readout,
            'social': {'summary': social_summary, 'interpretation': social_interpretation,
                       'sample_count': social.get('sample_count', 0), 'verified_samples': social.get('verified_sample_count', 0),
                       'sources': links(sa.get('sources') or evidence or social.get('sources')),
                       'checked_at': social.get('checked_at')},
            'limitations': limitations,
            'next_watch': news_readout['next_watch'], 'order_authorized': False}


def annotate_chart(path):
    """Attach a same-batch analyst explanation without changing evidence or gates."""
    import json
    from pathlib import Path
    from scanner import office_pipeline as p
    from scanner.research_cycle import batch_lock, same_batch
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    with batch_lock():
        scan, chart, workflow = p.read_stage('scanner'), p.read_stage('chart'), p.read_stage('workflow')
        if (not same_batch(chart, scan) or data.get('source_scan_id') != scan['scan_id']
                or data.get('cycle_id') != workflow['cycle_id'] or data.get('order_authorized') is not False
                or data.get('trade_rules_changed') is not False
                or set(data.get('records', {})) != set(scan['news_symbols'])):
            raise ValueError('Chart explanation must match the current fixed research batch')
        for symbol in scan['news_symbols']:
            record = data['records'][symbol]
            if not all(isinstance(record.get(k), str) and record[k].strip() for k in ('summary', 'interpretation', 'next_watch')):
                raise ValueError('Chart explanation needs facts, interpretation and next observation')
            if not isinstance(record.get('limitations'), list):
                raise ValueError('Chart limitations must be explicit')
            chart['records'][symbol]['research_analysis'] = record
        chart['updated_at'] = p.now_text()
        p.write_atomic(p.stage_file('chart'), chart)
        p.publish_local()
    return {'status': 'ANNOTATED', 'source_scan_id': scan['scan_id'], 'records': len(scan['news_symbols']), 'order_authorized': False}


if __name__ == '__main__':
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['annotate-chart'])
    parser.add_argument('--analysis', required=True)
    args = parser.parse_args()
    print(json.dumps(annotate_chart(args.analysis)))
