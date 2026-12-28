import { accountLabel, accountText, markAccountQuery } from './privacy.js';
import { ranked, bindRanking, rankKey } from './ranking.js';
import { profitClass } from './appearance.js';
import { $, state, esc, fmt, fmtUnit, fmtProfit, today, toast, invalid, openModal, closeModal, ask, showEmpty, setActions, api, refreshAfterWrite } from './common.js';
import { serverLabel } from './server-tags.js';
import { paginate } from './pagination.js';
import { itemLabel, prepareArt } from './art.js';

// ---------- 交易流水 ----------
let salesRows = [];
async function loadSales() {
  [salesRows] = await Promise.all([api('/api/sales'), prepareArt()]);
  renderSales();
}

function renderSales() {
  const rows = salesRows;
  const kw = $('tx-search').value.trim().toLowerCase();
  markAccountQuery($('tx-search'),kw,rows);
  const filtered = kw ? rows.filter((s) =>
    (s.item || '').toLowerCase().includes(kw)
    || (s.server || '').toLowerCase().includes(kw)
    || (s.account || '').toLowerCase().includes(kw)
    || (s.remark || '').toLowerCase().includes(kw)
    || (s.trade_day || s.sale_date || '').toLowerCase().includes(kw)
  ) : rows;
  paginate('tx-table', ranked('tx-table',filtered,r => r.profit), page => renderTransactions(page, kw), {key:JSON.stringify([kw,rankKey('tx-table')])});
}

function renderTransactions(filtered, kw) {
  const tbody = document.querySelector('#tx-table tbody');
  setActions(['btn-tx-del'], false);
  tbody.innerHTML = filtered.map((s) => {
    const netPrice = s.qty ? s.net / s.qty : 0;
    const profit = s.profit;
    return `<tr data-id="${s.id}">
      <td title="录入时间 ${esc(s.sale_time || '未知')}">${esc(s.trade_day || s.sale_date || '—')}</td>
      <td>${itemLabel(s.item, s.account, s.server)}</td>
      <td>${serverLabel(s.server)}<span class="tx-account">${accountLabel(s.account)}</span></td>
      <td class="num">${fmtUnit(s.buy_price)}</td>
      <td class="num">${fmt(netPrice)}</td>
      <td class="num">${s.qty}</td>
      <td class="num">${s.tax_rate ? `<span class="tax-badge" title="按本条成交总额的 5% 计算">${fmt(s.fee)}</span>` : '—'}</td>
      <td class="num ${profitClass(profit)}">${fmtProfit(profit)}</td>
      <td class="num">${s.remain_after}</td>
      <td>${esc(s.remark)}</td>
    </tr>`;
  }).join('');
  tbody.querySelectorAll('tr').forEach((tr) => tr.addEventListener('click', () => {
    tbody.querySelector('tr.selected')?.classList.remove('selected');
    tr.classList.add('selected');
    setActions(['btn-tx-del'], true);
  }));
  if (!filtered.length) showEmpty(tbody, kw ? '没有匹配的流水，请更换关键词。' : '暂无交易流水。卖出道具后会自动记在这里。');
}

// 卖出预览与提交共用后端分批和舍入规则。
function openSell() {
  const tr = state.invSelected;
  if (!tr) return toast('请先选择要卖出的库存行', true);
  const t = state.sellTarget = {
    item: tr.dataset.item, server: tr.dataset.server, remain: Number(tr.dataset.remain),
    account: tr.dataset.account, account_id: JSON.parse(tr.dataset.accountId),
  };
  $('sell-info').innerHTML = `<strong>${itemLabel(t.item, t.account, t.server)}</strong> · ${esc(t.server)} · ${accountLabel(t.account)} · 剩余 ${t.remain} 件
    <span class="sell-note">仅扣减所选账号的库存，先卖出买入日期较早的批次。</span>`;
  $('sell-price').value = '';
  $('modal-sell').onclose = () => { quoteId++; clearTimeout(quoteTimer); };
  $('sell-qty').value = 1;
  $('sell-tax').checked = false;
  $('sell-remark').value = '';
  $('sell-date').max = $('sell-date').value = today();
  sellTotal();
  openModal('modal-sell');
}

let quoteId = 0;
let quote = null;
let quoteTimer;

function sellInput() {
  const t = state.sellTarget;
  return { item: t.item, server: t.server, account_id: t.account_id,
    qty: Number($('sell-qty').value), price: $('sell-price').valueAsNumber,
    sale_date: $('sell-date').value, tax_rate: $('sell-tax').checked ? 0.05 : 0 };
}

function sellTotal() {
  clearTimeout(quoteTimer);
  const id = ++quoteId;
  quote = null;
  const input = sellInput();
  const result = $('sell-total');
  const save = $('btn-sell-save');
  result.innerHTML = '<span>总额 —　手续费 —</span>实收 —';
  save.disabled = false;
  if (!Number.isFinite(input.price) || input.price < 0 || !Number.isSafeInteger(input.qty)
      || input.qty < 1 || input.qty > state.sellTarget.remain) return;
  save.disabled = true;
  quoteTimer = setTimeout(async () => {
    try {
      const plan = await api('/api/sales/preview', 'POST', input);
      if (id !== quoteId) return;
      quote = { input, plan };
      result.innerHTML = `<span>总额 ${fmt(plan.gross)}　手续费 ${fmt(plan.fee)}</span>实收 ${fmt(plan.net)}`;
      if (plan.batches.length > 1) {
        result.innerHTML += `<span class="split-note">分 ${plan.batches.length} 条流水记录，手续费逐条计算。</span>`;
      }
    } catch (e) {
      if (id === quoteId) invalid(e.message.includes('日期') || e.message.includes('截至') ? 'sell-date' : 'sell-qty', e.message);
    } finally {
      if (id === quoteId) save.disabled = false;
    }
  }, 75);
}

async function saveSell() {
  const t = state.sellTarget;
  const input = sellInput();
  const { price, qty } = input;
  if (!Number.isFinite(price) || price < 0) return invalid('sell-price', '请输入卖出单价，最低为 0。');
  if (!Number.isSafeInteger(qty) || qty <= 0) return invalid('sell-qty', '请输入大于 0 的整数。');
  if (qty > t.remain) return invalid('sell-qty', `所选库存最多可卖出 ${t.remain} 件。`);
  if (!$('sell-date').value) return invalid('sell-date', '请选择卖出日期。');
  if (!quote || JSON.stringify(input) !== JSON.stringify(quote.input)) {
    sellTotal();
    return toast('请核对重新计算的金额后再确认。', true);
  }
  try {
    await api('/api/sales', 'POST', {
      ...input, batches: quote.plan.batches, remark: $('sell-remark').value,
    });
    closeModal('modal-sell');
    await refreshAfterWrite();
  } catch (e) {
    sellTotal();
    toast(e.message, true);
  }
}

// ---------- 流水删除 ----------
async function delSale() {
  const tr = document.querySelector('#tx-table tbody tr.selected');
  if (!tr) return toast('请先选择一行', true);
  const record = salesRows.find(s => s.id === Number(tr.dataset.id));
  if (!record) return toast('记录已更新，请刷新后重试。', true);
  if (!await ask('删除这笔卖出？', `${record.item} · ${record.server} · ${accountText(record.account)} · ${record.trade_day || record.sale_date}\n将回补 ${record.qty} 件库存，并重新计算盈亏。`, '删除并回补')) return;
  try {
    await api('/api/sales/' + tr.dataset.id, 'DELETE');
    await refreshAfterWrite();
  } catch (e) { toast(e.message, true); }
}

export { loadSales, renderSales, delSale, openSell, saveSell, sellTotal };

bindRanking('tx-table',renderSales);
