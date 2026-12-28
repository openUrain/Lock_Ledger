// 每个表在当前窗口内独立记忆排序。排序始终作用在筛选后的全量结果上。
const ranks = new Map();

export function rankKey(id) {
  const rank = ranks.get(id);
  return rank ? rank.field + ':' + rank.direction : '';
}

export function ranked(id, rows, metric) {
  const rank = ranks.get(id);
  if (!rank) return rows;
  const sign = rank.direction === 'descending' ? -1 : 1;
  return rows.slice().sort((a,b) => {
    const x = metric(a,rank.field), y = metric(b,rank.field);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    return (x - y) * sign;
  });
}

export function bindRanking(id, redraw) {
  const table = document.getElementById(id);
  const headers = table.querySelectorAll('th[data-order]');
  function indicate() {
    const rank = ranks.get(id);
    for (const th of headers) {
      if (rank?.field === th.dataset.order) th.setAttribute('aria-sort',rank.direction);
      else th.removeAttribute('aria-sort');
    }
  }
  for (const th of headers) {
    const label = th.querySelector('.profit-head > span') || th;
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label.textContent;
    button.className = 'rank-button';
    label.replaceChildren(button);
    th.title = [th.title,'点击切换降序、升序和默认顺序'].filter(Boolean).join(' · ');
    th.addEventListener('click', e => {
      if (e.target.closest('.chart-switch')) return;
      const field = th.dataset.order;
      const rank = ranks.get(id);
      const last = rank?.field === field ? rank.direction : null;
      if (last === 'ascending') ranks.delete(id);
      else ranks.set(id,{field,direction:last ? 'ascending' : 'descending'});
      indicate();
      redraw();
    });
  }
  indicate();
}
