import { accountLabel, accountText, markAccountQuery } from './privacy.js';
import { $, state, esc, fmt, toast, showEmpty, setActions, loadSettings, api } from './common.js';
import { serverLabel } from './server-tags.js';
import { paginate } from './pagination.js';
import { itemLabel, prepareArt } from './art.js';
import { openSelectedBatches, selectBatches } from './batches.js';

// ---------- 库存管理 ----------
const INV_SORT_COLS = {
  item: { th: 'inv-th-item', label: '道具名称' },
  server: { th: 'inv-th-server', label: '区服' },
  account: { th: 'inv-th-account', label: '账号' },
  price: { th: 'inv-th-price', label: '单价' },
  cost: { th: 'inv-th-cost', label: '总价' },
  qty: { th: 'inv-th-qty', label: '库存数量' },
  remark: { th: 'inv-th-remark', label: '备注' },
};

function updateInvSortUI() {
  const sort = loadSettings().sort || {};
  const key = sort.key || '';
  const dir = sort.dir || '';
  Object.entries(INV_SORT_COLS).forEach(([k, c]) => {
    const th = $(c.th);
    const active = key === k && !!dir;
    th.classList.toggle('sorted', active);
    if (active) th.setAttribute('aria-sort', dir === 'asc' ? 'ascending' : 'descending');
    else th.removeAttribute('aria-sort');
  });
}

const zhCollator = new Intl.Collator('zh', { numeric: true });

function applyInvSort(matched) {
  const sort = loadSettings().sort || {};
  const key = sort.key || '';
  const dir = sort.dir === 'desc' ? -1 : 1;
  if (!key) return;
  if (key === 'qty') {
    matched.sort((a, b) => dir * (a.remain - b.remain));
  } else if (key === 'price') {
    // 单价：数字升降序
    matched.sort((a, b) => dir * ((Number(a.price) || 0) - (Number(b.price) || 0)));
  } else if (key === 'cost') {
    // 总价：数字升降序
    matched.sort((a, b) => dir * ((Number(a.remain_cost) || 0) - (Number(b.remain_cost) || 0)));
  } else if (key === 'item') {
    // 名称排序：拼音序（相似名称自然相邻，一套放一起）
    matched.sort((a, b) => dir * zhCollator.compare(a.item, b.item));
  } else if (key === 'account') {
    // 账号排序：账号拼音序，同账号连续（内部按名称）
    matched.sort((a, b) => dir * (zhCollator.compare(a.account || '', b.account || '')
      || zhCollator.compare(a.item, b.item)));
  } else if (key === 'server') {
    // 区服排序：区服拼音序，同区服连续（内部按名称）
    matched.sort((a, b) => dir * (zhCollator.compare(a.label || '', b.label || '')
      || zhCollator.compare(a.item, b.item)));
  } else if (key === 'remark') {
    // 备注：拼音序
    matched.sort((a, b) => dir * zhCollator.compare(a.remark || '', b.remark || ''));
  }
}

let inventoryRows = [];
async function loadInventory() {
  [inventoryRows] = await Promise.all([api('/api/inventory?group=all'), prepareArt()]);
}

function renderInventory(restore = false) {
  const kw = $('inv-search').value.trim().toLowerCase();
  markAccountQuery($('inv-search'),kw,inventoryRows);
  const accFlt = $('inv-account').value;
  const srvFlt = $('inv-server').value;
  // 始终取 道具+服务器+账号 全粒度，分类只做筛选
  const matched = inventoryRows.filter((r) => {
    if (accFlt && r.account !== accFlt) return false;
    if (srvFlt && r.label !== srvFlt) return false;
    if (kw && !r.item.toLowerCase().includes(kw)
        && !(r.label || '').toLowerCase().includes(kw)
        && !(r.account || '').toLowerCase().includes(kw)) return false;
    return true;
  });
  // 多列排序（记忆方向）
  applyInvSort(matched);
  updateInvSortUI();
  const key = JSON.stringify([kw, accFlt, srvFlt, loadSettings().sort]);
  let selected = restore === true ? state.invSelected?.dataset : null;
  paginate('inv-table', matched, rows => {
    renderRows(rows, kw || accFlt || srvFlt, selected);
    selected = null;
  }, { key });
}

function renderRows(matched, filtered, selected) {
  const tbody = document.querySelector('#inv-table tbody');
  tbody.innerHTML = '';
  setActions(['btn-sell', 'btn-inv-edit'], false);
  if (!matched.length) showEmpty(tbody, filtered
    ? '没有符合条件的库存。请更换关键词或清除筛选。'
    : '暂无库存。点击「买入」记一笔，或从表格导入库存。');
  state.invSelected = null;
  selectBatches(null);
  let restore = null;
  const fragment = document.createDocumentFragment();
  matched.forEach((r) => {
    const server = r.label || '';
    const account = r.account || '';
    const tr = document.createElement('tr');
    tr.dataset.item = r.item;
    tr.dataset.server = server;
    tr.dataset.account = account;
    tr.dataset.accountId = JSON.stringify(r.account_id);
    tr.dataset.remain = r.remain;
    tr.dataset.price = r.price;
    tr.dataset.cost = r.remain_cost;
    if (selected && selected.item === r.item && selected.server === server &&
        selected.accountId === tr.dataset.accountId && selected.account === account) restore = tr;
    tr.innerHTML = `
      <td class="wrap-value">${itemLabel(r.item, account, server)}</td>
      <td>${serverLabel(server)}</td>
      <td class="wrap-value">${accountLabel(account)}</td>
      <td class="num">${fmt(r.price)}</td>
      <td class="num">${fmt(r.remain_cost)}</td>
      <td class="num">${fmtq(r.remain)}</td>
      <td class="wrap-value">${esc(r.remark || '')}</td>`;
    tr.addEventListener('click', () => {
      tbody.querySelector('tr.selected')?.classList.remove('selected');
      tr.classList.add('selected');
      state.invSelected = tr;
      selectBatches(tr);
      setActions(['btn-sell'], r.remain > 0 && !!server);
      setActions(['btn-inv-edit'], true);
    });
    tr.addEventListener('dblclick', () => openSelectedBatches().catch(e => toast(e.message, true)));
    fragment.appendChild(tr);
  });
  tbody.appendChild(fragment);
  restore?.click();
}

function fmtq(n) { return Number(n) || 0; }

function populateInvFilters() {
  // 只从同一份现货快照生成联动选项。某个组合售罄后，清除失效的选择。
  const values = (rows, key) => [...new Set(rows.map(r => r[key]).filter(Boolean))].sort(zhCollator.compare);
  const server = $('inv-server').value;
  const curSrv = inventoryRows.some(r => r.label === server) ? server : '';
  const accs = values(inventoryRows.filter(r => !curSrv || r.label === curSrv), 'account');
  const curAcc = accs.includes($('inv-account').value) ? $('inv-account').value : '';
  const srvs = values(inventoryRows.filter(r => !curAcc || r.account === curAcc), 'label');
  $('inv-account').innerHTML = '<option value="">全部账号</option>' +
    accs.map((v) => `<option value="${esc(v)}">${esc(accountText(v))}</option>`).join('');
  $('inv-account').value = accs.includes(curAcc) ? curAcc : '';
  $('inv-server').innerHTML = '<option value="">全部区服</option>' +
    srvs.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  $('inv-server').value = srvs.includes(curSrv) ? curSrv : '';
}

export { INV_SORT_COLS, loadInventory, renderInventory, populateInvFilters };
