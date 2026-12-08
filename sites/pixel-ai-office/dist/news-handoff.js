function renderNewsHandoff() {
  const box = document.querySelector('#newsHandoffBox');
  const batch = window.NEWS_HANDOFF;
  box.replaceChildren();
  if (!batch?.symbols?.length) {
    box.textContent = '小森 → 呀聞 · 等待完成的成交額榜';
    return;
  }
  const time = new Intl.DateTimeFormat('zh-HK', {
    timeZone: 'Europe/London', dateStyle: 'short', timeStyle: 'short'
  }).format(new Date(batch.scan_as_of));
  box.textContent = `小森交接 · ${time} 倫敦時間 · ${batch.symbols.join('、')} · ${['completed','CHECKED'].includes(batch.status) ? '已查核' : '待查新聞'}`;
  if (['completed','CHECKED'].includes(batch.status) && /^\.\.\/\.\.\/\.\.\/reports\/[a-z0-9._-]+\.md$/i.test(batch.report_href)) {
    const link = document.createElement('a');
    link.href = batch.report_href;
    link.textContent = '查看本批新聞';
    box.append(' · ', link);
  }
}

renderNewsHandoff();
