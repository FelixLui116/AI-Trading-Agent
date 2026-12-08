function renderActiveStocks(limit = 30) {
  const panel = document.querySelector('#activeStocks');
  const snapshot = window.ACTIVE_STOCKS;
  const status = panel.querySelector('[role=status]');
  const table = panel.querySelector('table');
  const body = panel.querySelector('tbody');
  body.replaceChildren();
  if (!snapshot?.rows?.length) {
    status.textContent = '尚未取得合格的排行資料。';
    table.hidden = true;
    return;
  }
  const time = new Intl.DateTimeFormat('zh-HK', {
    timeZone: 'Europe/London', dateStyle: 'medium', timeStyle: 'short'
  }).format(new Date(snapshot.as_of));
  table.hidden = false;
  const visibleStocks = snapshot.rows.slice(0, limit);
  const reviewed = visibleStocks.filter(stock => stock.review?.status === 'REVIEWED').length;
  const scope = snapshot.partial
    ? `小森掃描榜 · ${time} 倫敦時間 · 僅涵蓋本輪已保存標的`
    : `${snapshot.scope} · ${time} 倫敦時間`;
  const dates = snapshot.quote_dates?.length ? ` · 行情交易日 ${snapshot.quote_dates.join('、')} · 名錄覆蓋有缺口，見雙榜說明` : '';
  status.textContent = `${scope}${dates} · 顯示 ${visibleStocks.length} 隻 · 已覆核 ${reviewed}/${visibleStocks.length}`;
  const usd = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD', maximumFractionDigits:0});
  const shares = new Intl.NumberFormat('en-US');
  visibleStocks.forEach((stock, index) => {
    const row = body.insertRow();
    const review = stock.review;
    const ready = review?.status === 'REVIEWED';
    const waiting = review?.status === 'WAIT' ? '待資料' : '未覆核';
    const momentum = ready && (review.momentum.long ? '偏多' : review.momentum.short ? '偏空' : '未確認');
    const barTime = ready ? new Intl.DateTimeFormat('zh-HK', {
      timeZone: 'Europe/London', dateStyle: 'short', timeStyle: 'short'
    }).format(new Date(review.bar_end)) : '—';
    [index + 1, stock.symbol, stock.name, usd.format(stock.value), shares.format(stock.volume),
      ready ? `${review.relative_volume.toFixed(2)}× · ${review.volume_spike ? '放量' : '未達門檻'}` : waiting,
      ready ? `${review.range_ratio.toFixed(2)}× · ${review.abnormal_range ? '異常' : '未達門檻'}` : waiting,
      ready ? momentum : waiting, barTime]
      .forEach(value => { row.insertCell().textContent = value; });
  });
}

document.querySelectorAll('[data-active-limit]').forEach(button => {
  button.addEventListener('click', () => {
    document.querySelectorAll('[data-active-limit]').forEach(control => {
      control.setAttribute('aria-pressed', String(control === button));
    });
    renderActiveStocks(Number(button.dataset.activeLimit));
  });
});
renderActiveStocks();
