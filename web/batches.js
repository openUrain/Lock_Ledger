import { accountLabel, accountText } from './privacy.js';
import { $, api, esc, fmt, fmtUnit, loadSettings, saveSettings, state, toast } from './common.js';
import { openBuy, openDetail } from './purchases.js';
import { paginate } from './pagination.js';
import { itemLabel } from './art.js';

// 库存行是唯一选择来源。换行、换页、刷新时舍弃旧请求，不把其他账号的批次画过来。
let selection = null;
let pending = null;
let collapsed = false;

function message(text = '') {
  $('batch-message').textContent = text;
  $('batch-message').hidden = !text;
}

function renderCards(rows) {
  const list = $('batch-list');
  list.replaceChildren();
  for (const batch of rows) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'batch-card';
    card.dataset.id = batch.id;
    card.title = '编辑这笔买入';
    card.innerHTML = `<time>${esc(batch.buy_date || '日期未填写')}</time>
      <span class="batch-body">
        <span>单价 <strong>${fmtUnit(batch.price)}</strong></span>
        <span>剩余 <strong>${batch.qty - batch.sold_qty}</strong> 件</span>
      </span>`;
    card.addEventListener('click', () => openBuy(batch));
    list.append(card);
  }
}

function showBatches(rows) {
  // 抽屉按卖出顺序显示，双击明细仍按买入日期倒序。
  message(rows.length ? '' : '库存已变化，请刷新库存。');
  paginate('batch-list', rows.slice().reverse(), renderCards, { reset: true });
}

function loadBatches() {
  if (pending) return pending;
  const row = selection;
  if (!row) return;
  const { item, server, accountId } = row.dataset;
  const params = new URLSearchParams({ item, server, account_id: accountId });
  const controller = new AbortController();
  const request = { controller };
  pending = request;
  const list = $('batch-list');
  list.setAttribute('aria-busy', 'true');
  message();
  request.timer = setTimeout(() => {
    if (pending === request && selection === row && !controller.signal.aborted) {
      list.classList.add('waiting');
    }
  }, 250);
  request.rows = api('/api/buys?' + params, 'GET', null, controller.signal).then(rows => {
    if (pending !== request || selection !== row) return;
    finishLoading(request);
    showBatches(rows);
    return rows;
  }).catch(error => {
    if (pending !== request || controller.signal.aborted) return;
    finishLoading(request);
    pending = null;
    message('批次读取失败，请重新选择这行库存。');
    if (collapsed) toast(error.message, true);
  });
  return request;
}

function finishLoading(request) {
  clearTimeout(request?.timer);
  $('batch-list').removeAttribute('aria-busy');
  $('batch-list').classList.remove('waiting');
}

export function selectBatches(row) {
  if (row && row === selection && pending) return;
  finishLoading(pending);
  pending?.controller.abort();
  pending = null;
  selection = row;
  $('batch-summary').hidden = !row;
  $('batch-total').hidden = !row;
  paginate('batch-list', [], renderCards, { reset: true });
  if (!row) {
    message('选择一行库存，查看剩余批次。');
    return;
  }
  message();
  const d = row.dataset;
  $('batch-name').innerHTML = itemLabel(d.item, d.account, d.server);
  $('batch-account').innerHTML = accountLabel(d.account);
  $('batch-server').textContent = d.server || '未指定区服';
  $('batch-qty').textContent = d.remain + ' 件';
  $('batch-price').textContent = fmt(d.price);
  $('batch-cost').textContent = fmt(d.cost);
  fitBatchMeta();
  $('batch-summary').scrollTop = 0;
  if (!collapsed) loadBatches();
}

function fitBatchMeta() {
  if (collapsed || !selection) return;
  const meta = document.querySelector('.batch-meta');
  meta.classList.remove('wide');
  // 账号、金额占不下一行时整组改为单列，区服和均价在两种模式下仍然左对齐。
  if ([...meta.querySelectorAll('dd')].some(node => node.offsetHeight > node.previousElementSibling.offsetHeight + 1)) {
    meta.classList.add('wide');
  }
}

// 双击打开当前账号的剩余批次。仅有一笔时，编辑按钮直接打开这笔买入。
export async function openSelectedBatches(editSingle = false) {
  const row = selection;
  if (!row || state.invSelected !== row) return;
  const request = loadBatches();
  const rows = await request.rows;
  if (!rows || pending !== request || row !== selection || !row.isConnected ||
      $('panel-inventory').classList.contains('hidden') || document.querySelector('dialog[open]')) return;
  if (!rows.length) return toast('库存已变化，请刷新库存。', true);
  if (editSingle && rows.length === 1) return openBuy(rows[0]);
  const d = row.dataset;
  openDetail(rows, [d.item, d.server || '未指定区服', accountText(d.account), '买入明细'].join(' · '));
}

function setCollapsed(value, manual = false) {
  collapsed = value;
  const drawer = document.querySelector('.batches');
  drawer.classList.toggle('manual', manual);
  drawer.classList.toggle('collapsed', value);
  // 收起时立即停止交互，视觉内容继续跟随抽屉滑出。
  $('batch-info').inert = value;
  const button = $('batch-toggle');
  button.setAttribute('aria-expanded', String(!value));
  button.title = value ? '展开买入明细' : '收起买入明细';
  button.setAttribute('aria-label', button.title);
  if (!collapsed && selection) {
    fitBatchMeta();
    loadBatches();
  }
}

export function bindBatches() {
  setCollapsed(!!loadSettings().batchesCollapsed);
  window.addEventListener('resize', fitBatchMeta);
  window.addEventListener('batchvisibility', e => {
    setCollapsed(e.detail);
    saveSettings({ ...loadSettings(), batchesCollapsed: e.detail });
  });
  $('batch-toggle').addEventListener('click', () => {
    setCollapsed(!collapsed, true);
    saveSettings({ ...loadSettings(), batchesCollapsed: collapsed });
    window.dispatchEvent(new Event('batchpreference'));
  });
}
