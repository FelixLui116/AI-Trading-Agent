"""阿聞逐股新聞分析的結構、驗證及顯示整理；只作研究參考，不批准或阻止交易。

每隻股票交付：發生甚麼、為何影響公司、可能影響方向（推論）、何時值得追蹤，
並附來源及事件／發布／取得時間（均需時區）。資料不足時具體寫缺甚麼、影響哪個結論。
"""
import re
from datetime import date, datetime, timezone
from urllib.parse import urlparse

SCHEMA = 'news-analysis-v2'
DIRECTIONS = {'POSITIVE': '可能偏正面', 'NEGATIVE': '可能偏負面', 'MIXED': '正負因素並存', 'UNCLEAR': '方向未明'}
# 來源優先次序：監管／公司原文先於媒體；TradingView 只作補充索引。
SOURCE_KINDS = {'sec_filing': 'SEC 文件', 'company_ir': '公司投資者關係', 'regulator': '監管／政府公告',
                'news': '新聞媒體', 'tradingview': 'TradingView 新聞（補充）', 'other': '其他'}
ACCESS = {'full_text': '已讀原文', 'summary': '只讀摘要／轉載', 'index': '只見標題索引'}
PLACEHOLDER = re.compile(r'^__[A-Z_]+__$')
# 空泛狀態字眼不能代替分析內容。
VAGUE = ('尚未查核', '待查核', '待取得', '尚未核實新增公告', '非中性結論')
TEXT_FIELDS = ('headline', 'what_happened', 'why_it_matters', 'next_watch')
LEGACY = {'what_happened': 'event_summary', 'why_it_matters': 'interpretation'}


def is_placeholder(value):
    return not isinstance(value, str) or not value.strip() or bool(PLACEHOLDER.match(value.strip()))


def _time(value, label, now):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} 必須是含時區的 ISO 時間')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError(f'{label} 不是有效 ISO 時間：{value}') from None
    if result.tzinfo is None:
        raise ValueError(f'{label} 必須包含時區：{value}')
    if result > now:
        raise ValueError(f'{label} 不能是未來時間：{value}')
    return result


def _event_time(value, label):
    """事件時間可為日期（YYYY-MM-DD，未知時刻）或含時區時間；未來事件（如聽證會、解禁）容許。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{label} 需填日期或含時區時間')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        date.fromisoformat(value)
        return value
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError(f'{label} 必須包含時區：{value}')
    return value


def _text(record, key, symbol):
    value = record.get(key)
    if value is None and key in LEGACY:
        value = record.get(LEGACY[key])
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{symbol}：缺少「{key}」')
    if any(word in value for word in VAGUE) and len(value.strip()) < 40:
        raise ValueError(f'{symbol}：「{key}」只有空泛狀態字眼，須寫具體內容')
    return value.strip()


def safe_url(url):
    parsed = urlparse(url if isinstance(url, str) else '')
    return parsed.scheme == 'https' and bool(parsed.hostname) and not parsed.username and not parsed.password


def _source(source, symbol, now):
    if not isinstance(source, dict) or not safe_url(source.get('url')):
        raise ValueError(f'{symbol}：來源必須是不含憑證的 HTTPS 連結')
    if not str(source.get('name') or '').strip():
        raise ValueError(f'{symbol}：來源需要名稱')
    kind = source.get('kind', 'other')
    access = source.get('access', 'summary')
    if kind not in SOURCE_KINDS or access not in ACCESS:
        raise ValueError(f'{symbol}：來源類別或讀取範圍無效')
    result = {'name': str(source['name']).strip(), 'url': source['url'], 'kind': kind, 'access': access}
    published = retrieved = None
    if source.get('published_at'):
        published = _time(source['published_at'], f'{symbol} 來源發布時間', now)
        result['published_at'] = source['published_at']
    if source.get('retrieved_at'):
        retrieved = _time(source['retrieved_at'], f'{symbol} 來源取得時間', now)
        result['retrieved_at'] = source['retrieved_at']
    if published and retrieved and retrieved < published:
        raise ValueError(f'{symbol}：取得時間早於發布時間')
    return result


def normalize_analysis(symbol, record, now=None):
    """驗證並整理一隻股票的新聞分析；回傳 news-analysis-v2 或在資料不全時拋出原因。"""
    now = now or datetime.now(timezone.utc)
    status = record.get('status')
    analysis = record.get('analysis') or {}
    gap = record.get('gap') or analysis.get('gap')
    sources = [_source(s, symbol, now) for s in (analysis.get('sources') or record.get('sources') or [])
               if isinstance(s, dict) and s.get('url')]
    result = {'schema': SCHEMA, 'status': status, 'sources': sources}
    if gap is not None:
        if not isinstance(gap, dict):
            raise ValueError(f'{symbol}：gap 格式無效')
        missing, affects = str(gap.get('missing') or '').strip(), str(gap.get('affects') or '').strip()
        attempted = gap.get('attempted')
        if not missing or not affects or not isinstance(attempted, list) or not attempted:
            raise ValueError(f'{symbol}：資料缺口須寫明缺甚麼（missing）、影響哪個結論（affects）及已嘗試來源（attempted）')
        result['gap'] = {'missing': missing, 'affects': affects, 'attempted': [str(a) for a in attempted][:8]}
    if status == 'GAP' and 'gap' not in result:
        raise ValueError(f'{symbol}：GAP 必須具體寫明缺甚麼及影響哪個結論')
    if not analysis:
        if status == 'CHECKED':
            raise ValueError(f'{symbol}：已查核必須交付發生甚麼、為何影響、方向及追蹤時間')
        return result
    if analysis.get('no_new_event') is True:
        # 已查來源但窗口內沒有新事件：可以是有效結果，但必須列出實際查過的原文來源。
        if not sources:
            raise ValueError(f'{symbol}：「沒有新事件」必須列出實際查過的公告／SEC 來源')
        result.update(no_new_event=True, headline=_text(analysis, 'headline', symbol),
                      what_happened=_text(analysis, 'what_happened', symbol),
                      why_it_matters=str(analysis.get('why_it_matters') or analysis.get('interpretation') or '').strip()
                      or '查核窗口內沒有新公告，因此不能用公司事件解釋近期股價變動；不等於沒有風險。',
                      next_watch=_text(analysis, 'next_watch', symbol), direction='UNCLEAR')
    else:
        for key in TEXT_FIELDS:
            result[key] = _text(analysis, key, symbol)
        direction = analysis.get('direction', 'UNCLEAR')
        if direction not in DIRECTIONS:
            raise ValueError(f'{symbol}：方向只可為 {"/".join(DIRECTIONS)}')
        result['direction'] = direction
        if status == 'CHECKED' and not sources:
            raise ValueError(f'{symbol}：已查核分析必須附可回查來源')
    if analysis.get('direction_basis'):
        result['direction_basis'] = str(analysis['direction_basis']).strip()
    if analysis.get('event_at'):
        result['event_at'] = _event_time(analysis['event_at'], f'{symbol} 事件時間')
    elif analysis.get('event_date') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(analysis['event_date'])):
        result['event_at'] = analysis['event_date']
    if analysis.get('event_date') and result.get('event_at') != analysis['event_date']:
        result['event_note'] = str(analysis['event_date'])  # 舊格式的自由文字事件時間，原樣保留
    if analysis.get('watch_from'):
        result['watch_from'] = _event_time(analysis['watch_from'], f'{symbol} 追蹤時間')
    published = [s['published_at'] for s in sources if s.get('published_at')]
    if analysis.get('published_at'):
        _time(analysis['published_at'], f'{symbol} 發布時間', now)
        published.insert(0, analysis['published_at'])
    if published:
        result['published_at'] = published[0]
    retrieved = analysis.get('retrieved_at') or analysis.get('checked_at') or record.get('checked_at')
    if retrieved:
        _time(retrieved, f'{symbol} 取得時間', now)
        result['retrieved_at'] = retrieved
    if result.get('published_at') and result.get('retrieved_at') and \
            _time(result['retrieved_at'], '取得', now) < _time(result['published_at'], '發布', now):
        raise ValueError(f'{symbol}：取得時間早於發布時間')
    return result


def pending_note(symbol, batch_id, scan_as_of):
    """未交回時的具體說明：缺甚麼、影響哪個結論；不寫成中性或零風險。"""
    return (f'{symbol} 本批（{batch_id}，小森交接 {scan_as_of}）新聞研究未交回：未有公司公告、SEC 文件或財報事件的核查結果，'
            '因此不能判斷近期股價變動是否有公司事件支持，也不能排除重大風險。')


def source_rank(source):
    return list(SOURCE_KINDS).index(source.get('kind', 'other'))
