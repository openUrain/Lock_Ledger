import { accountText } from './privacy.js';
import { $, META, state, esc, fmt, fmtUnit, today, toast, invalid, openModal, closeModal, ask, showEmpty, setActions, api, refreshAfterWrite } from './common.js';
import { paginate } from './pagination.js';
import { itemLabel } from './art.js';

// ---------- 买入 ----------
function fillAccountSelect(selectedAccountId) {
  const seen = new Set(META.accounts.map(a => a.account_id));
  $('buy-account').innerHTML = '<option value="">请选择账号</option>' +
    Array.from(seen).map((k) => `<option value="${esc(k)}">${esc(accountText(k))}</option>`).join('');
  if (selectedAccountId) $('buy-account').value = selectedAccountId;
}

function accountServers(accountId) {
  if (!accountId) return [];
  const servers = new Set();
  META.accounts.forEach((a) => {
    if (a.account_id === accountId && a.server) servers.add(a.server);
  });
  return Array.from(servers);
}

function updateBuyZoneServer(selectedServer = '') {
  const accountId = $('buy-account').value;
  // 已选库存、历史批次明确指定的区服优先。手动改大区时只刷新候选区服。
  if (!selectedServer && accountId) {
    selectedServer = META.accounts.find(a => a.account_id === accountId && a.isDefault)?.server || '';
  }
  const servers = accountServers(accountId);
  const zones = new Set();
  servers.forEach((s) => {
    const z = db_zone_of(s);
    if (z) zones.add(z);
  });
  const zoneArr = Array.from(zones);
  $('buy-zone').innerHTML = '<option value="">请选择大区</option>' +
    zoneArr.map((z) => `<option value="${esc(z)}">${esc(z)}</option>`).join('');
  if (!selectedServer && zoneArr.length === 1) $('buy-zone').value = zoneArr[0];
  if (selectedServer) {
    const z = db_zone_of(selectedServer);
    if (z && zoneArr.includes(z)) $('buy-zone').value = z;
  }
  updateBuyServerList(selectedServer);
}

function updateBuyServerList(selectedServer = '') {
  const zone = $('buy-zone').value;
  const accountId = $('buy-account').value;
  const servers = accountServers(accountId);
  const filtered = servers.filter((s) => db_zone_of(s) === zone);
  $('buy-server').innerHTML = '<option value="">请选择区服</option>' +
    filtered.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join('');
  if (!selectedServer && filtered.length === 1) $('buy-server').value = filtered[0];
  if (selectedServer && filtered.includes(selectedServer)) $('buy-server').value = selectedServer;
}

function openBuy(buy = null, prefill = null) {
  $('buy-date').max = today();
  state.buyEditId = buy ? buy.id : null;
  state.buyEditData = buy || null;
  const sold = Number(buy?.sold_qty || 0);
  $('btn-buy-del').style.display = buy && !sold ? '' : 'none';
  for (const id of ['buy-item', 'buy-account', 'buy-zone', 'buy-server']) $(id).disabled = sold > 0;
  $('buy-locked').hidden = !sold;
  $('buy-locked').textContent = `已售 ${sold} 件。单价影响历史盈亏，日期影响后续卖出顺序。`;
  $('buy-title').textContent = buy ? '编辑买入' : '新增买入';
  $('btn-buy-save').textContent = buy ? '保存修改' : '保存买入';
  if (buy) {
    $('buy-item').value = buy.item;
    $('buy-price').value = buy.price;
    $('buy-qty').value = buy.qty;
    $('buy-date').value = buy.buy_date;
    $('buy-remark').value = buy.remark;
    const buyAcc = META.accounts.find((a) => a.id === buy.account_id);
    fillAccountSelect(buyAcc ? buyAcc.account_id : '');
    updateBuyZoneServer(buy.server);
    if (!buyAcc && buy.server) {
      $('buy-account').options[0].textContent = '未关联账号';
      $('buy-zone').innerHTML = `<option>${esc(db_zone_of(buy.server) || '未指定')}</option>`;
      $('buy-server').innerHTML = `<option>${esc(buy.server)}</option>`;
    }
  } else if (prefill) {
    // 预填：从选中的库存行带入 名称/价格/账号/区服
    ['buy-item', 'buy-price', 'buy-remark'].forEach((id) => { $(id).value = ''; });
    $('buy-qty').value = 1;
    $('buy-date').value = today();
    $('buy-item').value = prefill.item || '';
    $('buy-price').value = (prefill.price === undefined || prefill.price === null) ? '' : prefill.price;
    const acc = META.accounts.find((a) => a.account_id === prefill.account_id && a.server === prefill.server)
      || META.accounts.find((a) => a.account_id === prefill.account_id);
    fillAccountSelect(acc ? acc.account_id : '');
    updateBuyZoneServer(prefill.server || '');
  } else {
    ['buy-item', 'buy-price', 'buy-remark'].forEach((id) => { $(id).value = ''; });
    $('buy-qty').value = 1;
    $('buy-date').value = today();
    fillAccountSelect(null);
    updateBuyZoneServer('');
  }
  buyTotal();
  openModal('modal-buy');
}

function db_zone_of(server) {
  for (const [z, ss] of Object.entries(META.zones)) if (ss.includes(server)) return z;
  return '';
}

function buyTotal() {
  const p = Number($('buy-price').value) || 0;
  const q = Number($('buy-qty').value) || 0;
  $('buy-total').innerHTML = `<span>买入总价</span>${fmt(p * q)}`;
}

async function saveBuy() {
  const item = $('buy-item').value.trim();
  const priceStr = $('buy-price').value;
  const qtyStr = $('buy-qty').value;
  const price = Number(priceStr);
  const qty = Number(qtyStr);
  const server = $('buy-server').value;
  const account_id_str = $('buy-account').value;
  const buy_date = $('buy-date').value;

  if (!item) return invalid('buy-item', '请输入道具名。');
  if (!priceStr || !Number.isFinite(price) || price < 0) return invalid('buy-price', '请输入单价，最低为 0。');
  if (!qtyStr || !Number.isSafeInteger(qty) || qty <= 0) return invalid('buy-qty', '买入数量须为大于 0 的整数。');
  const sold = state.buyEditData?.sold_qty || 0;
  if (qty < sold) return invalid('buy-qty', `本批已卖出 ${sold} 件，买入数量不能少于 ${sold}。`);
  const old = state.buyEditData;
  const unassigned = old && old.account_id === null && !account_id_str;
  if (!account_id_str && !unassigned) return invalid('buy-account', META.accounts.length ? '请选择账号。' : '请先到「账号管理」新增账号。');
  if (!$('buy-zone').value) return invalid('buy-zone', '请选择大区。');
  if (!server) return invalid('buy-server', '请选择区服。');
  if (!buy_date) return invalid('buy-date', '请选择买入日期。');

  // 账号下拉存的是 account_id 字符串，保存时映射到匹配区服的 accounts.id
  const candidates = META.accounts.filter(a => a.account_id === account_id_str && a.server === server);
  const match = candidates.find(a => a.id === old?.account_id) || (candidates.length === 1 && candidates[0]);
  if (!unassigned && !match) return invalid('buy-account', '账号与区服无法唯一匹配，请核对账号。');
  const account_id = unassigned ? null : match.id;

  const body = {
    item,
    price,
    qty,
    server,
    account_id,
    buy_date,
    remark: $('buy-remark').value,
  };
  try {
    if (state.buyEditId) await api('/api/buys/' + state.buyEditId, 'PUT', body);
    else await api('/api/buys', 'POST', body);
    closeModal('modal-buy');
    closeModal('modal-detail');
    await refreshAfterWrite();
  } catch (e) { toast(e.message, true); }
}

// ---------- 买入明细 ----------
function openDetail(rows, title) {
  state.detailRows = rows;
  state.detailSelected = null;
  const first = rows[0];
  $('detail-title').innerHTML = first ? itemLabel(first.item, first.acc_id, first.server, null, title) : esc(title);
  paginate('detail-table', rows, renderDetail, { reset: true });
  openModal('modal-detail');
}

function renderDetail(rows) {
  state.detailSelected = null;
  const tbody = document.querySelector('#detail-table tbody');
  setActions(['btn-detail-edit', 'btn-detail-del'], false);
  tbody.innerHTML = rows.map((b) => {
    const acc = (b.acc_id ? accountText(b.acc_id) : '') + (b.acc_server ? ` @${b.acc_server}` : '');
    return `<tr data-id="${b.id}">
      <td>${b.id}</td><td class="num">${fmtUnit(b.price)}</td><td class="num">${b.qty}</td>
      <td class="num">${b.sold_qty}</td><td class="num">${b.qty - b.sold_qty}</td>
      <td>${esc(b.buy_date)}</td><td>${esc(acc)}</td><td>${esc(b.remark)}</td>
    </tr>`;
  }).join('');
  tbody.querySelectorAll('tr').forEach((tr) => tr.addEventListener('click', () => {
    tbody.querySelector('tr.selected')?.classList.remove('selected');
    tr.classList.add('selected');
    setActions(['btn-detail-edit'], true);
    setActions(['btn-detail-del'], rows.find(b => b.id === Number(tr.dataset.id)).sold_qty === 0);
    state.detailSelected = Number(tr.dataset.id);
  }));
  if (!rows.length) showEmpty(tbody, '未找到买入记录，请刷新库存。');
}

async function editBuyFromDetail() {
  if (!state.detailSelected) return toast('请先选择一行', true);
  const buy = state.detailRows.find((b) => b.id === state.detailSelected);
  if (buy) openBuy(buy);
}

async function deleteBuy(buy) {
  if (!buy) return;
  if (buy.sold_qty > 0) return toast('这笔买入已有卖出记录，请先在「交易流水」中核对并删除对应卖出。', true);
  if (!await ask('删除这笔买入？',
    `${buy.item} · ${buy.server} · ${accountText(buy.acc_id)}\n将移除 ${buy.qty} 件库存，买入总额减少 ${fmt(buy.price * buy.qty)}。`, '删除买入')) return;
  await api('/api/buys/' + buy.id, 'DELETE');
  closeModal('modal-buy');
  closeModal('modal-detail');
  await refreshAfterWrite();
}

export { openBuy, openDetail, buyTotal, saveBuy, editBuyFromDetail, deleteBuy, updateBuyZoneServer, updateBuyServerList };
