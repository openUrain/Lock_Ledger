import { profitClass } from './appearance.js';
import { $, esc, fmt, fmtProfit, showEmpty, api } from './common.js';
import { paginate } from './pagination.js';
import { serverLabel } from './server-tags.js';
import { prepareArt, itemLabel } from './art.js';

// ---------- 概览 ----------
async function loadOverview() {
  renderOverview(await api('/api/overview'));
}

function renderOverview(st) {
  $('ov-total').textContent = fmt(st.buy_total);
  $('ov-sold').textContent = fmt(st.sold_amt);
  $('ov-tax').textContent = fmt(st.tax || 0);
  const p = $('ov-profit');
  p.textContent = fmtProfit(st.profit);
  p.className = 'stat-value ' + profitClass(st.profit);
  $('ov-remain').textContent = fmt(st.remain_cost);
  for (const value of $('overview').querySelectorAll('.stat-value')) value.title = value.textContent;
  fitOverview();
}

export function fitOverview() {
  const strip = $('overview');
  strip.classList.remove('stacked');
  if (strip.scrollWidth > strip.clientWidth + 1) strip.classList.add('stacked');
}

// ---------- 盈亏统计 ----------
async function loadStats() {
  const g = $('stats-group').value;
  const [{ rows, overview }] = await Promise.all([
    api('/api/stats?overview=1&group=' + g), g === 'item' && prepareArt(),
  ]);
  if (g !== $('stats-group').value) return;
  renderOverview(overview);
  paginate('stats-table', rows, renderStats, { key: g });
}

function renderStats(rows) {
  const tbody = document.querySelector('#stats-table tbody');
  tbody.innerHTML = rows.map((r) => `
    <tr>
      <td>${r.contexts ? itemLabel(r.label, null, null, r.contexts) : serverLabel(r.server, r.label)}</td>
      <td class="num">${r.buy_cnt}</td>
      <td class="num">${fmt(r.buy_total)}</td>
      <td class="num">${fmt(r.sold_amt)}</td>
      <td class="num ${profitClass(r.profit)}">${fmtProfit(r.profit)}</td>
      <td class="num">${fmt(r.remain_cost)}</td>
    </tr>`).join('');
  const byServer = rows.some(r => r.server);
  tbody.closest('table').classList.toggle('by-server', byServer);
  tbody.tabIndex = byServer ? 0 : -1;
  if (byServer) tbody.setAttribute('aria-label', '上下键选择区服，Shift+F10 编辑标签');
  else tbody.removeAttribute('aria-label');
  if (byServer) {
    for (const row of tbody.rows) {
      row.addEventListener('click', () => {
        tbody.querySelector('tr.selected')?.classList.remove('selected');
        row.classList.add('selected');
      });
    }
  }
  if (!rows.length) showEmpty(tbody, '暂无在库道具。历史卖出可在「交易流水」查看。');
}

export { loadOverview, loadStats };
