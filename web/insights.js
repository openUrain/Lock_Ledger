import { accountLabel } from './privacy.js';
import { ranked, bindRanking, rankKey } from './ranking.js';
import { arrangeColumns } from './columns.js';
import { bindSwitch } from './switch.js';
import { $, api, esc, fmt, fmtUnit, fmtProfit, openModal, showEmpty, toast } from './common.js';
import { drawTrend } from './trend.js';
import { profitClass } from './appearance.js';
import { bindPeriods, loadEarnings } from './earnings.js';
import { normalize } from './art-index.js';
import { refreshArt, thumbnail } from './art.js';
import { paginate } from './pagination.js';

const kinds = { bundle:'外观礼盒', hair:'发型', outfit:'成衣', pendant:'挂件', part:'部件', effect:'特效', posture:'姿态' };
const active = () => document.querySelector('.tab.active').dataset.tab;
const money = v => v == null ? '—' : '¥' + fmt(v / 100);
const timeLabel = t => t ? new Date(t * 1000).toLocaleString('zh-CN', {hour12:false}) : '尚未更新';
const get = (page, key) => api('/api/market/' + page + (key ? '?key=' + encodeURIComponent(key) : ''));
const change = data => api('/api/market', 'POST', data);
const condition = r => (r.field === 'low' ? '在售最低' : '参考均价') +
  (r.compare === 'lt' ? '低于' : '高于') + money(r.threshold);
const report = e => toast(e.message, true);
const action = (name, fn) => $(name).addEventListener('click', () => fn().catch(report));
const info = (label, val) => '<div><dt>' + label + '</dt><dd>' + val + '</dd></div>';
const issue = job => job.error || JSON.parse(job.info || '{}').noticeError || '';
const refReason = r => r.referenceFailed ? '复查失败' :
  ({expired:'过期',limited:'受限',review:'待复核',empty:'无样本',missing:'未获取'}[r.referenceState] || '');
const referenceLabel = r => [r.average == null ? '' : money(r.average), refReason(r)].filter(Boolean).join(' · ') || '—';
const zero = r => r.checkState === '已核验' && r.count === 0;
const saleCount = r => zero(r) ? 0 : r.currentLow == null ? '—' : r.count ?? '—';
const noticeCount = r => r.staleNotice ? '已过期' : r.noticeCount ?? '—';
const elapsed = t => Math.max(0,Math.floor((Date.now()/1000-t)/60)) + ' 分钟';
const evidence = r => '最近拉取 ' + timeLabel(r.snapshot?.start) + ' 至 ' + timeLabel(r.snapshot?.end) +
  '　上游快照时间 ' + (r.snapshot?.upstream ? timeLabel(r.snapshot.upstream) : '未知') +
  '　万宝楼最近核验 ' + timeLabel(r.verifiedTime);
const stateTag = r => '<small class="kind" title="' + esc(evidence(r)) + '">' + esc(zero(r) ? '零在售' : r.checkState === '参考快照' ? '爱剑三快照' :
  r.checkState === '尚无在售数据' || !r.checkState ? '缺价' : r.checkState) + '</small>';
const referenceNote = r => (r.samples == null ? '暂无有效记录' : r.samples + ' 条样本 · ' +
  (r.referenceDays == null ? '有效天数未知' : r.referenceDays + ' 个有效日')) +
  (r.referencePages ? ' · ' + r.referencePages + ' 页' : '') +
  (r.referenceState === 'review' ? ' · 分页或样本证据不足，待复核' : '') +
  (r.referenceFailed ? ' · 复查失败，保留上次记录' : '') + (r.referenceLimited ? ' · 样本覆盖受限' : '') +
  (r.referenceState === 'priced' && !r.referenceFailed ? ' · 可用于估值' : ' · 暂不计入估值和预警') +
  ' · 最近更新 ' + timeLabel(r.referenceTime);

const noticeLabel = row => row.staleNotice ? '已过期，上次 ' + row.lastNoticeCount + ' 件 · ' +
  (row.noticeSource || '公示') + '　' + timeLabel(row.noticeTime) : row.noticeCount == null ? '尚未获取公示' :
  (row.noticeSource || '公示') + '　' + timeLabel(row.noticeTime);
const lists = {};
let holdings = [];
let totals;
let source = 'low';
const sourceLabel = () => source === 'low' ? '万宝楼' : '爱剑三';

let unit = 'price';

function metric(row, field) {
  if (field === 'profit') return row[source] == null ? null : row[source] - row.cost;
  if (unit === 'price' || row[field] == null) return row[field];
  const base = row[field+'Base'];
  return base > 0 ? row[field] * 100 / base : null;
}

function movement(row, field) {
  const value = metric(row,field);
  if (value == null) return '<span class="fineprint" title="当日或对比日缺少万宝楼在售报价">—</span>';
  const sign = value > 0 ? '+' : value < 0 ? '-' : '';
  const text = unit === 'price' ? money(Math.abs(value)) : fmt(Math.abs(value)) + '%';
  return '<span class="' + profitClass(value) + '">' + sign + text + '</span>';
}

let detailKey;
let sequence = 0;
let detailSequence = 0;
let lastStatus;
let lastEvent;
let displayedEvents;
let currentBatch;
let checking = false;

function gain(value, cost) {
  if (value == null) return '—';
  return '<span class="' + profitClass(value-cost) + '">' + fmtProfit((value-cost)/100) + '</span>';
}

function button(label, attr, cls = 'inline-action') {
  return '<button class="' + cls + '" ' + attr + '>' + label + '</button>';
}

function favorite(row) {
  return button(row.watched ? '★ 已自选' : '☆ 自选', 'data-watch="' + esc(row.key) +
    '" aria-pressed="' + row.watched + '"', 'star');
}

function product(row) {
  const name = '<span class="art-label">' + thumbnail(row) + '<span>' + esc(row.name) + '</span></span>';
  return row.key ? button(name, 'data-detail="' + esc(row.key) + '"', 'product') : name;
}

function drawTable(id, rows, render, empty, key = '') {
  const body = $(id + '-table').tBodies[0];
  const tableId = id + '-table';
  const rank = rankKey(tableId);
  const mode = rank.startsWith('profit:') ? source : rank ? unit : '';
  paginate(tableId, ranked(tableId,rows,metric), slice => {
    body.innerHTML = slice.map(render).join('');
    if (!slice.length) showEmpty(body, empty);
  }, {key:JSON.stringify([key,rank,mode])});
}

const filters = { market:'全部', holdings:'全部' };
function filterQuotes(page, rows) {
  const held = page === 'holdings';
  const category = r => zero(r) ? '零在售' : r.checkState?.endsWith('过期') ? '过期' : r.checkState === '待核验' ?
    '待核验' : r[held ? 'netLow' : 'currentLow'] == null ? '缺价' :
    r.checkState === '已核验' ? '已核验' : '爱剑三快照';
  const selected = filters[page];
  const bar = $(page + '-filter');
  const labels = ['全部','已核验','待核验','爱剑三快照','过期','缺价','零在售'];
  if (!bar.children.length) {
    for (const label of labels) {
      const control = document.createElement('button');
      control.type = 'button';
      control.onclick = () => {
        filters[page] = label;
        if (held) drawHoldings();
        else drawList(page);
      };
      bar.append(control);
    }
  }
  labels.forEach((label,i) => {
    const matched = label === '全部' ? rows : rows.filter(r => category(r) === label);
    const count = held ? matched.reduce((n,r) => n+r.qty,0)+' 件' : matched.length+' 种';
    bar.children[i].textContent = label+' '+count;
    bar.children[i].setAttribute('aria-pressed',label === selected);
  });
  return selected === '全部' ? rows : rows.filter(r => category(r) === selected);
}

function drawList(page) {
  const query = normalize($(page + '-query').value);
  const rows = lists[page] || [];
  const found = query ? rows.filter(row => [row.name, ...row.aliases].some(s => normalize(s).includes(query))) : rows;
  const watch = page === 'watch';
  const filtered = watch ? found : filterQuotes(page,found);
  const quoted = filtered.filter(row => row.currentLow != null);
  $(page + '-note').textContent = filtered.length.toLocaleString() + ' 种外观　' + quoted.length.toLocaleString() + ' 种在售 · ' +
    quoted.reduce((n,r) => n+(r.count || 0),0).toLocaleString() + ' 件';
  drawTable(page, filtered, row => {
    const tag = esc(kinds[row.kind] || row.kind);
    const conditions = row.rules.filter(r => r.enabled);
    const summary = conditions.length ? conditions.length + ' 条启用' : (row.rules.length ? '已关闭' : '未设置');
    const tail = watch ?
      numeric([referenceLabel(row), movement(row,'dailyChange'), movement(row,'weeklyChange')]) + '<td class="num">' +
        button(summary,'data-detail="' + esc(row.key) + '"') + '</td>' :
      '<td class="num" title="' + esc(noticeLabel(row)) + '">' + noticeCount(row) + '</td>' +
      '<td class="num">' + saleCount(row) + '</td><td class="num fineprint" title="' +
        esc(evidence(row)) + '">' + timeLabel(row.quoted) + '</td>';
    return '<tr data-open="' + esc(row.key) + '"><td>' + product(row) +
      '<small class="kind">' + tag + '</small>' + stateTag(row) + '</td><td class="num">' + money(row.currentLow) +
      '</td>' + tail + '<td class="num">' + favorite(row) + '</td></tr>';
  }, query || !watch ? '未找到匹配的外观' : '在市场行情中点击「☆ 自选」即可添加外观', [query,filters[page]]);
}

async function loadList(page) {
  const id = ++sequence;
  const { rows, status } = await get(page);
  if (id !== sequence || page !== active()) return;
  if (page === 'market') rows.sort((a,b) => Number(b.currentLow != null) - Number(a.currentLow != null) ||
    Number(b.watched) - Number(a.watched) || (b.currentLow ? b.count : 0) - (a.currentLow ? a.count : 0));
  lists[page] = rows;
  drawList(page);
  jobLabels(status);
}

async function loadHoldings() {
  const id = ++sequence;
  const data = await get('holdings');
  if (id !== sequence || active() !== 'holdings') return;
  holdings = data.rows;
  totals = data.totals;
  const stamps = [totals.lowOldest, totals.averageOldest].filter(Boolean);
  $('hold-freshness').textContent = stamps.length ? '最早报价　' + timeLabel(Math.min(...stamps)) : '';
  drawHoldings();
}

function drawHoldings() {
  const priced = totals[source];
  $('hold-totals').innerHTML = '<div><span>持仓数量</span><strong>' + totals.qty +
    ' 件</strong><small>' + holdings.length + ' 种外观</small></div><div><span>持仓成本</span><strong>' +
    money(totals.cost) + '</strong><small>全部区服和账号</small></div><div><span>总盈亏 · ' + sourceLabel() +
    '</span><strong>' + gain(priced.value, priced.cost) + '</strong><small>覆盖 ' + priced.covered +
    ' / ' + totals.qty + ' 件' + (source === 'low' ? '，已核验 ' + totals.verifiedQty + ' 件' : '，未计入 ' + (totals.qty-priced.covered) + ' 件') + '</small></div>';
  drawTable('holdings', filterQuotes('holdings',holdings), g => '<tr data-batch="' + holdings.indexOf(g) + '"><td>' +
    button('<span class="art-label">' + thumbnail(g) + esc(g.name) + '</span>', 'data-batch="' +
      holdings.indexOf(g) + '"', 'product') + '<small class="kind">' + g.batches.length + ' 批 ›</small>' +
      stateTag(g) + '</td>' +
    numeric([g.qty, money(g.unitCost), money(g.netLow), '<span title="' + esc(referenceNote(g)) + '">' +
      referenceLabel({...g,average:g.reference}) + '</span>', movement(g,'dailyChange'),
      movement(g,'weeklyChange'), gain(g[source],g.cost)]) + '</tr>', holdings.length ? '没有符合该状态的持仓' : '暂无持仓，在库存管理中记录买入后即可查看',filters.holdings);
}

const numeric = values => values.map(v => '<td class="num">' + v + '</td>').join('');

function showBatches(group) {
  currentBatch = group;
  detailKey = null;
  $('watch-rules').hidden = true;
  $('detail-heading').textContent = group.name + ' · 持仓批次';
  $('market-body').innerHTML = '<div class="toolbar"><h3>持有 ' + group.qty + ' 件　成本 ' + money(group.cost) +
    '</h3>' + (group.key ? button('查看行情', 'data-detail="' + esc(group.key) + '"','btn') :
      '<span class="fineprint">未唯一匹配外观，暂无报价</span>') +
    '</div><div class="table-wrap"><table class="table" id="hold-batches-table"><thead><tr><th>买入日期 / 区服账号</th>' +
    '<th class="num">剩余 / 买入</th><th class="num">买入单价</th><th class="num">剩余成本</th>' +
    '<th class="num" data-column="profit" data-order="profit">总盈亏 · ' + sourceLabel() + '</th></tr></thead><tbody>' +
    ranked('hold-batches-table',group.batches,metric).map(b => '<tr><td>' + esc(b.buy_date || '未登记日期') + '　#' + b.id + '<br><small>' +
      esc(b.server) + ' · ' + accountLabel(b.acc) + '</small></td>' +
      numeric([b.qty + ' / ' + b.original, fmtUnit(b.price), money(b.cost),
        gain(b[source],b.cost)]) + '</tr>').join('') +
    '</tbody></table></div>';
  bindRanking('hold-batches-table', () => showBatches(group));
  arrangeColumns($('hold-batches-table'));
  openModal('market-dialog');
}

async function loadEvents() {
  const rows = await get('events');
  displayedEvents = rows[0]?.id;
  $('mark-seen').disabled = !rows.some(row => !row.seen);
  drawTable('events', rows, r => '<tr><td>' + (r.seen ? '' : '<i class="dot"></i>') +
    timeLabel(r.stamp) + '</td>' + numeric([esc(r.name),condition(r),money(r.price)]) + '</tr>',
    '暂无通知，在「我的自选」中打开外观即可设置价格预警');
}

function jobLabels(status) {
  const basic = status.jobs.basic;
  const history = '近 90 天已缓存 ' + status.historyDays + ' 天';
  $('history-state').textContent = history + (basic.progress || issue(basic) ? '　' + (basic.progress || issue(basic)) : '');
  $('market-refresh').disabled = !!basic.progress;
  $('market-refresh').textContent = basic.progress ? '正在刷新' : '刷新全部行情';
  document.querySelectorAll('.progress-note').forEach(node => {
    const cached = JSON.parse(basic.info || '{}');
    const coverage = cached.coverage;
    const reference = coverage ? '　当期已查 ' + coverage.current + '/' + coverage.total +
      (coverage.categories ? '，可估值 ' + coverage.eligible + '，待复核 ' + (coverage.categories.review || 0) : '') +
      '，失败 ' + coverage.failed : '';
    const waiting = status.verifyWaiting ? '　待核验 ' + status.verifyWaiting + ' 项，最久 ' + elapsed(status.verifyOldest) : '';
    node.textContent = (basic.progress || issue(basic) || cached.legacy || history) +
      '　在售 ' + timeLabel(cached.marketTime) + '　公示 ' + timeLabel(cached.publicityTime) + waiting;
    node.title = '分时采集，公示与在售数量不可相加。' + reference + (cached.legacy || '');
  });
}

function renderRules(row) {
  $('watch-rules').hidden = !row.watched;
  $('rules').innerHTML = row.rules.map(r =>
    '<div class="rule"><label><input type="checkbox" data-enable="' + r.id + '"' + (r.enabled ? ' checked' : '') +
    '> ' + condition(r) + '</label><span>' + (r.enabled ? r.active ? '已触发' : '监测中' : '已关闭') +
    '</span>' + button('移除','data-remove="' + r.id + '"') + '</div>').join('');
}

async function renderDetail() {
  const key = detailKey;
  if (!key) return;
  const id = ++detailSequence;
  const {rows:[r],status} = await get('detail', key);
  if (id !== detailSequence || key !== detailKey) return;
  detailKey = r.key;
  const job = status.jobs['detail:' + r.key] || {};
  const scroll = $('market-dialog').querySelector('.modal-body');
  const top = scroll.scrollTop;
  const position = $('market-body').querySelector('.history-plot')?.readPosition?.();
  $('detail-heading').textContent = r.name;
  const prices = (r.prices || []).map(p => '<li>' + money(p) + '</li>').join('');
  $('market-body').innerHTML = '<div class="toolbar">' + thumbnail(r) + favorite(r) +
    '<span class="fineprint">' + esc(job.progress || issue(job)) + '</span>' +
    button('刷新当前外观','id="detail-refresh"' + (job.progress ? ' disabled' : ''),'btn') +
    '</div><dl class="quote-grid">' + info('在售最低',money(r.currentLow)) +
    info('公示数量',noticeCount(r)) + info('在售数量',saleCount(r)) +
    info('参考均价',referenceLabel(r)) + info('参考最高价',money(r.high)) + info('参考最低价',money(r.bottom)) +
    '</dl><div class="fineprint">公示　' + esc(noticeLabel(r)) + '　　在售　' +
    esc(r.provider || '挂牌') + '　' + timeLabel(r.quoted) +
    (r.checkState?.endsWith('过期') || r.checkState === '待核验' ? ' · 上次记录 ' + money(r.low) + ' / ' + (r.count ?? '—') + ' 件' : '') +
    '<br>' + esc(zero(r) ? '万宝楼确认零在售' : r.checkState || '缺价') + '　' + esc(evidence(r)) +
    (r.snapshot && (r.snapshot.low !== r.low || r.snapshot.count !== r.count) ?
      '<br>爱剑三参考快照　' + timeLabel(r.snapshot.upstream || r.snapshot.start) + '　' + (r.snapshot.missing ? '未收录此商品' :
      money(r.snapshot.low) + ' / ' + r.snapshot.count + ' 件') : '') +
    (r.checkState === '待核验' && r.snapshot ? '　快照发布后已等待 ' + elapsed(r.snapshot.end) + '，暂不计入在售盈亏和涨跌' : '') +
    '<br>爱剑三 W 类参考均价 · 近 30 个完整自然日 · ' + esc(referenceNote(r)) +
    (issue(job).includes('参考价') ? ' · 采集失败' : '') +
    '<br>在售与公示件数不可相加。成交真实性未独立验证，沿用值仅供绘图。</div>' +
    '<section class="price-history"></section>' +
    '<h3>在售明细 <small>万宝楼　' + (r.checkState !== '已核验' && r.listingTime ? '上次记录 ' : '') + (r.listingTime && !r.prices ? '上次完整采集 ' : '') + timeLabel(r.listingTime) + '</small></h3>' +
    (prices ? '<ul class="prices">' + prices + '</ul>' :
      '<p class="fineprint">' + (zero(r) ? '暂无在售挂牌' : job.progress ? '正在采集完整明细' : '明细待重查，未取得完整寄售列表') + '</p>');
  drawTrend($('market-body').querySelector('.price-history'),r,position);
  renderRules(r);
  scroll.scrollTop = top;
}

async function openDetail(key) {
  currentBatch = null;
  detailKey = key;
  $('new-rule').reset();
  $('market-dialog').querySelector('.modal-body').scrollTop = 0;
  $('market-body').textContent = '正在读取本地行情…';
  $('detail-heading').textContent = '外观行情';
  $('watch-rules').hidden = true;
  openModal('market-dialog');
  await renderDetail();
  if (detailKey === key) await refresh('detail',false);
}

async function refresh(scope,manual=true) {
  const key = scope === 'detail' ? detailKey : null;
  await change({action:'refresh',scope,key,manual});
  if (scope === 'detail') await renderDetail();
  await check();
}

async function edit(data) {
  await change(data);
  if (Object.hasOwn(pages, active())) await pages[active()]();
  await renderDetail();
  await check();
}

async function handleClick(e) {
  const node = e.target.closest('[data-watch],[data-detail],[data-open],[data-batch],[data-remove],#detail-refresh');
  if (!node) return;
  const d = node.dataset;
  if (d.watch) return edit({action:'favorite',key:d.watch,enabled:node.getAttribute('aria-pressed') !== 'true'});
  if (d.remove) return edit({action:'remove',key:detailKey,id:d.remove});
  if (d.batch != null) return showBatches(holdings[Number(d.batch)]);
  if (node.id === 'detail-refresh') return refresh('detail');
  if (d.detail || d.open) return openDetail(d.detail || d.open);
}

async function check() {
  if (checking) return;
  checking = true;
  try {
    const status = await get('activity',detailKey);
    const old = lastStatus;
    lastStatus = status;
    jobLabels(status);
    const badge = document.querySelector('[data-tab="events"]');
    badge.classList.toggle('unread',status.unread > 0);
    if (!old) lastEvent = status.latest;
    if (status.latest && status.latest !== lastEvent) {
      const events = await get('events');
      const latest = events[0];
      if (latest) toast(latest.name + ' · ' + condition(latest) + '，触发价 ' + money(latest.price));
      lastEvent = status.latest;
    }
    if (old && (old.version !== status.version || old.artRevision !== status.artRevision)) await refreshArt();
    if (old && (old.revision !== status.revision || old.expiryRevision !== status.expiryRevision || old.marketDay !== status.marketDay || old.referenceDay !== status.referenceDay)) {
      const page = active();
      if (['watch','market','holdings','events'].includes(page)) await pages[page]();
      if (currentBatch && $('market-dialog').open) {
        const group = holdings.find(r => r.name === currentBatch.name);
        if (group) showBatches(group);
      }
      if (detailKey) await renderDetail();
    }
    if (detailKey && status.jobs['detail:' + detailKey]) {
      const job = status.jobs['detail:' + detailKey];
      if (job.progress !== old?.jobs['detail:' + detailKey]?.progress) await renderDetail();
      if (!job.progress && Date.now()/1000 - Math.max(job.attempt || 0,job.success || 0) >= (issue(job) ? 60 : 3600)) {
        await refresh('detail',false);
      }
    }
  } finally {
    checking = false;
  }
}

export const pages = {
  earnings:loadEarnings, market:() => loadList('market'), watch:() => loadList('watch'),
  holdings:loadHoldings, events:loadEvents,
};

export function bindInsights() {
  bindPeriods();
  bindRanking('watch-table', () => drawList('watch'));
  bindRanking('holdings-table', drawHoldings);
  for (const control of document.querySelectorAll('.movement-switch')) {
    bindSwitch(control, button => {
      unit = button.dataset.unit;
      for (const option of document.querySelectorAll('[data-unit]')) {
        option.setAttribute('aria-pressed',option.dataset.unit === unit);
      }
      if (active() === 'watch') drawList('watch');
      if (active() === 'holdings') drawHoldings();
    });
  }
  bindSwitch($('profit-switch'), button => {
    source = button.dataset.source;
    if (totals) drawHoldings();
  });
  for (const name of ['market','watch']) $(name + '-query').oninput = () => drawList(name);
  action('market-refresh', () => refresh('basic'));
  action('mark-seen', () => edit({action:'seen',id:displayedEvents}));
  $('market-dialog').onclose = () => { detailKey = null; currentBatch = null; };
  $('new-rule').onsubmit = async e => {
    e.preventDefault();
    const form = e.currentTarget;
    const submit = form.querySelector('.btn-primary');
    submit.disabled = true;
    try {
      await edit({action:'add',key:detailKey,...Object.fromEntries(new FormData(form))});
      form.elements.threshold.value = '';
    } catch (error) { report(error); }
    finally { submit.disabled = false; }
  };
  $('rules').onchange = e => edit({action:'enable',key:detailKey,id:e.target.dataset.enable,enabled:e.target.checked}).catch(report);
  for (const node of document.querySelectorAll('.research,#market-dialog')) {
    node.addEventListener('click', e => handleClick(e).catch(report));
  }
  async function poll() {
    try { await check(); }
    catch { /* 短暂离线时继续显示已渲染内容。 */ }
    setTimeout(poll, lastStatus?.busy ? 1800 : 5000);
  }
  poll();
}
