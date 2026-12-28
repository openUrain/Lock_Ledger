import { $, esc } from './common.js';

const mask = '**********';
let hidden = false;

export function accountText(value) {
  return value ? (hidden ? mask : value) : '未关联账号';
}

// 两种文字共用同一格，切换可见内容时保留原来的度量和折行。
export function accountLabel(value) {
  if (!value) return '未关联账号';
  return `<span class="account-label" data-original="${esc(value)}"><span>${esc(accountText(value))}</span></span>`;
}

// 查询词也可能是账号的一部分。仅遮住按账号命中的查询，保留普通道具检索。
export function markAccountQuery(input, query, rows) {
  input.classList.toggle('account-query', !!query && rows.some(r => r.account?.toLowerCase().includes(query)));
}

export function bindPrivacy() {
  const button = $('privacy-toggle');
  button.onclick = () => {
    hidden = !hidden;
    document.body.classList.toggle('private', hidden);
    button.setAttribute('aria-pressed', String(hidden));
    button.title = hidden ? '显示账号' : '隐藏账号';
    button.setAttribute('aria-label', button.title);
    for (const label of document.querySelectorAll('.account-label')) {
      label.firstElementChild.textContent = accountText(label.dataset.original);
    }
    for (const select of [$('inv-account'), $('buy-account')]) {
      select.title = '';
      for (const option of select.options) {
        if (option.value) option.textContent = accountText(option.value);
      }
      const text = select.querySelector('selectedcontent');
      if (text) text.textContent = select.selectedOptions[0]?.text || '';
    }
  };
  for (const event of ['copy','cut','dragstart']) {
    document.addEventListener(event, e => {
      if (hidden && e.target.matches('#acc-id, .account-query')) e.preventDefault();
    }, true);
  }
}
