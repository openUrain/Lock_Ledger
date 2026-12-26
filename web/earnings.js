import { $, api, fmt, fmtProfit, toast } from './common.js';
import { profitClass } from './appearance.js';

let period = 'month';
let anchor;
let request = 0;
const units = { day: '今日', week: '本周', month: '本月', quarter: '本季' };
const money = cents => fmt(cents / 100);

function label(result) {
  const [year, month, day] = result.start.split('-').map(Number);
  if (period === 'quarter') return year + ' 年第 ' + Math.ceil(month / 3) + ' 季度';
  if (period === 'week') return result.start.replaceAll('-', '.') + ' – ' + result.end.replaceAll('-', '.');
  return year + ' 年 ' + month + ' 月' + (period === 'day' ? ' ' + day + ' 日' : '');
}

function tick(day, i) {
  if (period === 'week') return '周' + '一二三四五六日'[i];
  if (period === 'day') return day.slice(5);
  if (period === 'quarter') return Number(day.slice(5, 7)) + '月';
  return Number(day.slice(-2));
}

function graph(points) {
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
  const bars = Object.entries(points).map(([day, value], i) => {
    const info = (period === 'quarter' ? day.slice(0, 7) : day) + '　' + fmtProfit(value / 100) + ' 元';
    const style = 'top:' + Math.min(y(value), y(0)) + '%;height:' + Math.abs(y(value) - y(0)) + '%';
    return '<div class="trend-cell" tabindex="0" aria-label="' + info + '">' +
      '<span class="trend-bar ' + profitClass(value) + '" style="' + style + '"></span>' +
      '<small>' + tick(day, i) + '</small></div>';
  }).join('');
  return '<div class="curve"><div class="curve-head"><h2>收益趋势</h2>' +
    '<span id="read-point" aria-live="polite">单位　元</span></div>' +
    '<div class="trend">' + guides + bars + '</div></div>';
}

export async function loadEarnings() {
  const id = ++request;
  const data = await api('/api/earnings?period=' + period + (anchor ? '&anchor=' + anchor : ''));
  if (id !== request) return;
  $('period-label').textContent = label(data);
  $('period-reset').textContent = units[period];
  $('period-reset').disabled = !data.next;
  for (const btn of $('periods').children) btn.setAttribute('aria-pressed', btn.dataset.period === period);
  for (const [button, next] of [['earlier', data.previous], ['later', data.next]]) {
    $(button).disabled = !next;
    $(button).onclick = () => move(next);
  }
  $('period-content').innerHTML = '<div class="income-summary"><div class="net-result">' +
    '<span>实际收益（元）</span><strong class="' + profitClass(data.profit) + '">' + fmtProfit(data.profit/100) +
    '</strong><small>已扣手续费　' + money(data.fee) + ' 元</small></div><dl>' +
    [['买入总额', money(data.bought)], ['卖出总额', money(data.sold)], ['交易笔数', data.count + ' 笔'],
     ['买入数量', data.buyQty + ' 件'], ['卖出数量', data.sellQty + ' 件'], ['卖出净收入', money(data.sold-data.fee)]]
      .map(([key, value]) => '<div><dt>' + key + '</dt><dd>' + value + '</dd></div>').join('') +
    '</dl></div>' + graph(data.points) +
    '<div class="fineprint">按卖出日期归属收益，按买入和卖出流水逐条计数。跨批次卖出按对应批次分列。</div>';
  for (const node of document.querySelectorAll('.trend-cell')) {
    node.onmouseenter = node.onfocus = () => $('read-point').textContent = node.getAttribute('aria-label');
    node.onmouseleave = node.onblur = () => $('read-point').textContent = '单位　元';
  }
}

function move(day) {
  anchor = day;
  loadEarnings().catch(e => toast(e.message, true));
}

export function bindPeriods() {
  $('periods').onclick = e => {
    if (!e.target.dataset.period) return;
    period = e.target.dataset.period;
    move();
  };
  $('period-reset').onclick = () => move();
}
