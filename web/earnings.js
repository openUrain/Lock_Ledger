import { $, api, fmt, fmtProfit, toast } from './common.js';
import { profitClass } from './appearance.js';
import { positionPopover } from './trend.js';

let period = 'day';
let anchor;
let request = 0;
const sizes = {};
const levels = [4,6,8,10,12,16,20,24,30,40,50,60,90,120];
let viewport;
let scheduled;
let wheelPixels = 0;
let lastWheel = 0;
let lastAxis;
let mode = 'bar';
const units = { day: '今日', week: '本周', month: '本月', quarter: '本季' };
const money = cents => fmt(cents / 100);

function label(start, end) {
  const [year, month, day] = start.split('-').map(Number);
  if (period === 'quarter') return year + ' 年第 ' + Math.ceil(month / 3) + ' 季度';
  if (period === 'week') return start.replaceAll('-', '.') + ' – ' + end.replaceAll('-', '.');
  return year + ' 年 ' + month + ' 月' + (period === 'day' ? ' ' + day + ' 日' : '');
}

function pointLabel(start) {
  if (period === 'day') return start.replaceAll('-', '/');
  if (period !== 'week') return tick(start);
  const sunday = new Date(start + 'T00:00:00Z');
  sunday.setUTCDate(sunday.getUTCDate() + 6);
  return label(start, sunday.toISOString().slice(0,10));
}

function tick(day, year) {
  const [yyyy, mm, dd] = day.split('-');
  if (period === 'quarter') return yyyy + '年第' + Math.ceil(Number(mm) / 3) + '季度';
  if (period === 'month') return yyyy + '年' + mm + '月';
  if (period === 'week') return (yyyy === year ? '' : yyyy + '/') + mm + '/' + dd + ' 起';
  return (yyyy === year ? '' : yyyy + '年') + mm + '月' + dd + '日';
}

// 只稀疏文字，不抽掉任何一个收益点。按实测文字宽度给两端的日期留边。
const axisObserver = new ResizeObserver(entries => {
  for (const {target: chart} of entries) {
    const ticks = [...chart.querySelectorAll('.trend-cell small')];
    const width = chart.clientWidth;
    if (!width || !ticks.length) continue;
    const step = width / ticks.length;
    chart.classList.toggle('dense', step < 11);
    for (const el of ticks) el.hidden = false;
    const widths = ticks.map(el => el.offsetWidth);
    let left = width + 6;
    const stride = Math.max(1, Math.ceil((Math.max(...widths) + 14) / step));
    for (let i = ticks.length - 1; i >= 0; i--) {
      const center = (i + .5) * step;
      const half = widths[i] / 2;
      const x = Math.min(width - half + 6, Math.max(half - 6, center));
      const skip = (ticks.length - 1 - i) % stride !== 0 && i !== 0;
      ticks[i].hidden = skip || x + half > left;
      if (!ticks[i].hidden) {
        ticks[i].style.transform = 'translateX(' + (x - center) + 'px)';
        left = x - half - 12;
      }
    }
  }
});

function chartSwitch() {
  return '<div class="chart-switch" role="group" aria-label="收益图类型">' +
    '<button type="button" data-chart="bar" aria-pressed="' + (mode === 'bar') + '">' +
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 13V8M8 13V3M13 13V6" stroke-width="2.5"/></svg>柱状</button>' +
    '<button type="button" data-chart="line" aria-pressed="' + (mode === 'line') + '">' +
    '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.5 12.5 6 6.5 10 9 14.5 3"/></svg>折线</button></div>';
}

function bindChartSwitch(curve) {
  const control = curve.querySelector('.chart-switch');
  const buttons = [...control.querySelectorAll('button')];
  let drag;
  function select(next) {
    mode = next;
    curve.dataset.mode = mode;
    for (const btn of buttons) btn.setAttribute('aria-pressed', btn.dataset.chart === mode);
  }
  for (const btn of buttons) {
    btn.onclick = e => {
      if (!e.detail || !drag?.moved) select(btn.dataset.chart);
    };
    btn.onkeydown = e => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
      e.preventDefault();
      const target = buttons[Number(e.key === 'ArrowRight' || e.key === 'End')];
      select(target.dataset.chart);
      target.focus();
    };
    btn.onpointerdown = e => {
      if (e.button !== 0 || !e.isPrimary) return;
      drag = { id:e.pointerId, x:e.clientX, moved:false };
      btn.setPointerCapture(e.pointerId);
    };
  }
  control.onpointermove = e => {
    if (!drag || drag.id !== e.pointerId || !e.buttons) return;
    if (!drag.moved && Math.abs(e.clientX - drag.x) < 4) return;
    drag.moved = true;
    const rect = control.getBoundingClientRect();
    const fraction = (e.clientX - rect.left) / rect.width;
    drag.next = fraction >= .5 ? 'line' : 'bar';
    control.style.setProperty('--slide', Math.max(0, Math.min(100, (fraction - .25) * 200)) + '%');
    control.classList.add('dragging');
  };
  control.onpointerup = control.onpointercancel = e => {
    if (drag?.id !== e.pointerId) return;
    if (drag.moved && e.type === 'pointerup') select(drag.next);
    control.classList.remove('dragging');
    control.style.removeProperty('--slide');
    drag.id = null;
  };
}

function graph(points, year) {
  const values = Object.values(points);
  const max = Math.max(...values, 0);
  const min = Math.min(...values, 0);
  const scale = Math.max(Math.abs(min), max, 100);
  const both = min < 0 && max > 0;
  const top = both || !max && !min ? scale : max ? scale : 0;
  const bottom = both || !max && !min ? -scale : min ? -scale : 0;
  const y = value => (top - value) * 100 / (top - bottom);
  const guides = Array.from({length: 5}, (_, i) => {
    const value = Math.round(top - i * (top - bottom) / 4);
    return '<span class="guide" style="top:' + (25*i) + '%"><i>' + money(value) + '</i></span>';
  }).join('');
  const coords = values.map((value,i) => [(i + .5) * 100 / values.length, y(value)]);
  const line = '<svg class="earnings-line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">' +
    '<polyline points="' + coords.map(p => p.join(',')).join(' ') + '" vector-effect="non-scaling-stroke"/></svg>';
  const cells = Object.entries(points).map(([day, value], i) => {
    const height = Math.abs(y(value) - y(0));
    const style = 'top:' + Math.min(y(value), y(0)) + '%;height:' + height + '%';
    return '<div class="trend-cell" tabindex="' + (i === values.length - 1 ? 0 : -1) + '">' +
      '<span class="trend-bar ' + profitClass(value) + '" style="' + style + '"></span>' +
      '<span class="trend-marker" style="top:' + y(value) + '%"></span>' +
      '<small>' + tick(day, year) + '</small></div>';
  }).join('');
  return '<div class="curve" data-mode="' + mode + '"><div class="curve-head"><h2>收益趋势</h2>' +
    chartSwitch() + '</div><div class="trend">' + guides + line + cells +
    '<output class="chart-popover earnings-popover" aria-hidden="true" hidden>' +
    '<time></time><span>实际收益</span><strong></strong></output></div></div>';
}

function bindGraph(points) {
  const curve = $('period-content').querySelector('.curve');
  bindChartSwitch(curve);
  const chart = curve.querySelector('.trend');
  axisObserver.disconnect();
  axisObserver.observe(chart);
  const cells = chart.querySelectorAll('.trend-cell');
  const panel = chart.querySelector('output');
  const date = panel.querySelector('time');
  const amount = panel.querySelector('strong');
  let active;
  const hide = () => { panel.hidden = true; active = null; };
  chart.onpointerleave = chart.onpointercancel = hide;
  Object.entries(points).forEach(([day, value], i) => {
    const cell = cells[i];
    const stamp = pointLabel(day);
    const profit = fmtProfit(value / 100) + ' 元';
    cell.setAttribute('aria-label', stamp + '　' + profit);
    function show(pointer) {
      if (active !== cell) {
        date.dateTime = day;
        date.textContent = stamp;
        amount.textContent = profit;
        amount.className = profitClass(value);
        panel.hidden = false;
        active = cell;
      }
      const bounds = chart.getBoundingClientRect();
      const x = pointer ? pointer.clientX - bounds.left : cell.offsetLeft + cell.offsetWidth / 2;
      const y = pointer ? pointer.clientY - bounds.top : bounds.height / 2;
      positionPopover(panel, bounds, x, y);
    }
    cell.onpointerenter = cell.onpointermove = cell.onpointerdown = show;
    cell.onfocus = () => {
      chart.querySelector('.trend-cell[tabindex="0"]').tabIndex = -1;
      cell.tabIndex = 0;
      if (cell.matches(':focus-visible')) show();
    };
    cell.onblur = () => { if (active === cell) hide(); };
    cell.onkeydown = e => {
      if (e.key === 'Escape') return hide();
      const target = {ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: cells.length - 1}[e.key];
      if (target === undefined) return;
      e.preventDefault();
      cells[target]?.focus();
    };
  });
}

export async function loadEarnings() {
  cancelAnimationFrame(scheduled);
  const id = ++request;
  const data = await api('/api/earnings?period=' + period + (sizes[period] ? '&size=' + sizes[period] : '') +
    (anchor ? '&anchor=' + anchor : ''));
  if (id !== request) return;
  viewport = {right:data.start, latest:data.latest};
  sizes[period] ??= Object.keys(data.points).length;
  $('period-label').textContent = label(data.start, data.end);
  $('period-reset').textContent = units[period];
  $('period-reset').disabled = !data.next;
  for (const btn of $('periods').children) btn.setAttribute('aria-pressed', btn.dataset.period === period);
  for (const [button, next] of [['earlier', data.previous], ['later', data.next]]) {
    $(button).disabled = !next;
    $(button).onclick = () => move(button === 'later' && next === data.latest ? undefined : next);
  }
  $('period-content').innerHTML = '<div class="income-summary"><div class="net-result">' +
    '<span>实际收益（元）</span><strong class="' + profitClass(data.profit) + '">' + fmtProfit(data.profit/100) +
    '</strong><small>已扣手续费　' + money(data.fee) + ' 元</small></div><dl>' +
    [['买入总额', money(data.bought)], ['卖出总额', money(data.sold)], ['交易笔数', data.count + ' 笔'],
     ['买入数量', data.buyQty + ' 件'], ['卖出数量', data.sellQty + ' 件'], ['卖出净收入', money(data.sold-data.fee)]]
      .map(([key, value]) => '<div><dt>' + key + '</dt><dd>' + value + '</dd></div>').join('') +
    '</dl></div>' + graph(data.points, data.today.slice(0,4)) +
    '<div class="fineprint">按卖出日期归属收益，按买入和卖出流水逐条计数。跨批次卖出按对应批次分列。</div>';
  bindGraph(data.points);
}

function move(day) {
  anchor = day;
  viewport = null;
  loadEarnings().catch(e => toast(e.message, true));
}

// 始终从自然周期起点移动。UTC 运算绕过本机时区、夏令时和月末溢出。
function shift(start, steps) {
  const d = new Date(start + 'T00:00:00Z');
  if (period === 'day' || period === 'week') d.setUTCDate(d.getUTCDate() + steps * (period === 'day' ? 1 : 7));
  else d.setUTCMonth(d.getUTCMonth() + steps * (period === 'quarter' ? 3 : 1));
  return d.getUTCFullYear() < 1 ? '0001-01-01' : d.toISOString().slice(0,10);
}

function scrollChart(e) {
  const curve = e.target.closest('.curve');
  if (!curve || e.ctrlKey || e.metaKey || e.altKey) return;
  e.preventDefault();
  if (!viewport) return;
  const horizontal = Math.abs(e.deltaX) > Math.abs(e.deltaY);
  const pan = e.shiftKey || horizontal;
  const delta = horizontal ? e.deltaX : e.deltaY;
  // 合并触控板的细小增量，换向或切换操作时清空余量。
  if (e.timeStamp - lastWheel > 180 || lastAxis !== pan || delta * wheelPixels < 0) wheelPixels = 0;
  lastAxis = pan;
  lastWheel = e.timeStamp;
  wheelPixels += delta * (e.deltaMode === 0 ? 1 : 40);
  const threshold = pan ? 32 : 50;
  if (Math.abs(wheelPixels) < threshold) return;
  const direction = Math.sign(wheelPixels);
  wheelPixels = 0;
  let steps = direction;
  if (!pan) {
    const n = sizes[period];
    const next = levels[levels.indexOf(n) + direction];
    if (!next) return;
    const rect = curve.querySelector('.trend').getBoundingClientRect();
    const x = Math.min(.999999,Math.max(0,(e.clientX - rect.left) / rect.width));
    // 缩放前后，指针下的自然周期保持一致。右边界不能超过当前周期。
    steps = (next - 1 - Math.floor(x * next)) - (n - 1 - Math.floor(x * n));
    sizes[period] = next;
  }
  const candidate = shift(viewport.right, steps);
  const right = candidate > viewport.latest ? viewport.latest : candidate;
  if (pan && right === viewport.right) return;
  viewport.right = right;
  anchor = right === viewport.latest ? undefined : right;
  ++request;
  cancelAnimationFrame(scheduled);
  scheduled = requestAnimationFrame(() => loadEarnings().catch(err => toast(err.message,true)));
}

export function bindPeriods() {
  $('period-content').addEventListener('wheel', scrollChart, {passive:false});
  $('periods').onclick = e => {
    if (!e.target.dataset.period) return;
    if (period === e.target.dataset.period) return;
    period = e.target.dataset.period;
    move(anchor);
  };
  $('period-reset').onclick = () => move();
}
