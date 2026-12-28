import { api, toast } from './common.js';

const endpoint = '/api/table-preferences';
let orders = {};
let pending = Promise.resolve();
const original = new WeakMap();

export async function loadColumns() {
  try { orders = await api(endpoint); }
  catch { toast('列顺序读取失败，暂用默认顺序。', true); }
}

export const columnsSaved = () => pending;

function persist(table, columns) {
  orders[table] = columns;
  pending = pending.then(() => api(endpoint, 'POST', {table, columns}))
    .catch(() => toast('列顺序保存失败，重新启动后可能恢复原顺序。', true));
}

// 分页、筛选、行情刷新和弹窗都会重建行，始终从每行原始单元格映射到当前表头。
function cells(row) {
  if (!original.has(row)) original.set(row, [...row.cells]);
  return original.get(row);
}

export function arrangeColumns(table) {
  const head = table.tHead?.rows[0];
  if (!head) return;
  const headers = cells(head);
  const keys = headers.map(th => th.dataset.column || th.id || th.textContent.trim());
  if (new Set(keys).size !== keys.length) return;
  const name = table.id === 'preview-table' ? 'preview-' + keys.length + '-table' : table.id;
  if (!head.dataset.movable) {
    head.dataset.movable = 'true';
    bindDrag(head, name, keys);
    for (const th of headers) th.title = [th.title, '拖动调整列顺序'].filter(Boolean).join(' · ');
  }
  const saved = orders[name];
  if (!Array.isArray(saved)) return;
  const order = [...new Set([...saved.filter(k => keys.includes(k)), ...keys])].map(k => keys.indexOf(k));
  for (const row of table.rows) {
    if (row.cells.length !== keys.length) continue;
    const source = cells(row);
    if (order.some((i,j) => source[i] !== row.cells[j])) row.replaceChildren(...order.map(i => source[i]));
  }
}

function bindDrag(head, name, keys) {
  const table = head.closest('table');
  const wrap = table.closest('.table-wrap');
  let drag;
  let suppressClick = false;
  head.addEventListener('click', e => {
    if (suppressClick && e.detail) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }, true);
  head.onpointerdown = e => {
    suppressClick = false;
    const th = e.target.closest('th');
    if (!th || !e.isPrimary || e.button !== 0 || e.target.closest('.chart-switch')) return;
    drag = {th, id:e.pointerId, x:e.clientX};
    e.target.setPointerCapture(e.pointerId);
  };
  // 以拖动前的列边界判定落点。让位动画不会反过来改变命中区域。
  function begin() {
    const headers = [...head.cells];
    const rows = [...table.rows].filter(row => row.cells.length === headers.length);
    const columns = headers.map((th,i) => rows.map(row => row.cells[i]));
    for (const col of columns) for (const cell of col) {
      for (const animation of cell.getAnimations()) {
        if (animation.id === 'snap') animation.cancel();
      }
    }
    const from = drag.th.cellIndex;
    Object.assign(drag, {
      columns, from, rects: headers.map(th => th.getBoundingClientRect()),
      left: wrap?.scrollLeft || 0, limit: wrap ? wrap.scrollWidth - wrap.clientWidth : 0,
    });
    for (const cell of columns[from]) cell.classList.add('moving');
    table.classList.add('reordering');
    if (drag.limit > 0) drag.frame = requestAnimationFrame(scroll);
  }
  function move() {
    const {rects, from, columns} = drag;
    const x = drag.at + (wrap?.scrollLeft || 0) - drag.left;
    const to = rects.findIndex(r => x < r.right);
    const target = to < 0 ? rects.length - 1 : to;
    const dx = Math.max(rects[0].left - rects[from].left,
      Math.min(rects.at(-1).right - rects[from].right, x - drag.x));
    for (const cell of columns[from]) cell.style.transform = `translateX(${dx}px)`;
    if (target === drag.target) return;
    drag.target = target;
    columns.forEach((col,i) => {
      if (i === from) return;
      const shift = i >= target && i < from ? 1 : i <= target && i > from ? -1 : 0;
      const transform = shift ? `translateX(${shift * rects[from].width}px)` : '';
      for (const cell of col) cell.style.transform = transform;
    });
  }
  function scroll() {
    if (!drag) return;
    const box = wrap.getBoundingClientRect();
    const dx = drag.at > box.right - 22 ? 10 : drag.at < box.left + 22 ? -10 : 0;
    if (dx) {
      wrap.scrollLeft = Math.min(drag.limit, wrap.scrollLeft + dx);
      move();
    }
    drag.frame = requestAnimationFrame(scroll);
  }
  head.onpointermove = e => {
    if (drag?.id !== e.pointerId || !e.buttons) return;
    if (!drag.columns && Math.abs(e.clientX - drag.x) < 5) return;
    drag.at = e.clientX;
    if (!drag.columns) begin();
    move();
  };
  head.onpointerup = head.onpointercancel = head.onlostpointercapture = e => {
    if (drag?.id !== e.pointerId) return;
    const {from, target, columns, frame} = drag;
    drag = null;
    if (!columns) return;
    cancelAnimationFrame(frame);
    suppressClick = true;
    const before = columns.map(col => col[0].getBoundingClientRect().left);
    table.classList.remove('reordering');
    for (const col of columns) for (const cell of col) {
      cell.classList.remove('moving');
      cell.style.transform = '';
    }
    if (e.type === 'pointerup' && from !== target) {
      const order = [...head.cells].map(cell => keys[cells(head).indexOf(cell)]);
      const [moved] = order.splice(from, 1);
      order.splice(target, 0, moved);
      persist(name, order);
      arrangeColumns(table);
    }
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const offsets = columns.map((col,i) => before[i] - col[0].getBoundingClientRect().left);
    columns.forEach((col,i) => {
      if (Math.abs(offsets[i]) < 0.5) return;
      for (const cell of col) cell.animate(
        [{transform:`translateX(${offsets[i]}px)`}, {transform:'none'}],
        {id:'snap',duration:190,easing:'cubic-bezier(.18,.8,.25,1)'});
    });
  };
}
