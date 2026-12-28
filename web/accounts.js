import { accountLabel, accountText } from './privacy.js';
import { $, META, state, esc, toast, invalid, openModal, closeModal, ask, showEmpty, setActions, api, refreshMetadata, refreshAfterWrite } from './common.js';
import { serverLabel } from './server-tags.js';
import { paginate } from './pagination.js';

// ---------- 账号管理 ----------
async function loadAccounts() {
  await defaultsSaved();
  await refreshMetadata('accounts');
  paginate('acc-table', META.accounts, renderAccounts);
}

let pendingDefault = Promise.resolve();
export const defaultsSaved = () => pendingDefault;

function starTitle(row) {
  if (row.onlyServer) return '唯一区服，已自动设为默认';
  return row.isDefault ? '当前默认区服' : '设为默认区服';
}

function defaultStar(row) {
  return `<button type="button" class="server-star" aria-pressed="${row.isDefault}"
      aria-label="${esc(row.server)} · 默认区服" title="${starTitle(row)}"
      aria-disabled="${row.isDefault}">
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M11.2 3.3Q12 1.8 12.8 3.3L15.35 8.45 21 9.3Q22.6 9.55 21.45 10.7L17.35 14.7 18.3 20.3Q18.55 21.85 17.1 21.1L12 18.42 6.9 21.1Q5.45 21.85 5.7 20.3L6.65 14.7 2.55 10.7Q1.4 9.55 3 9.3L8.65 8.45Z"/>
    </svg>
  </button>`;
}

function chooseDefault(row) {
  if (row.isDefault) return;
  const {id, account_id, server} = row;
  pendingDefault = pendingDefault.then(async () => {
    await api('/api/account-default', 'POST', {id, account_id, server});
    const group = new Map();
    for (const a of META.accounts) {
      if (a.account_id !== account_id) continue;
      a.isDefault = a.server === server;
      group.set(a.id, a);
    }
    for (const tr of document.querySelectorAll('#acc-table tbody tr[data-id]')) {
      const a = group.get(Number(tr.dataset.id));
      if (!a) continue;
      const star = tr.querySelector('.server-star');
      star.setAttribute('aria-pressed', a.isDefault);
      star.setAttribute('aria-disabled', a.isDefault);
      star.title = starTitle(a);
      star.classList.toggle('just-chosen', a.isDefault);
    }
  }).catch(error => toast(error.message, true));
}

function renderAccounts(rows) {
  const tbody = document.querySelector('#acc-table tbody');
  setActions(['btn-acc-edit', 'btn-acc-del'], false);
  tbody.innerHTML = rows.map((a) => `
    <tr data-id="${a.id}">
      <td>${accountLabel(a.account_id)}</td>
      <td>${esc(a.zone)}</td>
      <td><span class="account-server">${serverLabel(a.server)}${defaultStar(a)}</span></td>
      <td>${esc(a.role)}</td>
      <td>${esc(a.remark)}</td>
    </tr>`).join('');
  tbody.querySelectorAll('tr').forEach((tr, i) => tr.addEventListener('click', event => {
    if (event.target.closest('.server-star')) {
      chooseDefault(rows[i]);
      return;
    }
    tbody.querySelector('tr.selected')?.classList.remove('selected');
    tr.classList.add('selected');
    setActions(['btn-acc-edit', 'btn-acc-del'], true);
  }));
  if (!rows.length) showEmpty(tbody, '暂无账号。点击「新增账号」或导入账号表。');
}

// ---------- 区服联动 ----------
function fillZone(selectId, zones, selected) {
  const sel = $(selectId);
  sel.innerHTML = '<option value="">请选择大区</option>' +
    Object.keys(zones).map((z) => `<option value="${esc(z)}">${esc(z)}</option>`).join('');
  if (selected) sel.value = selected;
}
function zoneChanged(zoneId, serverId, selectedServer) {
  const z = $(zoneId).value;
  const servers = META.zones[z] || [];
  const s = $(serverId);
  s.innerHTML = '<option value="">请选择区服</option>' +
    servers.map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join('');
  if (selectedServer && servers.includes(selectedServer)) s.value = selectedServer;
}

// ---------- 账号 ----------
function openAccount(acc = null) {
  state.accEditId = acc ? acc.id : null;
  $('acc-title').textContent = acc ? '编辑账号' : '新增账号';
  $('btn-acc-save').textContent = acc ? '保存修改' : '保存账号';
  fillZone('acc-zone', META.zones);
  if (acc) {
    $('acc-id').value = acc.account_id;
    $('acc-role').value = acc.role;
    $('acc-remark').value = acc.remark;
    fillZone('acc-zone', META.zones, acc.zone);
    zoneChanged('acc-zone', 'acc-server', acc.server);
  } else {
    ['acc-id', 'acc-role', 'acc-remark'].forEach((id) => { $(id).value = ''; });
    zoneChanged('acc-zone', 'acc-server', '');
  }
  openModal('modal-account');
}

async function saveAccount() {
  const account_id = $('acc-id').value.trim();
  const zone = $('acc-zone').value;
  const server = $('acc-server').value;
  const role = $('acc-role').value.trim();

  if (!account_id) return invalid('acc-id', '请输入账号 ID。');
  if (!zone) return invalid('acc-zone', '请选择大区。');
  if (!server) return invalid('acc-server', '请选择区服。');
  if (!role) return invalid('acc-role', '请输入角色名。');

  const body = {
    account_id,
    zone,
    server,
    role,
    remark: $('acc-remark').value,
  };
  try {
    if (state.accEditId) await api('/api/accounts/' + state.accEditId, 'PUT', body);
    else await api('/api/accounts', 'POST', body);
    closeModal('modal-account');
    await refreshAfterWrite();
  } catch (e) { toast(e.message, true); }
}

async function delAccount() {
  const tr = document.querySelector('#acc-table tbody tr.selected');
  if (!tr) return toast('请先选择一行', true);
  const record = META.accounts.find(a => a.id === Number(tr.dataset.id));
  if (!record) return toast('记录已更新，请刷新后重试。', true);
  if (!await ask('删除这个账号？', `${accountText(record.account_id)} · ${record.server} · ${record.role}\n买入记录会保留，但不再关联此账号。`, '删除账号')) return;
  try {
    await api('/api/accounts/' + tr.dataset.id, 'DELETE');
    await refreshAfterWrite();
  } catch (e) { toast(e.message, true); }
}

async function editAccount() {
  const tr = document.querySelector('#acc-table tbody tr.selected');
  if (!tr) return toast('请先选择一行', true);
  const acc = META.accounts.find((a) => a.id === Number(tr.dataset.id));
  if (acc) openAccount(acc);
}

export { loadAccounts, openAccount, editAccount, delAccount, saveAccount, zoneChanged };
