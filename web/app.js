import { bindPrivacy } from './privacy.js';
import { loadColumns } from './columns.js';
import { bindInsights, pages } from './insights.js';
import { applyDisplay } from './appearance.js';
import { $, state, toast, clearError, closeModal, setActions, bindAction, loadSettings, saveSettings, refreshMetadata, refreshAfterWrite, onRefresh } from './common.js';
import { bindUndo } from './undo.js';
import { bindContextMenus } from './context-menus.js';
import { reloadTags } from './server-tags.js';
import { WindowControls } from './window.js';
import { bindPickers } from './pickers.js';
import { bindArtPicker } from './art-picker.js';
import { bindBatches, selectBatches, openSelectedBatches } from './batches.js';
import { download, bindImportMenu, closeMenus } from './transfer.js';
import { defaultsSaved, loadAccounts, openAccount, editAccount, delAccount, saveAccount, zoneChanged } from './accounts.js';
import { INV_SORT_COLS, loadInventory, renderInventory, populateInvFilters } from './inventory.js';
import { openBuy, buyTotal, saveBuy, editBuyFromDetail, deleteBuy, updateBuyZoneServer, updateBuyServerList } from './purchases.js';
import { loadSales, renderSales, delSale, openSell, saveSell, sellTotal } from './sales.js';
import { fitOverview, loadOverview, loadStats } from './reports.js';

const loaders = { ...pages, stats: loadStats, transactions: loadSales, accounts: loadAccounts };
async function showView(name, restore = false) {
  const panel = $('panel-' + name);
  panel.inert = true;
  panel.setAttribute('aria-busy', 'true');
  try {
    if (name === 'inventory') {
      await Promise.all([defaultsSaved().then(() => refreshMetadata()), loadInventory()]);
      populateInvFilters();
      renderInventory(restore);
    } else {
      await loaders[name]();
    }
  } finally {
    panel.inert = false;
    panel.removeAttribute('aria-busy');
  }
}

// ---------- 事件绑定 ----------
function bindEvents() {
  $('import-confirm').addEventListener('click', () => $('modal-import').close('yes'));
  $('confirm-action').addEventListener('click', () => $('modal-confirm').close('yes'));
  document.querySelectorAll('.form input, .form select').forEach(input => {
    input.addEventListener('input', () => clearError(input));
  });
  document.querySelectorAll('dialog').forEach(dialog => {
    dialog.addEventListener('cancel', e => {
      if (dialog.hasAttribute('aria-busy')) e.preventDefault();
    });
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const trigger = document.querySelector('.menu-trigger[aria-expanded="true"]');
    if (trigger) { e.preventDefault(); closeMenus(); trigger.focus(); }
  });
  document.addEventListener('focusin', e => {
    if (!e.target.closest('.menu-wrap')) closeMenus();
  });
  document.querySelectorAll('.table.clickable tbody, #stats-table tbody').forEach(tbody => {
    if (!tbody.closest('#stats-table')) {
      tbody.tabIndex = 0;
      tbody.setAttribute('aria-label', '上下键选择记录');
    }
    tbody.addEventListener('keydown', e => {
      if (tbody.closest('#stats-table:not(.by-server)')) return;
      if (e.target.closest('button')) return;
      const row = tbody.querySelector('tr.selected');
      if (e.key === 'Enter' && row && tbody.closest('#inv-table')) {
        row.dispatchEvent(new MouseEvent('dblclick'));
        return;
      }
      if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return;
      e.preventDefault();
      const next = row ? (e.key === 'ArrowDown' ? row.nextElementSibling : row.previousElementSibling) : tbody.rows[0];
      if (next) {
        next.click();
        next.scrollIntoView({ block: 'nearest' });
      }
    });
  });
  document.querySelector('.tab.active').setAttribute('aria-current', 'page');
  document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => {
    document.querySelectorAll('.tab').forEach((x) => x.classList.remove('active'));
    document.querySelector('.tab[aria-current]')?.removeAttribute('aria-current');
    t.classList.add('active');
    t.setAttribute('aria-current', 'page');
    const name = t.dataset.tab;
    if (name !== 'inventory') selectBatches(null);
    document.querySelectorAll('.panel').forEach((p) => p.classList.add('hidden'));
    $('panel-' + name).classList.remove('hidden');
    showView(name).catch(e => toast(e.message, true));
  }));

  document.querySelectorAll('[data-close]').forEach((el) =>
    el.addEventListener('click', () => {
      if (!$(el.dataset.close).hasAttribute('aria-busy')) closeModal(el.dataset.close);
    }));

  $('stats-group').addEventListener('change', () => loadStats().catch(e => toast(e.message, true)));

  $('inv-search').addEventListener('input', renderInventory);
  $('inv-account').addEventListener('change', () => { populateInvFilters(); renderInventory(); });
  $('inv-server').addEventListener('change', () => { populateInvFilters(); renderInventory(); });
  Object.keys(INV_SORT_COLS).forEach((key) => {
    const th = $(INV_SORT_COLS[key].th);
    const button = document.createElement('button');
    button.textContent = INV_SORT_COLS[key].label;
    th.replaceChildren(button);
    th.addEventListener('click', () => {
      const s = loadSettings();
      const cur = (s.sort && s.sort.key === key) ? s.sort.dir : '';
      const next = cur === 'asc' ? 'desc' : cur === 'desc' ? '' : 'asc'; // 升→降→不排
      s.sort = next ? { key, dir: next } : {};
      saveSettings(s);
      renderInventory();
    });
  });
  bindAction('btn-inv-refresh', () => showView('inventory', true));
  $('btn-buy').addEventListener('click', () => {
    const tr = state.invSelected;
    if (tr) {
      // 选中条目：自动带入 名称/价格/账号/区服
      openBuy(null, {
        item: tr.dataset.item,
        price: tr.dataset.price,
        account_id: tr.dataset.account,
        server: tr.dataset.server,
      });
    } else {
      openBuy(null); // 未选中：界面不变（空白新增）
    }
  });
  $('btn-sell').addEventListener('click', openSell);
  bindAction('btn-inv-edit', async () => {
    const tr = state.invSelected;
    if (!tr) return toast('请先选择要编辑的库存行', true);
    await openSelectedBatches(true);
  });
  bindImportMenu('btn-inv-import', 'inv-import-menu', 'inv-file', '/api/inventory/import', refreshAfterWrite);
  bindAction('btn-inv-export', () => download('/api/inventory/export', 'inventory.csv'));

  bindAction('btn-tx-refresh', loadSales);
  $('tx-search').addEventListener('input', renderSales);
  bindAction('btn-tx-del', delSale);

  $('btn-acc-add').addEventListener('click', () => openAccount(null));
  $('btn-acc-edit').addEventListener('click', editAccount);
  bindAction('btn-acc-del', delAccount);
  bindImportMenu('btn-acc-import', 'acc-import-menu', 'acc-file', '/api/accounts/import', refreshAfterWrite);
  bindAction('btn-acc-export', () => download('/api/accounts/export', 'accounts.csv'));

  bindAction('btn-buy-save', saveBuy);
  bindAction('btn-buy-del', () => deleteBuy(state.buyEditData));
  bindAction('btn-sell-save', saveSell);
  bindAction('btn-acc-save', saveAccount);

  $('btn-detail-edit').addEventListener('click', editBuyFromDetail);
  bindAction('btn-detail-del', () => deleteBuy(state.detailRows.find(b => b.id === state.detailSelected)));

  ['buy-price', 'buy-qty'].forEach((id) => $(id).addEventListener('input', buyTotal));
  ['sell-price', 'sell-qty', 'sell-date'].forEach((id) => $(id).addEventListener('input', sellTotal));
  $('sell-tax').addEventListener('change', sellTotal);

  $('buy-account').addEventListener('change', () => updateBuyZoneServer(''));
  $('buy-zone').addEventListener('change', () => updateBuyServerList(''));
  $('acc-zone').addEventListener('change', () => zoneChanged('acc-zone', 'acc-server'));


  document.addEventListener('click', closeMenus);
}

async function init() {
  const settings = loadSettings();
  window.addEventListener('fontschanged', fitOverview);
  applyDisplay({ light: (document.body.dataset.startTheme || settings.theme) === 'light', appearance: settings.appearance });
  bindPrivacy();
  bindPickers();
  bindArtPicker();
  bindBatches();
  WindowControls.connect();
  await loadColumns();
  await Promise.all([loadStats(), reloadTags().catch(() => toast('区服标签读取失败，请刷新页面。', true))]);
  onRefresh(async () => {
    const name = document.querySelector('.tab.active').dataset.tab;
    if (name === 'stats') await loadStats();
    else await Promise.all([loadOverview(), showView(name, true)]);
  });
  bindInsights();
  bindEvents();
  bindUndo();
  bindContextMenus();
  setActions(['btn-inv-edit', 'btn-sell', 'btn-acc-edit', 'btn-acc-del', 'btn-tx-del'], false);
  window.addEventListener('resize', closeMenus);
  document.addEventListener('scroll', event => {
    if (event.target === document || event.target.matches('main, .panel, .inventory-sheet')) closeMenus();
  }, true);
  window.addEventListener('resize', fitOverview);
  if (document.documentElement.dataset.previewTab === 'accounts') {
    document.querySelector('[data-tab="accounts"]').click();
  }
  document.documentElement.dataset.ready = 'true';
}

init().catch((e) => toast('初始化失败：' + e.message, true));
