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
const condition = r => (r.field === 'low' ? '最低挂牌价' : '爱剑三 30 日参考均价') +
  (r.compare === 'lt' ? '低于' : '高于') + money(r.threshold);
const report = e => toast(e.message, true);
const action = (name, fn) => $(name).addEventListener('click', () => fn().catch(report));
const info = (label, val) => '<div><dt>' + label + '</dt><dd>' + val + '</dd></div>';
const issue = job => job.error || JSON.parse(job.info || '{}').noticeError || '';
const noticeLabel = row => row.noticeCount == null ? '暂无公示数据' :
  row.noticeSource + '　' + timeLabel(row.noticeTime);
const lists = {};
let holdings = [];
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
  paginate(id + '-table', rows, slice => {
    body.innerHTML = slice.map(render).join('');
    if (!slice.length) showEmpty(body, empty);
  }, {key});
}

function drawList(page) {
  const query = normalize($(page + '-query').value);
  const rows = lists[page] || [];
  const filtered = query ? rows.filter(row => [row.name, ...row.aliases].some(s => normalize(s).includes(query))) : rows;
  const quoted = filtered.filter(row => row.low != null).length;
  const watch = page === 'watch';
  $(page + '-note').textContent = filtered.length.toLocaleString() + ' 种外观　' + quoted.toLocaleString() + ' 种有挂牌价';
  drawTable(page, filtered, row => {
    const tag = esc(kinds[row.kind] || row.kind);
    const conditions = row.rules.filter(r => r.enabled);
    const summary = conditions.length ? conditions.length + ' 条启用' : (row.rules.length ? '已关闭' : '未设置');
    const tail = watch ?
      '<td class="num">' + money(row.average) + '</td><td class="num">' +
        button(summary,'data-detail="' + esc(row.key) + '"') + '</td>' :
      '<td class="num" title="' + esc(noticeLabel(row)) + '">' + (row.noticeCount ?? '—') + '</td>' +
      '<td class="num">' + (row.count ?? '—') + '</td><td class="num fineprint" title="' +
        esc(row.provider) + '">' + (row.quoted ? timeLabel(row.quoted) : '—') + '</td>';
    return '<tr data-open="' + esc(row.key) + '"><td>' + product(row) +
      '<small class="kind">' + tag + '</small></td><td class="num">' + money(row.low) +
      '</td>' + tail + '<td class="num">' + favorite(row) + '</td></tr>';
  }, query ? '未找到匹配的外观' : '在市场行情中点击「☆ 自选」即可添加外观', query);
}

async function loadList(page) {
  const id = ++sequence;
  const { rows, status } = await get(page);
  if (id !== sequence || page !== active()) return;
  if (page === 'market') rows.sort((a,b) => Number(b.low != null) - Number(a.low != null) ||
    Number(b.watched) - Number(a.watched) || (b.count || 0) - (a.count || 0));
  lists[page] = rows;
  drawList(page);
  jobLabels(status);
}

function summary(label, data, qty) {
  return '<div><span>' + label + '</span><strong>' + money(data.value) + '</strong>' +
    '<small>浮动盈亏　' + gain(data.value, data.cost) + '　覆盖 ' + data.covered + ' / ' + qty + ' 件</small></div>';
}

async function loadHoldings() {
  const id = ++sequence;
  const { totals, rows } = await get('holdings');
  if (id !== sequence || active() !== 'holdings') return;
  holdings = rows;
  const stamps = [totals.lowOldest, totals.averageOldest].filter(Boolean);
  $('hold-freshness').textContent = stamps.length ? '最早报价　' + timeLabel(Math.min(...stamps)) : '';
  $('hold-totals').innerHTML = '<div><span>全部持仓成本</span><strong>' + money(totals.cost) +
    '</strong><small>' + rows.length + ' 种外观　' + totals.qty + ' 件</small></div>' +
    summary('最低挂牌价估值', totals.low, totals.qty) + summary('爱剑三 30 日参考均价估值', totals.average, totals.qty);
  drawTable('holdings', rows, g => '<tr data-batch="' + holdings.indexOf(g) + '"><td>' +
    button('<span class="art-label">' + thumbnail(g) + esc(g.name) + '</span>', 'data-batch="' +
      holdings.indexOf(g) + '"', 'product') + '<small class="kind">' + g.batches.length + ' 批 ›</small></td>' +
    numeric([g.qty, money(g.cost), money(g.low), gain(g.low,g.cost), money(g.average), gain(g.average,g.cost)]) +
    '</tr>', '暂无持仓，在库存管理中记录买入后即可查看');
}

const numeric = values => values.map(v => '<td class="num">' + v + '</td>').join('');

function showBatches(group) {
  currentBatch = group;
  detailKey = null;
  $('watch-rules').hidden = true;
  $('detail-heading').textContent = group.name + ' · 持仓批次';
  $('market-body').innerHTML = '<div class="toolbar"><h3>持有 ' + group.qty + ' 件　成本 ' + money(group.cost) +
    '</h3>' + (group.key ? button('查看行情', 'data-detail="' + esc(group.key) + '"','btn') :
      '<span class="fineprint">未唯一匹配外观，暂缺估值</span>') +
    '</div><div class="table-wrap"><table class="table"><thead><tr><th>买入日期 / 区服账号</th>' +
    '<th class="num">剩余 / 买入</th><th class="num">买入单价</th><th class="num">剩余成本</th>' +
    '<th class="num">挂牌估值 / 盈亏</th><th class="num">参考估值 / 盈亏</th></tr></thead><tbody>' +
    group.batches.map(b => '<tr><td>' + esc(b.buy_date || '未登记日期') + '　#' + b.id + '<br><small>' +
      esc(b.server) + ' · ' + esc(b.acc || '未关联账号') + '</small></td>' +
      numeric([b.qty + ' / ' + b.original, fmtUnit(b.price), money(b.cost),
        ...[b.low,b.average].map(v => money(v) + '<br>' + gain(v,b.cost))]) + '</tr>').join('') +
    '</tbody></table></div>';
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
  $('market-refresh').disabled = !!basic.progress;
  $('market-refresh').textContent = basic.progress ? '正在刷新' : '刷新全部行情';
  document.querySelectorAll('.progress-note').forEach(node => {
    const cached = JSON.parse(basic.info || '{}');
    node.textContent = (basic.progress || issue(basic)) + '　爱剑三在售快照　' + timeLabel(cached.marketTime || basic.success);
    node.title = cached.publicityTime ? 'OVH 公示快照　' + timeLabel(cached.publicityTime) : '';
  });
}

function catalog(status) {
  const job = status.jobs.catalog;
  const counts = JSON.parse(job.info || '{}');
  $('catalog-refresh').disabled = !!job.progress;
  $('sync-state').innerHTML = '<div class="sync-lead"><h2>魔盒外观与图标</h2><p>' +
    esc(job.progress || job.error || (counts.catalogStatus?.includes('失败') ? 'OVH 更新失败，使用上次目录' :
      job.success ? '已同步' : '正在使用内置目录')) + '</p></div><dl>' +
    info('本地版本', 'V' + status.version) + info('目录记录', status.count.toLocaleString() + ' 条') +
    info('上次成功同步', timeLabel(counts.catalogTime || job.success)) + info('上次新增', counts.added ?? '—') +
    info('上次更新', counts.modified ?? '—') + '</dl>' +
    '<p class="fineprint">启动时检查魔盒可上楼外观，按编号更新名称、简称和图标。离线时使用本地目录。</p>';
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
  const job = status.jobs['detail:' + key];
  const position = $('market-body').querySelector('.history-plot')?.readPosition?.();
  $('detail-heading').textContent = r.name;
  const prices = (r.prices || []).map(p => '<li>' + money(p) + '</li>').join('');
  $('market-body').innerHTML = '<div class="toolbar">' + thumbnail(r) + favorite(r) +
    '<span class="fineprint">' + esc(job.progress || issue(job)) + '</span>' +
    button('刷新当前外观','id="detail-refresh"' + (job.progress ? ' disabled' : ''),'btn') +
    '</div><dl class="quote-grid">' + info('最低挂牌价',money(r.low)) +
    info('公示数量',r.noticeCount ?? '—') + info('在售数量',r.count ?? '—') +
    info('爱剑三 30 日参考均价',money(r.average)) + info('参考最高价',money(r.high)) + info('参考最低价',money(r.bottom)) +
    '</dl><div class="fineprint">公示　' + esc(noticeLabel(r)) + '　　在售　' +
    esc(r.provider || '挂牌') + '　' + timeLabel(r.quoted) +
    '<br>爱剑三 W 类记录' + (r.referenceName && r.referenceName !== r.name ? '「' + esc(r.referenceName) + '」' : '') +
    ' · 近 30 个完整自然日' + (r.samples == null ? '' : ' · ' + r.samples + ' 条样本') + '　' + timeLabel(r.referenceTime) +
    '<br>参考记录未经逐笔成交核实。成交统计与热度暂缺，补值仅用于绘图。</div>' +
    '<section class="price-history"></section>' +
    '<h3>在售明细 <small>万宝楼　' + timeLabel(r.listingTime) + '</small></h3>' +
    (prices ? '<ul class="prices">' + prices + '</ul>' :
      '<p class="fineprint">' + (r.listingTime ? '暂无在售挂牌' : '尚无明细') + '</p>');
  drawTrend($('market-body').querySelector('.price-history'),r.trend,position);
  renderRules(r);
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
    if (active() === 'catalog') catalog(status);
    const badge = document.querySelector('[data-tab="events"]');
    badge.classList.toggle('unread',status.unread > 0);
    if (!old) lastEvent = status.latest;
    if (status.latest && status.latest !== lastEvent) {
      const events = await get('events');
      const latest = events[0];
      if (latest) toast(latest.name + ' · ' + condition(latest) + '，触发价 ' + money(latest.price));
      lastEvent = status.latest;
    }
    if (old && old.version !== status.version) await refreshArt();
    if (old && old.revision !== status.revision) {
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
      if (!job.progress && Date.now()/1000 - Math.max(job.attempt || 0,job.success || 0) >= 3600) {
        await refresh('detail',false);
      }
    }
  } finally {
    checking = false;
  }
}

export const pages = {
  earnings:loadEarnings, market:() => loadList('market'), watch:() => loadList('watch'),
  holdings:loadHoldings, events:loadEvents, catalog:async () => catalog(await get('activity')),
};

export function bindInsights() {
  bindPeriods();
  for (const name of ['market','watch']) $(name + '-query').oninput = () => drawList(name);
  action('market-refresh', () => refresh('basic'));
  action('catalog-refresh', () => refresh('catalog'));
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
