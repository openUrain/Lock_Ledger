import { $, META } from './common.js';
import { suggestions, optionLabel } from './art.js';

// 输入方式与字段是否可编辑分开判断，鼠标点输入框时仍有插入光标。
export function bindPickers() {
  const root = document.documentElement;
  document.addEventListener('pointerdown', () => root.classList.remove('keyboard'), true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Tab' || e.key.startsWith('Arrow') || ['Home', 'End', 'PageUp', 'PageDown'].includes(e.key)) {
      root.classList.add('keyboard');
    }
  }, true);
  bindItemPicker();
  document.querySelectorAll('select').forEach(control => {
    // 业务模块会替换整个选项列表，保留可省略的当前值容器，长账号不会挤掉箭头。
    if ('HTMLSelectedContentElement' in window) {
      const button = document.createElement('button');
      button.type = 'button';
      button.append(document.createElement('selectedcontent'));
      const attach = () => {
        if (control.firstElementChild !== button) control.prepend(button);
      };
      attach();
      new MutationObserver(attach).observe(control, { childList: true });
    }
    const tooltip = () => {
      const value = control.querySelector('selectedcontent') || control;
      control.title = value.scrollWidth > value.clientWidth ? control.selectedOptions[0]?.text || '' : '';
    };
    control.addEventListener('pointerenter', tooltip);
    control.addEventListener('focus', tooltip);
    control.addEventListener('change', tooltip);
  });
  document.querySelectorAll('.menu-wrap').forEach(bindMenuKeys);
}

function bindMenuKeys(wrap) {
  const trigger = wrap.querySelector('.menu-trigger');
  const items = [...wrap.querySelectorAll('.menu-item')];
  wrap.addEventListener('keydown', event => {
    const idx = items.indexOf(event.target);
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (trigger.disabled) return;
    event.preventDefault();
    if (trigger.getAttribute('aria-expanded') !== 'true') trigger.click();
    const last = items.length - 1;
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? last :
      event.key === 'ArrowDown' ? (idx + 1) % items.length : idx <= 0 ? last : idx - 1;
    items[next]?.focus();
  });
}

// 可自由输入的道具名不能用固定选项的 select。按需挂载候选，避免一次创建上万个 option。
function bindItemPicker() {
  const input = $('buy-item'), menu = $('item-menu'), list = $('item-list'), dialog = $('modal-buy');
  const chunk = 60;
  let matches = [], cursor = -1, rendered = 0, committing = false;
  const isOpen = () => input.getAttribute('aria-expanded') === 'true';
  const native = typeof menu.showPopover === 'function';
  if (!native) menu.hidden = true;

  function close() {
    if (!isOpen()) return;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    if (native) menu.hidePopover();
    else menu.hidden = true;
    list.replaceChildren();
    matches = [];
    rendered = 0;
    cursor = -1;
  }

  function position() {
    if (!isOpen()) return;
    const rect = input.getBoundingClientRect();
    const margin = 12, gap = 6, width = Math.min(innerWidth - margin * 2, Math.max(210, rect.width));
    const below = innerHeight - rect.bottom - gap - margin;
    const above = rect.top - margin - gap;
    const up = below < 210 && above > below;
    list.style.maxHeight = Math.max(36, Math.min(260, (up ? above : below) - 56)) + 'px';
    menu.style.width = width + 'px';
    menu.style.left = Math.max(margin, Math.min(rect.left, innerWidth - margin - width)) + 'px';
    menu.style.top = (up ? Math.max(margin, rect.top - gap - menu.offsetHeight) : rect.bottom + gap) + 'px';
  }

  function appendChunk() {
    const fragment = document.createDocumentFragment();
    const end = Math.min(matches.length, rendered + chunk);
    while (rendered < end) {
      const item = document.createElement('div');
      item.id = 'item-suggestion-' + rendered;
      item.className = 'menu-item';
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', 'false');
      item.setAttribute('aria-setsize', matches.length);
      item.setAttribute('aria-posinset', rendered + 1);
      item.dataset.index = rendered;
      item.innerHTML = optionLabel(matches[rendered++]);
      fragment.append(item);
    }
    list.append(fragment);
  }

  function suggest() {
    if (!dialog.open || input.disabled || document.activeElement !== input) return close();
    const query = input.value.trim();
    matches = suggestions(query, META?.item_names || []);
    if (!matches.length) return close();
    $('item-hint').textContent = query ? '道具建议' : '历史道具';
    $('item-keep').hidden = !query;
    input.removeAttribute('aria-activedescendant');
    cursor = -1;
    rendered = 0;
    list.replaceChildren();
    appendChunk();
    list.scrollTop = 0;
    if (!isOpen()) {
      input.setAttribute('aria-expanded', 'true');
      if (native) menu.showPopover();
      else menu.hidden = false;
    }
    position();
  }

  function commit(index) {
    if (!isOpen() || !matches[index]) return;
    input.value = matches[index].value;
    close();
    input.focus({ preventScroll: true });
    input.setSelectionRange(input.value.length, input.value.length);
    committing = true;
    try {
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    } finally { committing = false; }
  }

  list.addEventListener('scroll', () => {
    if (isOpen() && rendered < matches.length && list.scrollTop + list.clientHeight >= list.scrollHeight - 80) appendChunk();
  });
  menu.addEventListener('mousedown', e => e.preventDefault());
  $('item-keep').addEventListener('click', () => {
    close();
    $('buy-price').focus();
  });
  list.addEventListener('click', e => {
    const option = e.target.closest('[role="option"]');
    if (option) commit(Number(option.dataset.index));
  });
  input.addEventListener('click', suggest);
  input.addEventListener('input', e => { if (!committing && !e.isComposing) suggest(); });
  input.addEventListener('compositionstart', close);
  input.addEventListener('compositionend', suggest);
  input.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Escape' && isOpen()) {
      e.stopPropagation();
      e.preventDefault();
      close();
    } else if (e.key === 'Enter' && isOpen() && cursor >= 0) {
      e.preventDefault();
      commit(cursor);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!isOpen()) suggest();
      if (!isOpen()) return;
      e.preventDefault();
      list.children[cursor]?.setAttribute('aria-selected', 'false');
      cursor = e.key === 'ArrowDown' ? Math.min(cursor + 1, matches.length - 1) : Math.max(cursor - 1, 0);
      if (cursor >= rendered) appendChunk();
      const selected = list.children[cursor];
      selected.setAttribute('aria-selected', 'true');
      input.setAttribute('aria-activedescendant', selected.id);
      selected.scrollIntoView({ block: 'nearest' });
    }
  });
  input.addEventListener('blur', close);
  window.addEventListener('opencontextmenu', close);
  dialog.addEventListener('close', close);
  dialog.addEventListener('animationend', position);
  dialog.querySelector('.modal-body').addEventListener('scroll', close);
  window.addEventListener('resize', close);
}
