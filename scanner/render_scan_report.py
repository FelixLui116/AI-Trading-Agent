"""Add closed-daily context and a standalone reader report to a saved scan.

This does not change scanner rules or authorize trades. No network calls.
"""
import argparse
import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from trading_team.tradingview import session_for

ROOT = Path(__file__).resolve().parent.parent
UK = ZoneInfo('Europe/London')
NY = ZoneInfo('America/New_York')


def uk(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(UK).strftime('%Y-%m-%d %H:%M:%S %Z')


def daily_context(capture, calendar):
    r = capture['response']
    if not r.get('success') or r.get('format') != 'columns':
        return {'status': 'WAIT', 'reason': '日線來源失敗或格式不符'}
    cols = r['bars']
    if len({len(cols[k]) for k in ('t', 'o', 'h', 'l', 'c', 'v')}) != 1:
        return {'status': 'WAIT', 'reason': '日線欄位長度不符'}
    fetched = datetime.fromisoformat(capture['fetched_at'].replace('Z', '+00:00'))
    bars, forming = [], 0
    previous = None
    for i, epoch in enumerate(cols['t']):
        if previous is not None and epoch <= previous:
            return {'status': 'WAIT', 'reason': '日線時間重複或次序不符'}
        previous = epoch
        day = datetime.fromtimestamp(epoch, timezone.utc).astimezone(NY).date()
        session = session_for(day, calendar)
        if not session:
            return {'status': 'WAIT', 'reason': '日線位於非交易日'}
        if session[1] > fetched:
            forming += 1
            continue
        bar = {k: cols[k][i] for k in ('t', 'o', 'h', 'l', 'c', 'v')}
        if not 0 < bar['l'] <= min(bar['o'], bar['c']) <= max(bar['o'], bar['c']) <= bar['h'] or bar['v'] < 0:
            return {'status': 'WAIT', 'reason': '日線價量無效'}
        bars.append({**bar, 'date': str(day), 'end': session[1].isoformat()})
    if len(bars) < 50:
        return {'status': 'WAIT', 'reason': '完整日線不足 50 根'}
    present = {b['date'] for b in bars}
    day = datetime.fromisoformat(bars[0]['date']).date()
    last_day = datetime.fromisoformat(bars[-1]['date']).date()
    missing = []
    while day <= last_day:
        if session_for(day, calendar) and str(day) not in present:
            missing.append(str(day))
        day += timedelta(days=1)
    if missing:
        return {'status': 'WAIT', 'reason': '完整日線區間缺交易日', 'missing': missing}
    closes = [b['c'] for b in bars]
    sma20, sma50 = mean(closes[-20:]), mean(closes[-50:])
    ret5 = (closes[-1] / closes[-6] - 1) * 100
    direction = '偏多背景' if closes[-1] > sma20 and ret5 > 0 else '偏空背景' if closes[-1] < sma20 and ret5 < 0 else '混合／待確認'
    base = mean(b['v'] for b in bars[-21:-1])
    return {'status': 'READY', 'complete_bars': len(bars), 'forming_bars_removed': forming,
            'date': bars[-1]['date'], 'bar_end': bars[-1]['end'], 'captured_at': capture['fetched_at'],
            'close': closes[-1], 'return_5d_pct': ret5,
            'return_20d_pct': (closes[-1] / closes[-21] - 1) * 100,
            'sma20': sma20, 'sma50': sma50,
            'daily_volume_vs_prior_20d': bars[-1]['v'] / base if base > 0 else None,
            'prior20_high': max(b['h'] for b in bars[-21:-1]),
            'prior20_low': min(b['l'] for b in bars[-21:-1]),
            'latest_low': bars[-1]['l'], 'latest_high': bars[-1]['h'],
            'background': direction,
            'method': '完整日線收盤與 SMA20、近 5 日報酬的描述性分類；僅補充數天觀察背景，不是新增交易規則。'}


READOUTS = {
    'NASDAQ:AEHR': ('急升反彈，資料先行', '盤中大幅上漲，但上一完整日線仍屬較弱背景；不能只憑當日升幅認定反轉。', '先取得缺失小時線或確認缺線原因，再檢查已完成日線能否回到 SMA20 上方。', '歷史區間缺 4 根預期完整小時線，重查該時段仍未取得，維持 WAIT。'),
    'NASDAQ:BLZE': ('放量但動能未齊', '完整日線仍偏弱；最新完整小時雖放量，但 RSI 與柱值方向未符合固定動能條件。', '觀察完整日線是否回到 SMA20 上方，以及完整小時動能是否改善。', '波幅未達門檻，空方 RSI 區間也不符；急跌後反彈風險仍在。'),
    'NASDAQ:SPCX': ('弱勢背景中的反彈', '近 5 日與近 20 日完整日線報酬皆為負，盤中上漲尚未得到小時放量確認。', '觀察完整日線收復 SMA20，並等候已完成小時線的量價與動能共同確認。', '最新完整小時量比偏低，多空動能皆未全符。'),
    'NYSE:BE': ('空方條件與盤中反彈並存', '上一完整小時的空方動能條件及放量通過，但異常波幅未通過；這是較早時點的歷史核對。', '若弱勢延續，觀察完整日線再測前期低位；若收復 SMA20，須重新評估偏空背景。', '本次盤中快照明顯上漲，不能把前一交易日的小時空方結果當作當下做空訊號。'),
    'NYSE:GEV': ('短期回升，結構仍待修復', '近 5 日略回升，但最新完整日線仍低於 SMA20；背景混合。', '觀察完整日線能否收復 SMA20，並同步取得已完成小時線的量價確認。', '小時量比、波幅及多空動能均未同時符合。'),
    'NASDAQ:MRNA': ('日線偏多，小時量能不足', '近 5 日上升且完整日線位於 SMA20 上方，但最新完整小時的量能與 MACD 條件未齊。', '觀察完整日線維持 SMA20 上方，並等候新一根已完成小時線的放量與動能確認。', '最新完整小時量比偏低；若日線跌回 SMA20 下方，偏多描述須重新評估。'),
}


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser()
    ap.add_argument('--stem', required=True)
    args = ap.parse_args()
    stem = args.stem
    if stem != 'xiaosen-scan-20261103-152244':
        raise ValueError('This dated report renderer is only for the 2026-11-03 manual capture; refresh sources and commentary for another run.')
    report_path = ROOT / 'reports' / (stem + '.json')
    report = json.loads(report_path.read_text(encoding='utf-8'))
    histories = json.loads((ROOT / 'data/raw/tradingview-market-histories-20261103-152244.json').read_text(encoding='utf-8'))
    calendar = json.loads((ROOT / 'data/calendars/nasdaq-2026.json').read_text(encoding='utf-8'))
    selected = [r for r in report['observations'] if r['symbol'] in report['selected_history_symbols']]
    daily_by = {c['request']['symbol']: c for c in histories['daily_captures']}
    for row in selected:
        row['daily_context'] = daily_context(daily_by[row['symbol']], calendar)
        row['research_bucket'] = '等待資料' if row['hourly_confirmation']['status'] == 'WAIT' else '觀察名單／等待確認'
        label, reading, confirmation, rejection = READOUTS[row['symbol']]
        row['research_readout'] = {'label': label, 'interpretation': reading, 'next_confirmation': confirmation, 'first_rejection': rejection,
                                   'valuation_and_mispricing': '未核對估值、盈利預期或事件催化，不能判斷錯價或入場吸引力。'}
    previous = json.loads((ROOT / 'reports/market-scan-20261028-verified.json').read_text(encoding='utf-8'))
    old, new = {r['symbol'] for r in previous['observations']}, {r['symbol'] for r in report['observations']}
    report['snapshot_comparison'] = {'previous_capture': previous['capture_end'], 'previous_count': len(old), 'retained': len(old & new),
                                     'new_in_capture': len(new - old), 'not_in_current_capture': len(old - new),
                                     'limitation': '不同日期的非原子初篩名單差異，不代表新增交易機會、已失效訊號或報酬。'}
    report['observation_horizon'] = '未來數個交易日'
    report['source_links'] = {'spcx_identity': 'https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-8',
                              'calendar': 'https://nasdaqtrader.com/Trader.aspx?id=Calendar'}
    report['latest_hourly_note'] = '歷史擷取時 2026-11-03 首根正規時段小時線尚未完結；完整小時核對截止 2026-11-02 20:30 GMT，當日盤中變動僅為初篩。'
    detail_path = ROOT / 'reports' / (stem + '-details.json')
    with detail_path.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    E = html.escape
    def fmt(v, suffix=''):
        return '—' if v is None else f'{v:,.2f}{suffix}'
    def signed(v):
        return '—' if v is None else f'{v:+.2f}%'
    def source_url(symbol):
        return 'https://www.tradingview.com/symbols/' + symbol.replace(':', '-') + '/'
    table, cards, daily_rows = [], [], []
    for row in selected:
        symbol = row['symbol']; h = row['hourly_confirmation']; d = row['daily_context']; m = h.get('metrics', {})
        momentum = '空方條件符合' if h.get('momentum_conditions_met', {}).get('short') else '多方條件符合' if h.get('momentum_conditions_met', {}).get('long') else '未確認'
        table.append(f'<tr><td><a href="{source_url(symbol)}">{E(symbol)}</a><small>{E(row["description"])}</small></td><td>{fmt(row["close"])}</td><td>{signed(row["change"])}</td><td>{fmt(row.get("relative_volume_10d_calc"))}×</td><td>{fmt(m.get("relative_volume"))}×</td><td>{fmt(h.get("hourly_range_ratio"))}×</td><td>{momentum}</td><td><span class="pill {"amber" if h["status"]=="WAIT" else ""}">{E(row["research_bucket"])}</span></td></tr>')
        if d['status'] == 'READY':
            daily_rows.append(f'<tr><td>{E(symbol)}</td><td>{d["date"]}</td><td>{fmt(d["close"])}</td><td>{signed(d["return_5d_pct"])}</td><td>{signed(d["return_20d_pct"])}</td><td>{fmt(d["sma20"])}</td><td>{fmt(d["sma50"])}</td><td>{fmt(d["daily_volume_vs_prior_20d"])}×</td><td>{E(d["background"])}</td></tr>')
        else:
            daily_rows.append(f'<tr><td>{E(symbol)}</td><td colspan="8">等待資料：{E(d.get("reason", ""))}</td></tr>')
        reading = row['research_readout']
        anchor = f'參考 SMA20 {fmt(d.get("sma20"))}；前 20 根完整日線區間 {fmt(d.get("prior20_low"))}–{fmt(d.get("prior20_high"))} 美元。' if d['status']=='READY' else '日線參考不足。'
        gaps = h.get('quality', {}).get('missing_expected_starts', [])
        gap_html = '<p class="gap">缺線（英國時間，按日期換算）：'+', '.join(E(uk(x)) for x in gaps)+'</p>' if gaps else ''
        cards.append(f'<article class="idea"><div class="idea-head"><h3>{E(symbol)}</h3><span>{E(reading["label"])}</span></div><p>{E(reading["interpretation"])}</p><dl><dt>確認什麼</dt><dd>{E(reading["next_confirmation"])}</dd><dt>先排除什麼</dt><dd>{E(reading["first_rejection"])}</dd><dt>可核對參考</dt><dd>{E(anchor)}</dd><dt>下一步</dt><dd>{"先補足小時歷史資料。" if gaps else "等待新的完整 K 線，再交新聞／圖表角色核對；目前不升級為交易建議。"}</dd></dl>{gap_html}<p class="source">依本次 TradingView OHLCV 與固定條件計算；<a href="{source_url(symbol)}">標的來源</a>。數值區域是歷史參考，不是停損或下單指令。</p></article>')
    coverage_rows = ''.join(f'<tr><td>{E({"volume_spike":"日相對量 ≥ 1.5×","price_up":"日漲幅 ≥ 3%","price_down":"日跌幅 ≤ −3%"}[channel])}</td><td>{stats["page_count"]}</td><td>{stats["matched_observations_before_dedup"]:,}</td><td>{"已讀至末批且校驗通過" if stats["retrieval_completed"] else "覆蓋未完成"}</td></tr>' for channel,stats in report['coverage'].items())
    cc = report['snapshot_comparison']
    page = f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>小森｜美股量價異動掃描 · 2026-11-03</title><style>
    :root{{--ink:#183d34;--muted:#64756d;--line:#dce4da;--paper:#fbfcf7;--green:#275d49;--soft:#edf3e9;--amber:#805b1e}}*{{box-sizing:border-box}}body{{margin:0;background:#f0f3eb;color:var(--ink);font:15px/1.75 'Microsoft JhengHei','Noto Sans TC',sans-serif}}main{{max-width:1280px;margin:auto;padding:42px 34px 60px}}a{{color:#286b5a;text-underline-offset:3px}}header{{border-top:5px solid var(--green);padding-top:26px}}.eyebrow{{font:11px monospace;letter-spacing:2px;color:var(--muted)}}h1{{font-size:34px;line-height:1.3;margin:14px 0}}h2{{font-size:23px;margin:0 0 15px}}h3{{font-size:19px;margin:0}}.lead{{font-size:19px;max-width:970px}}.meta,.source,small{{font-size:12px;color:var(--muted)}}small{{display:block}}.summary{{display:grid;grid-template-columns:repeat(4,1fr);gap:13px;margin:25px 0}}.stat{{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:20px}}.stat b{{display:block;font-size:32px;line-height:1.4}}.stat span{{font-size:12px;color:var(--muted)}}section{{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:26px;margin-top:22px}}.notice{{border-left:4px solid #ba9453;background:#f5edda;padding:15px 18px;font-size:13px;margin:18px 0}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:12px;text-align:left}}th{{font-weight:600;color:#466150;background:var(--soft);white-space:nowrap}}td,th{{padding:12px 10px;border-bottom:1px solid var(--line);vertical-align:top}}td{{min-width:85px}}td:first-child{{min-width:150px}}td a{{font-weight:600;white-space:nowrap}}.pill{{display:inline-block;background:#e8efe3;color:#4d6a4b;border-radius:5px;padding:3px 7px;font-size:11px;min-width:110px}}.pill.amber{{background:#f3e6cc;color:var(--amber)}}.cards{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}.idea{{border:1px solid var(--line);border-radius:9px;padding:20px}}.idea-head{{display:flex;justify-content:space-between;gap:15px;align-items:center;border-bottom:1px solid var(--line);padding-bottom:12px}}.idea-head span{{font-size:12px;color:var(--muted)}}.idea p{{font-size:13px}}dl{{display:grid;grid-template-columns:82px 1fr;font-size:12px;gap:9px}}dt{{font-weight:600}}dd{{margin:0;color:#4e6357}}.gap{{background:#f7efdf;padding:10px}}.method{{columns:2;column-gap:40px;font-size:13px}}.method p{{break-inside:avoid}}footer{{font-size:12px;color:var(--muted);margin-top:24px}}@media(max-width:700px){{main{{padding:24px 15px}}h1{{font-size:26px}}section{{padding:18px}}.summary{{grid-template-columns:1fr 1fr}}.cards{{grid-template-columns:1fr}}.method{{columns:1}}.lead{{font-size:16px}}}}@media print{{body{{background:white}}main{{max-width:none;padding:10px}}section,.idea{{break-inside:avoid}}}}
    </style><main><header><div class="eyebrow">小森 · OPPORTUNITY SCOUT / 2026.11.03</div><h1>量價異動已找到，完整確認仍需等待。</h1><p class="lead">本次 4,708 個去重觀察標的中，優先覆核六隻：五隻可計算完整小時條件，一隻等待補資料。六隻均未同時確認「小時放量、異常波幅與動能」。目前保留觀察，不把盤中反彈升級為交易訊號。</p><p class="meta">初篩擷取：{uk(report['capture_start'])} 至 {uk(report['capture_end'])} · 美股／未來數個交易日／多空兩者 · 手動執行一次</p></header>
    <div class="summary"><div class="stat"><b>4,708</b><span>去重量價異動觀察標的</span></div><div class="stat"><b>38</b><span>三通道批次均讀至末批</span></div><div class="stat"><b>5 + 1</b><span>五隻可覆核／一隻等待資料</span></div><div class="stat"><b>0 / 6</b><span>三項全符／優先六隻</span></div></div>
    <div class="notice"><strong>先看資料時點。</strong> {E(report['latest_hourly_note'])} 完整日線使用 11 月 2 日收市數據。篩選器未提供逐筆報價時間及延遲狀態；擷取時間不是報價時間。</div>
    <section><h2>優先觀察名單</h2><p class="source">日相對量是來源的日線初篩欄位；小時量比是過去 20 交易日同時段比較。兩者不可混用。六隻按原有優先分數及成交額排序，未強制平分多空。</p><div class="scroll"><table><thead><tr><th>標的／來源</th><th>初篩價 USD¹</th><th>來源日漲跌¹</th><th>日相對量¹</th><th>完整小時量比²</th><th>小時波幅倍數²</th><th>完整小時動能²</th><th>研究狀態</th></tr></thead><tbody>{''.join(table)}</tbody></table></div><p class="source">¹ 11/3 15:23 GMT 擷取的盤中篩選器快照，逐筆報價時間／延遲未提供。² 截至 11/2 20:30 GMT 的最後完整一小時；排除當日未完結線與收市不足一小時的尾段。AEHR 有缺線，未確認。</p></section>
    <section><h2>數天觀察：完整日線背景</h2><p class="source">來源為本次新取得的日 OHLCV；每隻已排除 11/3 未收完的日線。五日／二十日報酬均以完整日線收盤計算；日量比為最新完整日量除以前 20 根完整日量均值。</p><div class="scroll"><table><thead><tr><th>標的</th><th>完整交易日</th><th>收盤 USD</th><th>近 5 日</th><th>近 20 日</th><th>SMA20</th><th>SMA50</th><th>完整日量／前20日</th><th>描述性背景</th></tr></thead><tbody>{''.join(daily_rows)}</tbody></table></div><p class="source">日線背景只描述 SMA20 與近五日價格關係，不取代固定 RSI／MACD／DMA 規則，也不構成新策略或交易批准。</p></section>
    <section><h2>每隻接下來要證明什麼</h2><div class="cards">{''.join(cards)}</div><p class="source">六隻的估值、盈利預期、已反映的催化劑及借券條件尚未核對。現階段不能判斷錯價、報酬風險是否划算或部位規模；所有候選均停留在研究觀察層。</p></section>
    <section><h2>三通道覆蓋與前次快照</h2><div class="scroll"><table><thead><tr><th>通道</th><th>批次</th><th>通道內筆數（含邊界重複）</th><th>核對</th></tr></thead><tbody>{coverage_rows}</tbody></table></div><p>4,708 隻中，4,702 隻尚未做歷史覆核，未覆核不等於不符合。分批擷取期間市場會變動，即使各通道讀至末批，也不是同一瞬間的完整市場快照。</p><p class="source">與 10/28 保存名單比較：兩次皆出現 {cc['retained']:,} 隻；僅本次出現 {cc['new_in_capture']:,} 隻；本次未出現 {cc['not_in_current_capture']:,} 隻。這只是名單差異，不是新增機會數、失效訊號數或績效。</p></section>
    <section><h2>方法、來源與資料缺口</h2><div class="method"><p><b>固定篩選：</b>TradingView america 股票市場，有正成交量，納入 OTC 並保留標記。日相對量 ≥1.5× 或日漲跌達 ±3%。優先六隻才套主要交易所、US$5、日量 50 萬股門檻。</p><p><b>小時確認：</b>同時段量比 ≥1.5×；最新高低差相對前 20 根完整小時平均高低差 ≥2×；固定 RSI／MACD／DMA 動能。波幅比較不是 ATR。</p><p><b>日線來源：</b>TradingView MCP，每隻取得 120 根（SPCX 可用 100 根），排除未完結日線後分別為 119／99 根；已檢查區間交易日缺漏。</p><p><b>資料時點：</b>歷史取得於 11/3 15:25:27–15:25:28 GMT；最後完整日線收市為 11/2 21:00 GMT。來源可能即時或延遲，取決於資料訂閱，未驗證具體權限及綜合成交量覆蓋。</p><p><b>AEHR：</b>完整小時區間缺四根。額外查詢同一天仍未回傳該四根，因此不補造、不把它視為零成交；原始缺線重查已保存。</p><p><b>標的核對：</b>公司名稱及代號依來源回傳；SPCX 發行人與代碼另以 <a href="https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-8">Nasdaq 官方上市通知</a>交叉核對。交易時段參考 <a href="https://nasdaqtrader.com/Trader.aspx?id=Calendar">Nasdaq 交易日曆</a>。</p><p><b>尚未驗證：</b>新聞、社群、估值、期權、借券、帳戶風險及真實成交。本次沒有修改交易規則、帳本或部位，也沒有批准或執行交易。</p></div><p class="source"><a href="{stem}-details.json">完整觀察名單與計算明細 JSON</a> · <a href="{stem}.md">小時覆核摘要 Markdown</a> · <a href="../data/raw/tradingview-market-scan-20261103-152244-captured.json">原始初篩資料</a> · <a href="../data/raw/tradingview-market-histories-20261103-152244.json">原始日線／小時線</a> · <a href="../data/raw/tradingview-AEHR-gap-review-20261103-152244.json">AEHR 缺線重查</a></p></section>
    <footer>小森 · 真實資料掃描紀錄。價量異動不保證趨勢延續；沒有通過確認不代表 4,708 隻全都沒有機會。像素辦公室動畫尚未與這次真實任務連接。</footer></main></html>'''
    output_path = ROOT / 'reports' / (stem + '.html')
    output_path.write_text(page, encoding='utf-8') if not output_path.exists() else (_ for _ in ()).throw(FileExistsError(output_path))
    print(json.dumps({'html': str(output_path), 'details': str(detail_path), 'counts': report['counts'], 'comparison': cc,
                      'daily': [{ 'symbol': r['symbol'], **r['daily_context']} for r in selected]}, ensure_ascii=False))


if __name__ == '__main__':
    main()
