import { arrangeColumns } from './columns.js';
// 分组、检索和排序先在完整结果上完成，表格每次最多绘制 100 行。
const PAGE_SIZE = 100;
const positions = new WeakMap();
const number = new Intl.NumberFormat('zh-CN');

function pageNumbers(current, count) {
  const start = Math.max(1, Math.min(count - 4, current - 2));
  const end = Math.min(count, start + 4);
  const pages = [];
  if (start > 1) pages.push(1);
  if (start > 2) pages.push(null);
  for (let p = start; p <= end; p++) pages.push(p);
  if (end < count - 1) pages.push(null);
  if (end < count) pages.push(count);
  return pages;
}

function control(text, page, disabled, current = false) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = text;
  button.dataset.page = page;
  button.disabled = disabled;
  if (typeof text === 'number') button.setAttribute('aria-label', '第 ' + page + ' 页');
  if (current) button.setAttribute('aria-current', 'page');
  return button;
}

export function paginate(id, rows, render, { key = '', reset = false } = {}) {
  const table = document.getElementById(id);
  const wrap = table.closest('.table-wrap') || table;
  const old = positions.get(table);
  const count = Math.ceil(rows.length / PAGE_SIZE) || 1;
  const changed = old && key !== old.key;
  const pager = old?.pager || document.createElement('nav');
  if (!old) {
    pager.className = 'pagination';
    pager.id = id + '-pages';
    pager.setAttribute('aria-label', table.matches('table') ? '表格分页' : '批次分页');
    pager.setAttribute('aria-controls', id);
    wrap.after(pager);
  }
  // 排序或切换价格来源会复用同一批数据对象。只给仍在当前页的记录做位移动画。
  const sortable = table.querySelector('th[data-order]');
  let before;
  if (sortable && changed && old.page === 1 && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
    before = new Map(old.visible.map((r,i) => [r, table.tBodies[0].rows[i]?.getBoundingClientRect().top]));
  }
  const context = { pager, key, page: 1 };
  positions.set(table, context);

  function draw(index, move = false) {
    const page = context.page = Math.min(Math.max(index, 1), count);
    const start = (page - 1) * PAGE_SIZE;
    const visible = rows.slice(start, start + PAGE_SIZE);
    if (sortable) context.visible = visible;
    render(visible);
    arrangeColumns(table);
    pager.hidden = count <= 1;
    pager.replaceChildren();
    if (!pager.hidden) {
      const label = document.createElement('span');
      label.className = 'page-summary';
      label.setAttribute('role', 'status');
      label.textContent = '共 ' + number.format(rows.length) + ' 条　' + page + ' / ' + count + ' 页';
      const controls = document.createElement('div');
      controls.className = 'page-controls';
      controls.append(control('上一页', page - 1, page === 1));
      for (const p of pageNumbers(page, count)) {
        if (p) controls.append(control(p, p, false, page === p));
        else {
          const dots = document.createElement('span');
          dots.textContent = '…';
          dots.setAttribute('aria-hidden', 'true');
          controls.append(dots);
        }
      }
      controls.append(control('下一页', page + 1, page === count));
      pager.append(label, controls);
    }
    if (move && table.getClientRects().length) {
      wrap.scrollTop = 0;
      const dialogBody = table.closest('.modal-body');
      if (dialogBody) dialogBody.scrollTop = 0;
      else window.scrollTo(0, 0);
      const body = table.tBodies?.[0] || table;
      if (!body.hasAttribute('tabindex')) body.tabIndex = -1;
      body.focus({ preventScroll: true });
    }
  }

  pager.onclick = event => {
    const button = event.target.closest('button[data-page]');
    if (!button || button.disabled || button.hasAttribute('aria-current')) return;
    draw(Number(button.dataset.page), true);
  };
  if (changed || reset) wrap.scrollTop = 0;
  draw(changed || reset ? 1 : old?.page || 1);
  if (before) {
    context.visible.forEach((record,i) => {
      const top = before.get(record);
      if (top == null) return;
      const row = table.tBodies[0].rows[i];
      const offset = top - row.getBoundingClientRect().top;
      if (Math.abs(offset) < 1) return;
      const dy = Math.max(-64,Math.min(64,offset));
      row.animate([{transform:`translateY(${dy}px)`,opacity:.15},{transform:'none',opacity:1}],
        {duration:210,easing:'cubic-bezier(.2,.8,.2,1)'});
    });
    before = null;
  }
  if (changed && !reset && table.getClientRects().length && !table.closest('dialog')) {
    window.scrollTo(0, 0);
  }
}
