"""Evidence-led presentation of an existing fixed research batch; no trade rules."""
from math import isfinite
from urllib.parse import urlparse


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) else None


def links(sources):
    result = []
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        url = source.get('url', '')
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and url not in {s['url'] for s in result}:
            result.append({'name': str(source.get('name') or source.get('source') or '原始來源'), 'url': url})
    return result[:5]


def build_readout(quote, chart, news, social):
    draft = chart.get('analysis_draft', {})
    local = draft.get('status') in ('AVAILABLE', 'STALE')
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
        rechecked = '、'.join(dict.fromkeys(c.get('interval') for c in chart.get('review', {}).get('source_gap_checks', []) if c.get('interval')))
        tried = f"已向原來源以 {rechecked} 重查仍缺；" if rechecked else ''
        limitations.append(f"歷史缺 {quality.get('missing_expected_bar_count', len(missing))} 根小時線（首個 {missing[0]}）；{tried}完整 RSI／MACD／DMA 未獲驗證，局部60根結構不受影響。")
    if 'INSUFFICIENT_WARMUP' in chart.get('review', {}).get('reasons', []):
        limitations.append(f"可用完整小時線 {quality.get('usable_bar_count', '未確認數量')} 根，未達完整指標暖機要求；RSI／MACD／DMA 保持等待。")
    if draft.get('status') == 'STALE':
        limitations.append(f"局部結構截至 {draft.get('bar_end')}，不是最新應有完整小時；支撐壓力只作歷史參考，須以新資料重建。")
    if chart.get('split_handling'):
        limitations.append(f"{chart['split_handling'].get('retained_from_session')} 有拆股事件；只用該日起的小時線，沒有自行套用復權公式。")
    if not local:
        reasons = draft.get('reasons') or []
        detail = chart.get('review', {}).get('detail')
        if 'GAP_IN_LOCAL_STRUCTURE_WINDOW' in reasons:
            limitations.append('最近60根完整小時線之內有缺線，暫不能建立局部結構。')
        elif detail:
            limitations.append(f"行情來源未能提供可用小時線（{detail}），不能建立局部結構。")
        else:
            available = draft.get('available_bars', quality.get('usable_bar_count'))
            limitations.append(f"僅有 {available if available is not None else '未確認數量的'} 根可用完整小時線，不能建立60根局部結構。")
    elif chart.get('review', {}).get('status') != 'REVIEWED' and not missing and 'INSUFFICIENT_WARMUP' not in chart.get('review', {}).get('reasons', []):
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
    summaries = summaries or list(dict.fromkeys(e.get('excerpt') for e in evidence if e.get('excerpt')))
    social_summary = sa.get('summary') or '；'.join(summaries[:2]) or (
        '本輪未取得可歸屬這隻股票的原帖內容。' + (f"來源狀態：{social['source_status_line']}" if social.get('source_status_line') else ''))
    social_interpretation = sa.get('interpretation') or ('這些只是個別作者的說法；不能判斷市場整體偏多或偏空。' if summaries else '沒有可用內容，不判定零討論或市場冷淡。')
    if not social.get('verified_sample_count'):
        social_interpretation += ' 原帖時間未核實，不能判斷是否屬本輪新增熱度。'
    news_readout = {'headline': na.get('headline') or '尚未取得可解讀的公告正文',
                    'event_date': na.get('event_date'),
                    'fact': na.get('event_summary') or news.get('risk_note', '本股新聞尚未交回。'),
                    'interpretation': na.get('interpretation') or '目前只查到索引或查閱結果，不能據此解釋股價變動。',
                    'next_watch': na.get('next_watch') or '取得最近一份公司公告正文，核對事件日期與業績／指引影響。',
                    'sources': links(na.get('sources') or news.get('sources')), 'checked_at': na.get('checked_at') or news.get('checked_at')}
    if news.get('status') == 'GAP':
        limitations.append('新聞尚有未核實範圍；已取得的事件事實與尚未確認的說法分開閱讀。')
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
                       'checked_at': social.get('checked_at'),
                       'source_status': social.get('source_status_line'),
                       'media': [{'title': h.get('excerpt'), 'url': h['url'], 'source': h.get('author'),
                                  'published_at': h.get('published_at')}
                                 for h in (social.get('media_context') or []) if links([{'url': h.get('url')}])][:3]},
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
