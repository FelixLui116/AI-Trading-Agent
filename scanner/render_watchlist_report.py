"""Render a saved legacy TradingView three-channel watchlist without fetching data or granting orders.

The daily ten-stock flow is triggered by the manager schedule (mu-3, 13:30 Europe/London);
see docs/parallel-research.md. The former 09:00/21:00 scanner schedule is disabled.
"""
import argparse
import copy
import html
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scanner.render_scan_report import daily_context, uk
from trading_team.tradingview import normalize_capture, session_for

ROOT = Path(__file__).resolve().parent.parent
NY = ZoneInfo('America/New_York')
E = lambda value: html.escape(str(value))
LABELS = {'volume_spike': '日相對量 ≥1.5×', 'price_up': '日漲幅 ≥3%', 'price_down': '日跌幅 ≤−3%'}
CHECKS = {'rsi_band': 'RSI 區間', 'macd_signal': 'MACD／訊號線', 'histogram_direction': '柱值方向',
          'dma_signal': 'DMA／參考線', 'dma_zero': 'DMA 零軸', 'price_trend': '價格／SMA50', 'volume': '同時段量比'}


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def stamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def fmt(value, digits=2):
    return '缺失／WAIT' if value is None else f'{value:,.{digits}f}'


def when(value):
    return '未提供' if not value else uk(value)


def expected_ends(fetched, calendar):
    """Latest scheduled complete daily close and full regular-session hour."""
    at = stamp(fetched)
    day = at.astimezone(NY).date()
    daily, hourly = None, None
    for _ in range(15):
        session = session_for(day, calendar)
        if session:
            opened, closed = session
            if daily is None and closed <= at:
                daily = closed
            start = opened
            while start + timedelta(hours=1) <= min(closed, at):
                end = start + timedelta(hours=1)
                if hourly is None or end > hourly:
                    hourly = end
                start += timedelta(hours=1)
        if daily is not None and hourly is not None:
            break
        day -= timedelta(days=1)
    return {'daily': daily.isoformat() if daily else None,
            'hourly': hourly.isoformat() if hourly else None}


def freshness(fetched, actual, kind, calendar):
    expected = expected_ends(fetched, calendar)[kind]
    good = bool(actual and expected and stamp(actual) == stamp(expected))
    return {'status': 'CURRENT_COMPLETED' if good else 'WAIT', 'fetched_at': fetched,
            'expected_latest_complete_end': expected, 'actual_latest_complete_end': actual,
            'note': '按已保存交易日曆核對；未核實突發停市或個股停牌。'}


def closed_daily_rows(capture, calendar):
    cols = capture['response'].get('bars', {})
    fetched = stamp(capture['fetched_at'])
    bars = []
    for i, epoch in enumerate(cols.get('t', [])):
        day = datetime.fromtimestamp(epoch, timezone.utc).astimezone(NY).date()
        session = session_for(day, calendar)
        if session and session[1] <= fetched:
            bars.append({'date': day.isoformat(), 'bar_end': session[1].isoformat(),
                         **{k: cols[k][i] for k in ('o', 'h', 'l', 'c', 'v')}})
    return bars[-5:]


def collect_supplemental(value):
    """Retain verbatim evidence and surface failures, never invent successful reads."""
    issues = []
    def walk(node, path='補充資料'):
        if isinstance(node, dict):
            if node.get('success') is False or node.get('isError') is True:
                issues.append(path + '：' + json.dumps(node, ensure_ascii=False)[:1000])
            for key, child in node.items():
                if isinstance(child, str) and any(word in child.lower() for word in ('quota', 'rate limit', 'temporarily', '429')):
                    issues.append(path + '/' + key + '：' + child[:1000])
                elif isinstance(child, (dict, list)):
                    walk(child, path + '/' + key)
        elif isinstance(node, list):
            for i, child in enumerate(node):
                walk(child, path + '/' + str(i))
    walk(value)
    return list(dict.fromkeys(issues))


def enrich(report, histories, raw, calendar, previous=None, supplemental=None, scheduler_status='UNVERIFIED'):
    report = copy.deepcopy(report)
    daily_by = {x['request']['symbol']: x for x in histories.get('daily_captures', [])}
    hourly_by = {x['request']['symbol']: x for x in histories.get('captures', [])}
    report['observation_horizon'] = '未來數個交易日'
    report['source_time_status'] = '逐筆篩選器行情生成時間及確切延遲未提供；資料取得時間不等於報價時間。'
    report['latest_hourly_note'] = '完整小時線末根及新鮮度依各候選實際擷取時間核對；詳見報告。'
    report['scheduler'] = {'automation_id': 'mu-3', 'status': scheduler_status, 'timezone': 'Europe/London', 'hours': ['13:30'],
                           'trading_calendar': 'US market holidays skipped',
                           'superseded': {'automation_id': 'automation-2', 'hours': ['09:00', '21:00'], 'status': 'DISABLED_2026-11-24'},
                           'note': '外部 Codex 主管排程統一觸發小森及固定十股研究；狀態由執行者以 --scheduler-status 傳入，本程式不核實。'
                                   '基礎 schedule_enabled=false 僅表示本機 CLI 不負責排程。本報告為舊 TradingView 三通道掃描，不是目前每日十股流程的股票範圍。'}
    report['supplemental_evidence'] = supplemental
    report['supplemental_issues'] = collect_supplemental(supplemental) if supplemental is not None else ['本次未取得額外來源核對；不得據此補造行情或缺線。']
    if supplemental and supplemental.get('failures') and all(x.get('response',{}).get('success') is True for x in supplemental.get('requests',[])):
        report['supplemental_issues'] = ['補充查詢曾暫受用量限制；一分鐘後重試已成功。首次失敗的精確取得時間未記錄，保留缺失。']
    supplemental_quotes = {}
    gap_rechecks = {}
    for item in (supplemental or {}).get('requests', []):
        response = item.get('response', {})
        if response.get('success') is not True:
            continue
        if 'symbols' in item.get('request', {}):
            supplemental_quotes.update({symbol: {**data, 'captured_at': item['fetched_at'], 'quote_time': None,
                                                 'delay_status': 'update_mode 由來源回報；逐筆行情時間及延遲秒數未知'}
                                        for symbol,data in response.get('data',{}).items()})
        elif item.get('request',{}).get('interval') == '1h':
            gap_rechecks[item['request']['symbol']] = item
    for row in report['observations']:
        if row['symbol'] not in report['selected_history_symbols']:
            continue
        symbol, h = row['symbol'], row['hourly_confirmation']
        dc = daily_by.get(symbol)
        try:
            d = daily_context(dc, calendar) if dc else {'status': 'WAIT', 'reason': '日線來源缺失'}
            if dc:
                d['freshness'] = freshness(dc['fetched_at'], d.get('bar_end'), 'daily', calendar)
                if d['freshness']['status'] == 'WAIT':
                    d['status'], d['reason'] = 'WAIT', '最新應完成日線缺失或日期不符'
                d['recent_5_completed_bars'] = closed_daily_rows(dc, calendar)
        except (KeyError, ValueError, TypeError, OverflowError) as error:
            d = {'status': 'WAIT', 'reason': '日線驗證失敗：' + str(error)}
        row['daily_context'] = d
        row['supplemental_quote'] = supplemental_quotes.get(symbol)
        hc = hourly_by.get(symbol)
        if hc:
            actual = h.get('latest_complete_bar_end') or h.get('quality', {}).get('latest_complete_bar_end')
            h['freshness'] = freshness(hc['fetched_at'], actual, 'hourly', calendar)
            if h['freshness']['status'] == 'WAIT':
                h['status'] = 'WAIT'
                h.setdefault('reasons', []).append('LATEST_COMPLETED_HOUR_MISSING')
            try:
                normalized, _ = normalize_capture(hc, calendar, expected_symbol=symbol)
                last = normalized['bars'][-1]
                h['latest_completed_price'] = {'close': last['close'], 'bar_end': last['end'],
                                               'session_date': last['session_date'], 'captured_at': hc['fetched_at']}
            except (ValueError, KeyError, TypeError, OverflowError):
                pass
        met = h.get('momentum_conditions_met', {}) if h['status'] == 'REVIEWED' else {}
        classification = '多方' if met.get('long') else '空方' if met.get('short') else '未確認'
        row['research_classification'] = classification
        row['research_bucket'] = '等待資料' if h['status'] == 'WAIT' or d['status'] == 'WAIT' else '觀察名單／等待確認'
        bull = '未來數日觀察完整日線站穩 SMA20、突破前20根完整日線高位，並由新完整小時量比、波幅與既有多方動能共同確認。'
        bear = '同步觀察完整日線跌破前20根完整日線低位及 SMA20，並由新完整小時量比、波幅與既有空方動能共同確認。'
        row['research_readout'] = {
            'fact': f'本次初篩日變動 {row.get("change", 0):+.2f}%；日相對量 {fmt(row.get("relative_volume_10d_calc"))}×；小時狀態 {h["status"]}。',
            'interpretation': f'小時既有動能分類：{classification}；日線描述背景：{d.get("background", "缺失／WAIT")}。兩個時點與判準分開解讀，不能證明未來延續。',
            'bull_confirmation': bull, 'bear_confirmation': bear,
            'invalidation': '多方觀察若突破失敗、跌回 SMA20 下方或量能／動能轉弱，需撤回偏多假設；空方觀察若收復 SMA20、低位跌破失敗或量能／動能轉強，需撤回偏空假設。這些是研究覆核情境，並非新增交易規則。',
            'unverified': '企業催化、估值、盈利預期、新聞、期權情緒、借券及具體行情延遲未驗證，不能判斷錯價或入場吸引力。',
            'next_step': '先補齊或釐清缺失小時線，再重新計算；等待新的完整日線及小時線。' if h['status'] == 'WAIT' else '下一次以新完整日線及小時線覆核，並交新聞／圖表角色查證催化；維持研究觀察。'}
        recheck = gap_rechecks.get(symbol)
        if recheck:
            found = set(recheck['response'].get('bars',{}).get('t',[]))
            missing = h.get('quality',{}).get('missing_expected_starts',[])
            still_missing = [x for x in missing if int(stamp(x).timestamp()) not in found]
            h['gap_recheck'] = {'fetched_at':recheck['fetched_at'], 'returned_bars':recheck['response'].get('count'),
                                'missing_after_recheck': still_missing, 'filled_count': len(missing)-len(still_missing),
                                'note':'只核對缺線時間交集；未把重查結果任意拼接成新歷史或補造缺線。'}
        flags = row.get('data_quality_flags',[])
        if any(x.startswith('EXTREME_') for x in flags):
            row['research_readout']['extreme_warning'] = '價格或日相對量屬極端值，須先核對公司行動、拆股與來源調整；這些調整目前未驗證，不能單憑異動視為趨勢延續。'
        identity = next((item for item in (supplemental or {}).get('identity_sources',[]) if item.get('symbol') == symbol), None)
        if identity:
            row['research_readout']['identity_note'] = '本次官方來源身分核對：' + identity['confirmed'] + '。以本次發行人及代號為準，不能沿用歷史上相同代號的公司身分。'
        rsi = h.get('metrics',{}).get('rsi')
        if rsi is not None and rsi < 30:
            row['research_readout']['indicator_note'] = '本次完整小時 RSI14 ' + fmt(h.get('metrics',{}).get('rsi')) + '，低於既有空方30–50區間；即使其他空方條件符合，仍不分類為空方動能已確認。'
    selected = [r for r in report['observations'] if r['symbol'] in report['selected_history_symbols']]
    report['counts']['history_reviewed'] = sum(r['hourly_confirmation']['status'] == 'REVIEWED' for r in selected)
    report['counts']['history_waiting'] = sum(r['hourly_confirmation']['status'] == 'WAIT' for r in selected)
    report['counts']['all_three_hourly_conditions_met'] = sum(r['hourly_confirmation'].get('all_three_conditions_met') is True and r['hourly_confirmation']['status'] == 'REVIEWED' for r in selected)
    report['channel_unique_counts'] = {key: len({r['symbol'] for r in report['observations'] if key in r['discovery_channels']}) for key in LABELS}
    report['acquisition_audit'] = {'pages': len(raw['pages']), 'returned_rows_before_local_validation': sum(len(p['response'].get('data', {}).get('rows', [])) for p in raw['pages']),
                                   'failed_pages': sum(p['response'].get('success') is not True for p in raw['pages']),
                                   'partial_pages': sum(bool(p['response'].get('partial') or p['response'].get('data', {}).get('partial')) for p in raw['pages'])}
    if previous:
        old, new = {r['symbol'] for r in previous['observations']}, {r['symbol'] for r in report['observations']}
        psel, sel = set(previous['selected_history_symbols']), set(report['selected_history_symbols'])
        report['snapshot_comparison'] = {'previous_capture': previous['capture_end'], 'retained': len(old & new), 'new_in_capture': len(new-old),
                                         'not_in_current_capture': len(old-new), 'selected_added': sorted(sel-psel), 'selected_retained': sorted(sel&psel),
                                         'selected_not_current': sorted(psel-sel), 'limitation': '不同時點非原子名單差異；未出現不代表失效，優先覆核順位改變不代表不符合。'}
    return report


def render(report, stem, raw_name, history_name, supplement_name):
    c = report['counts']; audit = report['acquisition_audit']
    selected = [r for r in report['observations'] if r['symbol'] in report['selected_history_symbols']]
    names = '、'.join(report['selected_history_symbols'])
    coverage = []
    for channel, stats in report['coverage'].items():
        coverage.append(f'<tr><td>{E(LABELS[channel])}</td><td>{stats["page_count"]}</td><td>{stats["matched_observations_before_dedup"]:,}</td><td>{report["channel_unique_counts"][channel]:,}</td><td>{"末批及本地核對通過" if stats["retrieval_completed"] else "未完成"}</td><td>{E(stats["ignored_filters"])}／{stats["invalid_pages_or_rows"]}</td></tr>')
    board, cards = [], []
    for row in selected:
        h, d = row['hourly_confirmation'], row['daily_context']; m = h.get('metrics', {})
        symbol = row['symbol']; url = 'https://www.tradingview.com/symbols/' + symbol.replace(':', '-') + '/'
        reasons = '、'.join(LABELS[x] for x in row['discovery_channels'])
        board.append(f'<tr><td><a href="{E(url)}">{E(symbol)}</a><small>{E(row.get("description", ""))}</small></td><td>${fmt(row["close"])}<small>日變動 {row["change"]:+.2f}%</small></td><td>{fmt(row.get("relative_volume_10d_calc"))}×</td><td>{fmt(m.get("relative_volume"))}×</td><td>{fmt(h.get("hourly_range_ratio"))}×</td><td>{E(row["research_classification"])}</td><td><b>{E(h["status"])}</b><small>{E(d.get("background", d.get("reason", "WAIT")))}</small></td></tr>')
        metric_rows = ''.join(f'<tr><td>{label}</td><td>{fmt(m.get(key),4)}</td></tr>' for key,label in [('rsi','RSI14'),('macd','MACD'),('macd_signal','MACD 訊號線'),('histogram','MACD 柱值'),('dma','DMA'),('dma_signal','DMA 參考線'),('sma_slow','SMA50'),('close','完整小時收盤價')])
        checks = h.get('momentum_checks', {})
        check_rows = ''.join(f'<tr><td>{E(label)}</td><td>{"符合" if checks.get("long",{}).get(key) else "未符" if key in checks.get("long",{}) else "WAIT"}</td><td>{"符合" if checks.get("short",{}).get(key) else "未符" if key in checks.get("short",{}) else "WAIT"}</td></tr>' for key,label in CHECKS.items())
        recent = ''.join(f'<tr><td>{E(b["date"])}</td><td>{fmt(b["o"])}</td><td>{fmt(b["h"])}</td><td>{fmt(b["l"])}</td><td>{fmt(b["c"])}</td><td>{fmt(b["v"],0)}</td></tr>' for b in d.get('recent_5_completed_bars', []))
        q = h.get('quality', {}); missing = q.get('missing_expected_starts', [])
        gap = f'<p class="notice">缺少 {len(missing)} 根預期完整小時線，維持 WAIT；未補造數值。</p><details><summary>缺線時間（每項按日期標示 GMT／BST）</summary><p>{"<br>".join(E(when(x)) for x in missing)}</p></details>' if missing else ''
        f = h.get('freshness', {}); df = d.get('freshness', {}); hp = h.get('latest_completed_price', {})
        reading = row['research_readout']
        special = ''.join(f'<p class="notice">{E(reading[key])}</p>' for key in ('identity_note','extreme_warning','indicator_note') if reading.get(key))
        sq = row.get('supplemental_quote') or {}
        quote_note = f'<p class="meta">補充報價（獨立時點）：${fmt(sq.get("close"),4)}，日變動 {fmt(sq.get("change"))}%，回報日量 {fmt(sq.get("volume"),0)} 股；取得 {E(when(sq.get("captured_at")))}；來源 update_mode={E(sq.get("update_mode"))}，但逐筆行情生成時間與延遲秒數未提供，不能以 streaming 保證零延遲。</p>' if sq else '<p class="meta">補充報價缺失；維持原初篩價格並保留未知行情時間狀態。</p>'
        re = h.get('gap_recheck')
        re_note = f'<p class="meta">缺線重查取得 {E(when(re["fetched_at"]))}，回傳 {re["returned_bars"]} 根；缺線交集補回 {re["filled_count"]} 根，仍缺 {len(re["missing_after_recheck"])} 根，維持 WAIT。</p>' if re else ''
        dailyfacts = f'完整日線 {E(d.get("date", "WAIT"))} 收盤 ${fmt(d.get("close"))}；5日 {fmt(d.get("return_5d_pct"))}%／20日 {fmt(d.get("return_20d_pct"))}%；SMA20 {fmt(d.get("sma20"))}／SMA50 {fmt(d.get("sma50"))}；日量／前20日均量 {fmt(d.get("daily_volume_vs_prior_20d"))}×；前20日高低 {fmt(d.get("prior20_high"))}／{fmt(d.get("prior20_low"))}。'
        cards.append(f'''<article class="candidate"><div class="candidate-head"><h3><a href="{E(url)}">{E(symbol)}</a></h3><span class="tag">{E(row['research_bucket'])} · {E(row['research_classification'])}</span></div>
<p><b>事實｜</b>{E(reasons)}。{E(reading['fact'])}</p><p class="meta">初篩價格 ${fmt(row['close'])}：所屬逐筆報價時間及具體延遲未知；取得於 {E(when(row['observed_at']))}。此為市場盤中快照，不能稱為已驗證即時價。</p>
{quote_note}<p><b>推論｜</b>{E(reading['interpretation'])}</p>{special}{gap}{re_note}
<div class="two"><div><h4>最新完整日線 · {E(d['status'])}</h4><p>{dailyfacts}</p><p class="meta">實際收市 {E(when(d.get('bar_end')))}；應完成末根 {E(when(df.get('expected_latest_complete_end')))}；取得 {E(when(d.get('captured_at') or df.get('fetched_at')))}；新鮮度 {E(df.get('status','WAIT'))}。</p><div class="scroll"><table><thead><tr><th>交易日</th><th>開</th><th>高</th><th>低</th><th>收</th><th>股數</th></tr></thead><tbody>{recent or '<tr><td colspan="6">缺失／WAIT</td></tr>'}</tbody></table></div></div>
<div><h4>最新完整小時 · {E(h['status'])}</h4><p>交易日 {E(hp.get('session_date','未提供'))}，完整小時收盤 ${fmt(hp.get('close'))}，結束 {E(when(hp.get('bar_end')))}。應完成末根 {E(when(f.get('expected_latest_complete_end')))}；取得 {E(when(f.get('fetched_at')))}；新鮮度 {E(f.get('status','WAIT'))}。</p><p>同時段量比 {fmt(m.get('relative_volume'))}×；高低差波幅倍數 {fmt(h.get('hourly_range_ratio'))}×；三項全符：{'是' if h.get('all_three_conditions_met') and h['status']=='REVIEWED' else '否／未確認'}。</p><p class="meta">剔除 {q.get('skipped',{}).get('forming_bar',0)} 根未完成線、{q.get('skipped',{}).get('short_session_tail_bar',0)} 根不足一小時尾段；保留 {q.get('usable_bar_count',0)} 根完整線。缺歷史不計算動能。</p></div></div>
<details><summary>展開可驗證小時指標及逐項多空條件</summary><div class="two"><table><thead><tr><th>指標</th><th>值</th></tr></thead><tbody>{metric_rows}</tbody></table><table><thead><tr><th>條件</th><th>多方</th><th>空方</th></tr></thead><tbody>{check_rows}</tbody></table></div></details>
<dl><dt>多方確認</dt><dd>{E(reading['bull_confirmation'])}</dd><dt>空方確認</dt><dd>{E(reading['bear_confirmation'])}</dd><dt>失效情況</dt><dd>{E(reading['invalidation'])}</dd><dt>未驗證</dt><dd>{E(reading['unverified'])}</dd><dt>下一步</dt><dd>{E(reading['next_step'])}</dd></dl></article>''')
    comp = report.get('snapshot_comparison', {})
    comparison = f'<p>前次擷取 {E(when(comp.get("previous_capture")))}：保留 {comp.get("retained",0):,}；本次新增出現 {comp.get("new_in_capture",0):,}；本次未出現 {comp.get("not_in_current_capture",0):,}。{E(comp.get("limitation", ""))}</p><p>優先覆核新增：{E("、".join(comp.get("selected_added",[])) or "無")}；仍需觀察：{E("、".join(comp.get("selected_retained",[])) or "無")}；未列本次優先：{E("、".join(comp.get("selected_not_current",[])) or "無")}。</p>' if comp else '<p>未取得可比較前次報告。</p>'
    issues = ''.join('<li>'+E(x)+'</li>' for x in report['supplemental_issues'])
    scheduler_status = report.get('scheduler',{}).get('status','UNVERIFIED')
    scheduler_note = {'ACTIVE':'已啟用','PAUSED':'已暫停','UNVERIFIED':'未核實'}[scheduler_status]
    identities = ''.join(f'<li><a href="{E(item["url"])}">{E(item["symbol"])} 官方身分核對</a>：{E(item["confirmed"])}；查閱 {E(when(item.get("accessed_at")))}。</li>' for item in (report.get('supplemental_evidence') or {}).get('identity_sources',[]))
    source_links = f'<a href="{stem}-details.json">完整 JSON</a> · <a href="{stem}-summary.md">Markdown 摘要</a> · <a href="../data/raw/{E(raw_name)}">原始初篩</a> · <a href="../data/raw/{E(history_name)}">原始日線／小時線</a>'
    if report['supplemental_evidence'] is not None:
        source_links += f' · <a href="../data/raw/{E(supplement_name)}">補充核對及工具失敗紀錄</a>'
    css = '''*{box-sizing:border-box}body{margin:0;background:#edf1f5;color:#142536;font:16px/1.65 "Segoe UI","Microsoft JhengHei",sans-serif}main{max-width:1260px;margin:auto;padding:36px 28px 70px}header{padding:34px;background:#102c3e;color:#f5f8fc;border-radius:18px}header p{max-width:1000px}.eyebrow{letter-spacing:.13em;font-size:13px;color:#a6cfca}h1{font-size:35px;line-height:1.3;margin:12px 0}h2{font-size:25px;margin:0 0 17px}h3{font-size:23px;margin:0}h4{font-size:17px;margin:14px 0 8px}p{margin:10px 0}section{margin-top:25px;background:white;border:1px solid #dbe2e8;border-radius:15px;padding:25px}a{color:#176a7a;text-underline-offset:3px}header a{color:#bce9e5}.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:20px}.tile{padding:18px 22px;background:white;border-radius:13px;border:1px solid #dbe2e8}.tile b{font-size:31px;display:block}.tile span{color:#536778}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th{text-align:left;white-space:nowrap;background:#eaf1f4;color:#385265}td,th{padding:10px 12px;border-bottom:1px solid #dfe7ec;vertical-align:top}td small{display:block;color:#667887;font-size:12px;margin-top:4px}.meta{font-size:13px;color:#5d7181}header .meta{color:#c3d5df}.notice{background:#fff2d6;border-left:4px solid #c49331;padding:10px 14px}.candidate{border-top:1px solid #dce5eb;padding:25px 0 10px}.candidate:first-of-type{border-top:0}.candidate-head{display:flex;justify-content:space-between;align-items:center;gap:15px;flex-wrap:wrap}.tag{font-size:13px;background:#e9f1f2;padding:6px 11px;border-radius:30px}.two{display:grid;grid-template-columns:1fr 1fr;gap:24px}.two>div{min-width:0}details{background:#f3f7f9;margin:15px 0;padding:12px 16px;border-radius:9px}summary{cursor:pointer;font-weight:600}dl{display:grid;grid-template-columns:90px 1fr;gap:7px 18px;margin:18px 0}dt{font-weight:700}dd{margin:0}.foot{font-size:13px;color:#607381}li{margin:7px 0;overflow-wrap:anywhere}@media(max-width:850px){main{padding:20px 12px}.two{grid-template-columns:1fr}.tiles{grid-template-columns:repeat(2,1fr)}section{padding:18px}h1{font-size:28px}}'''
    return f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>小森 · 美股機會掃描 · {E(stem)}</title><style>{css}</style><main>
<header><div class="eyebrow">小森 · 機會掃描員 / SAVED MARKET RESEARCH</div><h1>量價異動觀察：動能確認仍需等待</h1><p>本次 {c['unique_observations']:,} 個去重觀察標的，優先六隻中 {c['history_reviewed']} 隻完成小時條件核對、{c['history_waiting']} 隻缺資料 WAIT；{c['all_three_hourly_conditions_met']} 隻同時符合小時放量、異常波幅及既有動能條件。觀察期為未來數個交易日，同時研究上漲機會與下跌風險。</p><p class="meta">初篩取得：{E(when(report['capture_start']))} 至 {E(when(report['capture_end']))} · Europe/London · run {E(stem)}</p><p class="meta">研究專用，order_authorized=false；指標符合不保證趨勢延續。行情逐筆時間及延遲未確認。</p></header>
<div class="tiles"><div class="tile"><span>去重觀察</span><b>{c['unique_observations']:,}</b></div><div class="tile"><span>三通道批次</span><b>{audit['pages']}</b></div><div class="tile"><span>優先覆核／WAIT</span><b>{c['history_selected']} / {c['history_waiting']}</b></div><div class="tile"><span>小時三項全符</span><b>{c['all_three_hourly_conditions_met']}</b></div></div>
<section><h2>本次候選與資料狀態</h2><p>{E(names)}</p><p class="meta">表內價格為初篩快照，逐筆報價時間未提供；各候選的完整日線／小時線價格與時刻另列。日相對量不是過去20交易日相同小時時段量比。</p><div class="scroll"><table><thead><tr><th>交易所：代號</th><th>初篩價格／日變動</th><th>日相對量</th><th>完整小時同時段量比</th><th>小時波幅倍數</th><th>小時動能分類</th><th>狀態／日線背景</th></tr></thead><tbody>{''.join(board)}</tbody></table></div><p>{c['not_reviewed']:,} 隻未做歷史覆核；未覆核不等於不符合。</p></section>
<section><h2>候選覆核：事實、推論與下一步</h2>{''.join(cards)}</section>
<section><h2>三通道覆蓋與去重核對</h2><div class="scroll"><table><thead><tr><th>通道</th><th>批次</th><th>含重複筆數</th><th>通道去重</th><th>覆蓋狀態</th><th>忽略條件／無效數</th></tr></thead><tbody>{''.join(coverage)}</tbody></table></div><p>共回傳 {audit['returned_rows_before_local_validation']:,} 筆，去重後 {c['unique_observations']:,} 個標的；邊界及跨通道重複不重複計候選。來源失敗批次 {audit['failed_pages']}，partial 批次 {audit['partial_pages']}；本地剔除紀錄 {E(report.get('local_rejections',{}))}。</p><p>{'各通道已讀至末批且本地校驗通過。' if report['all_discovery_channels_retrieved'] else '本次覆蓋未完成，不能稱為全市場結論。'}範圍為 TradingView america 的 stock 市場、正回報成交量，包含 OTC；未獨立核對交易所全上市名冊。分批期間行情可跨游標邊界，並非某一瞬間的原子市場快照，也不是全市場逐根小時異動掃描。各通道首批 totalCount 可能與最終通道去重數不同，不能將它們相減當作漏抓數量。</p>{comparison}</section>
<section><h2>方法、資料時間與缺口</h2><p>原始初篩：日相對量 ≥1.5× 或日漲跌達 ±3%，取聯集保留通道原因。只有優先六隻才使用 NASDAQ／NYSE／AMEX、股價至少 US$5、回報日量至少50萬股。沒有將優先條件當作原始市場排除條件。</p><p>小時放量＝最新完整小時／過去20交易日相同時段均量 ≥1.5×。異常波幅＝最新高低差／前20根完整小時高低差平均 ≥2×；這不是 ATR。動能檢查 RSI14 多方50–70／空方30–50、MACD與訊號線、柱值相對前根、DMA(10,50)與10期參考線及零軸、價格與SMA50。至少250根暖機與前根完整指標。</p><p>已剔除未完成線、收市不足一小時尾段及開頭不完整交易日，並核對已保存日曆的預期交易日與最新完成根。來源權限、具體延遲與綜合成交量覆蓋仍未驗證；歷史取得時間不代表該歷史價格當時可用的時間。價格為來源分拆調整資料；不推定股息調整或量調整。</p><p>補充來源／工具狀態：</p><ul>{issues or '<li>未記錄額外來源失敗；仍不能推定逐筆報價時間及延遲已驗證。</li>'}</ul><ul>{identities}</ul><p>每日正式流程由外部主管排程 mu-3 於 Europe/London 13:30 統一觸發（休市略過），排程狀態：{scheduler_note}。小森原獨立排程（每日 09:00／21:00）已於 2026-11-24 停用。本頁屬舊 TradingView 三通道掃描（包含 OTC），不是目前每日十股流程的範圍；基礎 JSON 的 schedule_enabled=false 表示本機 CLI 不負責排程，實際排程狀態另存 scheduler。</p><p>報告資料皆來自本次重新取得並保存的行情；前次名單僅作比較。沒有修改規則、政策、帳戶、風險或 MU 策略範圍，沒有批准或執行交易。像素辦公室角色動作為示範，與此次市場擷取事件不同。</p><p class="foot">{source_links} · <a href="https://nasdaqtrader.com/Trader.aspx?id=Calendar">交易日曆來源</a></p></section></main></html>'''


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--stem', required=True)
    ap.add_argument('--capture', type=Path)
    ap.add_argument('--histories', type=Path)
    ap.add_argument('--supplemental', type=Path)
    ap.add_argument('--previous', type=Path)
    ap.add_argument('--calendar', type=Path)
    ap.add_argument('--scheduler-status', choices=['ACTIVE','PAUSED','UNVERIFIED'], default='UNVERIFIED')
    args = ap.parse_args()
    stem = args.stem
    if not stem or any(x not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for x in stem):
        raise ValueError('Invalid output stem')
    suffix = stem.removeprefix('xiaosen-scan-')
    raw_path = args.capture or ROOT/'data/raw'/f'tradingview-market-scan-{suffix}-captured.json'
    history_path = args.histories or ROOT/'data/raw'/f'tradingview-market-histories-{suffix}.json'
    supplemental_path = args.supplemental or ROOT/'data/raw'/f'tradingview-supplemental-{suffix}.json'
    report = load(ROOT/'reports'/f'{stem}.json')
    if report['schema'] != 'market-opportunity-report-v1' or report['order_authorized'] is not False:
        raise ValueError('Only read-only market reports are supported')
    previous = load(args.previous) if args.previous else None
    supplemental = load(supplemental_path) if supplemental_path.exists() else None
    calendar_path = args.calendar or ROOT/'data/calendars'/f'nasdaq-{stamp(report["capture_end"]).year}.json'
    details = enrich(report, load(history_path), load(raw_path), load(calendar_path), previous, supplemental, args.scheduler_status)
    details['run_id'] = stem
    page = render(details, stem, raw_path.name, history_path.name, supplemental_path.name)
    counts = details['counts']
    summary = f'''# 小森 · 美股機會掃描\n\n初篩取得：{when(details['capture_start'])} 至 {when(details['capture_end'])}。\n\n- {details['acquisition_audit']['pages']} 批；含重複 {details['acquisition_audit']['returned_rows_before_local_validation']:,} 筆，去重 {counts['unique_observations']:,} 隻。三通道末批核對：{details['all_discovery_channels_retrieved']}；分批非原子快照。\n- 優先：{'、'.join(details['selected_history_symbols'])}。完成小時覆核 {counts['history_reviewed']}，WAIT {counts['history_waiting']}，三項全符 {counts['all_three_hourly_conditions_met']}。\n- 其餘 {counts['not_reviewed']:,} 隻未覆核，不等於不符合。日相對量與20交易日同時段小時量比不同；波幅倍數不是 ATR。\n- 報價逐筆時間、具體延遲及綜合成交量權限未驗證。歷史價格的交易日與來源線時間見 HTML／JSON。\n- 只供未來數個交易日研究；order_authorized=false。\n\n[HTML 報告]({stem}.html) · [完整 JSON]({stem}-details.json)\n'''
    outputs = {ROOT/'reports'/f'{stem}.html': page,
               ROOT/'reports'/f'{stem}-details.json': json.dumps(details, ensure_ascii=False, indent=2, allow_nan=False),
               ROOT/'reports'/f'{stem}-summary.md': summary}
    if any(path.exists() for path in outputs):
        raise ValueError('Output exists; preserve old files and use another stem')
    for path, content in outputs.items():
        with path.open('x', encoding='utf-8') as handle:
            handle.write(content)
    print(json.dumps({'run_id':stem, 'counts':counts, 'files':[str(p) for p in outputs]}, ensure_ascii=True))


if __name__ == '__main__':
    main()
