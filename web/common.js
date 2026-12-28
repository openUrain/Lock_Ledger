// 游戏记账 - 前端交互
const $ = (id) => document.getElementById(id);

let META = null;
async function refreshMetadata(view = 'inventory') {
  const data = await api('/api/meta?view=' + view);
  META = { ...META, ...data };
  const warnings = data.dateWarnings;
  const button = $('date-warnings');
  if (button && warnings) {
    button.hidden = !warnings.length;
    button.textContent = warnings.length + ' 条历史日期异常';
    button.onclick = () => ask('历史交易日期异常，已保留原记录', warnings.map(
      r => r.kind + ' #' + r.id + '　' + r.item + ' × ' + r.qty + '　' + r.day + '　影响' + r.impact
    ).join('\n'), '知道了');
  }
}
const state = {
  invSelected: null,
  sellTarget: null,
  detailRows: [],
  detailSelected: null,
  accEditId: null,
  buyEditId: null,
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}
const numberFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function fmt(n) {
  return numberFormat.format(Number(n) || 0);
}
const unitFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 15 });
function fmtUnit(n) {
  return unitFormat.format(Number(n) || 0);
}
// 盈亏显示：盈利带正号，亏损带负号
function fmtProfit(n) {
  const v = Number(n) || 0;
  return (v > 0 ? '+' : '') + fmt(v);
}
function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
function toast(msg, isErr = false) {
  const t = $('toast');
  (document.querySelector('dialog[open]:has(:focus)') || document.querySelector('dialog[open]') || document.body).append(t);
  t.textContent = msg;
  t.className = 'toast' + (isErr ? ' error' : '');
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.add('hidden'), isErr ? 6500 : 2600);
}

function clearError(input) {
  input.removeAttribute('aria-invalid');
  input.removeAttribute('aria-describedby');
  $(input.id + '-error')?.remove();
}

function invalid(id, message) {
  const input = $(id);
  clearError(input);
  const help = document.createElement('span');
  help.className = 'field-error';
  help.id = id + '-error';
  help.textContent = message;
  input.closest('label').append(help);
  input.setAttribute('aria-invalid', 'true');
  input.setAttribute('aria-describedby', help.id);
  input.focus();
}

function openModal(id) {
  const dialog = $(id);
  if (dialog.open) return;
  dialog.querySelectorAll('[aria-invalid]').forEach(clearError);
  $('toast').classList.add('hidden');
  dialog.showModal();
  dialog.querySelector('.modal-body').scrollTop = 0;
  dialog.querySelector('.form input:enabled')?.focus();
}

function closeModal(id) {
  const dialog = $(id);
  if (!dialog.open) return;
  dialog.close();
  if (dialog.contains($('toast'))) document.body.append($('toast'));
}

function ask(title, message, action) {
  const dialog = $('modal-confirm');
  $('confirm-title').textContent = title;
  $('confirm-message').textContent = message;
  $('confirm-action').textContent = action;
  dialog.returnValue = '';
  openModal(dialog.id);
  return new Promise(resolve => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), { once: true });
  });
}

function showEmpty(tbody, message) {
  const cell = tbody.insertRow().insertCell();
  cell.colSpan = tbody.closest('table').tHead.rows[0].cells.length;
  cell.className = 'empty';
  cell.textContent = message;
}

function setActions(ids, enabled) {
  ids.forEach(id => { $(id).disabled = !enabled; });
}

// 单次写入完成前禁止重复提交，关闭确认框仍可取消操作。
function bindAction(id, handler) {
  const button = $(id);
  button.addEventListener('click', async () => {
    if (button.disabled) return;
    const lock = button.closest('dialog, .panel');
    if (lock.hasAttribute('aria-busy')) return;
    lock.setAttribute('aria-busy', 'true');
    button.setAttribute('aria-busy', 'true');
    try {
      await handler();
    } catch (e) {
      toast(e.message, true);
    } finally {
      lock.removeAttribute('aria-busy');
      button.removeAttribute('aria-busy');
    }
  });
}

const SETTINGS_KEY = 'ledger_settings';
let cachedSettings;

function loadSettings() {
  if (cachedSettings) return { ...cachedSettings };
  let s;
  try {
    s = JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}');
    if (!s || typeof s !== 'object' || Array.isArray(s)) s = {};
    if (!s.theme) s.theme = localStorage.getItem('theme');
  } catch { s = {}; }
  if (s.theme !== 'light' && s.theme !== 'dark') s.theme = 'light';
  // 迁移旧版排序结构 {sort:{qty}} → {sort:{key,dir}}
  if (s.sort && s.sort.qty && !s.sort.key) {
    s.sort = { key: 'qty', dir: s.sort.qty };
  }
  return s;
}

function saveSettings(s) {
  cachedSettings = { ...s };
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
    localStorage.setItem('theme', s.theme);
  } catch { /* 浏览器缓存不可用时，桌面偏好仍由窗口接口保存。 */ }
}

function applyTheme(t, appearance) {
  document.body.classList.toggle('light', t === 'light');
  document.querySelectorAll('[data-theme]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.theme === t));
  });
  if (location.pathname !== '/settings.html') saveSettings({ ...loadSettings(), theme: t, appearance });
}

async function api(path, method = 'GET', body = null, signal) {
  const opt = { method, headers: {}, signal };
  if (body !== null) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  let r;
  try { r = await fetch(path, opt); }
  catch (error) {
    if (signal?.aborted) throw error;
    throw new Error(method === 'GET' ? '无法连接本地账本，请检查程序是否正在运行。'
      : '连接中断，操作结果未知。请先刷新核对记录，再决定是否重试。');
  }
  const data = await r.json().catch(() => { throw new Error('未收到有效结果，请刷新核对记录。'); });
  if (!r.ok) throw new Error(data.error || '请求失败');
  if (data.undo) window.dispatchEvent(new CustomEvent('ledgerchange', {
    detail: { ...data.undo, art: path === '/api/art/choose', tags: path === '/api/server-tags' },
  }));
  return data;
}

let refreshVisible;
function onRefresh(handler) {
  refreshVisible = handler;
}

let refreshing = Promise.resolve();
function refreshAfterWrite() {
  // 快速撤销时，避免上一次刷新晚到、重新盖过刚恢复的记录。
  refreshing = refreshing.then(refreshVisible).catch(() => toast('操作已完成，但显示的数据可能已过期。请刷新核对，无需重复提交。', true));
  return refreshing;
}

export { $, META, state, esc, fmt, fmtUnit, fmtProfit, today, toast, clearError, invalid, openModal, closeModal, ask, showEmpty, setActions, bindAction, loadSettings, saveSettings, applyTheme, api, refreshMetadata, refreshAfterWrite, onRefresh };
