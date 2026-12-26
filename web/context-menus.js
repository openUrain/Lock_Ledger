import { toast } from './common.js';
import { closeMenus } from './transfer.js';
import { tagOptions } from './server-tags.js';

const editable = 'input:is([type=text], [type=search], [type=number], [type=date], :not([type])):enabled, textarea:enabled';
const label = '[data-server-tag]';
let opened;
let lastEdit;
let initialValue = '';

function textOptions(input) {
  const writable = !input.readOnly;
  const date = input.type === 'date';
  const ownHistory = writable && lastEdit?.input === input && lastEdit.value === input.value;
  const hasText = !!input.value;
  const selected = date ? hasText : (input.selectionStart == null
    ? !!window.getSelection()?.toString() || document.queryCommandEnabled('copy')
    : input.selectionEnd > input.selectionStart);
  const setDate = value => {
    if (value && (!/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(Date.parse(value)) ||
        new Date(value).toISOString().slice(0, 10) !== value)) {
      toast('请粘贴年-月-日格式的有效日期。', true);
      return;
    }
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  };

  // 编辑动作只作用于当前输入框。打开菜单不读剪贴板，用户选中粘贴时才读取。
  async function edit(command) {
    if (document.activeElement !== input) return;
    try {
      if (command === 'paste') {
        const before = input.value;
        const value = await navigator.clipboard.readText();
        if (document.activeElement !== input || input.value !== before || !value) return;
        if (date) return setDate(value.trim());
        if (!document.execCommand('insertText', false, value)) throw new Error();
      } else if (date) {
        const before = input.value;
        if (['copy', 'cut'].includes(command)) await navigator.clipboard.writeText(before);
        if (document.activeElement === input && input.value === before &&
            ['delete', 'cut'].includes(command)) setDate('');
      } else if (command === 'selectAll') {
        input.select();
      } else if (!document.execCommand(command)) {
        throw new Error();
      }
    } catch {
      toast(command === 'paste' ? '无法读取剪贴板，请按 Ctrl+V 粘贴。' : '当前操作无法完成，请使用键盘快捷键。', true);
    }
  }

  const actions = [
    ['undo', '撤销', 'Ctrl+Z', ownHistory && input.value !== lastEdit.start && document.queryCommandEnabled('undo')],
    ['redo', '重做', 'Ctrl+Y', ownHistory && document.queryCommandEnabled('redo')],
    ['cut', '剪切', 'Ctrl+X', writable && selected, true],
    ['copy', '复制', 'Ctrl+C', selected],
    ['paste', '粘贴', 'Ctrl+V', writable],
    ['delete', '删除', 'Del', writable && selected],
    ['selectAll', '全选', 'Ctrl+A', hasText, true],
  ];
  return {
    kind: 'edit', title: '编辑文本',
    items: actions.filter(([cmd]) => !date || !['undo', 'redo', 'selectAll'].includes(cmd))
      .map(([cmd, name, shortcut, enabled, separator], i) => ({
        name, shortcut, separator: i && separator, disabled: !enabled, run: () => edit(cmd),
      })),
  };
}

function dismiss() {
  if (!opened) return;
  const { menu, owner } = opened;
  opened = null;
  if (owner.matches(label)) owner.removeAttribute('aria-expanded');
  menu.remove();
}

function open(owner, point) {
  dismiss();
  closeMenus();
  window.dispatchEvent(new Event('opencontextmenu'));
  const tag = owner.matches(label);
  if (!tag && owner !== document.activeElement) owner.focus({ preventScroll: true });
  const { title, kind, items } = tag ? tagOptions(owner) : textOptions(owner);
  const menu = document.createElement('div');
  menu.className = 'dropdown context-menu';
  menu.id = 'context-menu';
  menu.dataset.kind = kind;
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', title);
  if (tag) {
    owner.setAttribute('aria-expanded', 'true');
    const heading = document.createElement('div');
    heading.className = 'menu-hint';
    heading.textContent = title;
    menu.append(heading);
  }
  for (const item of items) {
    if (item.separator) menu.append(document.createElement('hr'));
    const button = document.createElement('button');
    button.type = 'button';
    button.tabIndex = -1;
    button.className = 'menu-item';
    button.disabled = !!item.disabled;
    button.setAttribute('role', item.tone ? 'menuitemradio' : 'menuitem');
    if (item.tone) {
      button.dataset.tone = item.tone;
      button.setAttribute('aria-checked', String(item.checked));
      const chip = document.createElement('i');
      chip.setAttribute('aria-hidden', 'true');
      button.append(chip);
    }
    if (item.tone) button.setAttribute('aria-label', item.name);
    else button.append(item.name);
    if (item.shortcut) {
      const shortcut = document.createElement('kbd');
      shortcut.textContent = item.shortcut;
      shortcut.setAttribute('aria-hidden', 'true');
      button.append(shortcut);
    }
    button.addEventListener('click', event => {
      event.stopPropagation();
      dismiss();
      if (owner.isConnected) item.run();
    });
    menu.append(button);
  }

  // 用浮层保持在模态窗口之上，菜单按钮不夺走输入焦点或选区。
  menu.addEventListener('mousedown', event => event.preventDefault());
  menu.addEventListener('pointermove', () => mark(null));
  if (menu.showPopover) menu.popover = 'manual';
  (owner.closest('dialog[open]') || document.body).append(menu);
  menu.showPopover?.();
  const anchor = owner.getBoundingClientRect();
  const { width, height } = menu.getBoundingClientRect();
  // 把选色板放在名称一侧，便于直接比对当前标签与色板。
  const x = tag ? (anchor.right + width + 18 <= innerWidth ? anchor.right + 6 : anchor.left - width - 6)
                : point?.clientX ?? anchor.left;
  const y = point?.clientY ?? anchor.bottom;
  const top = tag ? anchor.top - 6 : (y + height + 12 <= innerHeight ? y : (point?.clientY ?? anchor.top) - height);
  menu.style.left = Math.max(12, Math.min(x, innerWidth - width - 12)) + 'px';
  menu.style.top = Math.max(12, Math.min(top, innerHeight - height - 12)) + 'px';
  const buttons = [...menu.querySelectorAll('button:enabled')];
  opened = { menu, owner, buttons, current: null };
  if (!point) mark(buttons.find(el => el.getAttribute('aria-checked') === 'true') || buttons[0]);
}

function mark(button) {
  if (!opened || opened.current === button) return;
  opened.current?.classList.remove('current');
  opened.current = button;
  if (button) {
    button.classList.add('current');
    button.scrollIntoView({ block: 'nearest' });
  }
}

function ownerFor(target) {
  return target.closest(label + ', ' + editable) ||
    (target.matches('tbody') && target.querySelector('tr.selected ' + label));
}

export function bindContextMenus() {
  // Chromium 的编辑历史会跨输入框。仅在最近编辑的字段中提供撤销和重做。
  document.addEventListener('focusin', ({ target }) => {
    if (target.matches(editable)) initialValue = target.value;
  });
  document.addEventListener('input', event => {
    const input = event.target;
    if (!input.matches(editable)) return;
    if (!event.inputType) { lastEdit = null; return; }
    const start = lastEdit?.input === input ? lastEdit.start : initialValue;
    lastEdit = { input, start, value: input.value };
  }, true);
  document.addEventListener('contextmenu', event => {
    event.preventDefault();
    if (opened?.menu.contains(event.target)) return;
    const owner = ownerFor(event.target);
    if (owner) open(owner, event.clientX || event.clientY ? event : null);
    else dismiss();
  });
  document.addEventListener('pointerdown', e => {
    if (!opened?.menu.contains(e.target)) dismiss();
  }, true);
  document.addEventListener('keydown', e => {
    if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
      const owner = ownerFor(e.target);
      if (owner) {
        e.preventDefault();
        e.stopPropagation();
        open(owner);
      }
      return;
    }
    if (!opened) return;
    const { buttons, current } = opened;
    const index = buttons.indexOf(current);
    const last = buttons.length - 1;
    const grid = opened.menu.dataset.kind === 'tags';
    const horizontal = grid && ['ArrowLeft', 'ArrowRight'].includes(e.key);
    if (!horizontal && !['ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter', ' ', 'Escape'].includes(e.key)) {
      if (!['Control', 'Alt', 'Shift', 'Meta'].includes(e.key)) dismiss();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    if (e.key === 'Escape') dismiss();
    else if (e.key === 'Enter' || e.key === ' ') current?.click();
    else if (buttons.length) {
      const step = grid && !horizontal ? 5 : 1;
      const back = e.key === 'ArrowUp' || e.key === 'ArrowLeft';
      const next = e.key === 'Home' ? 0 : e.key === 'End' ? last :
        back ? (index <= 0 ? last : Math.max(0, index - step)) :
        (index < 0 || index === last ? 0 : Math.min(last, index + step));
      mark(buttons[next]);
    }
  }, true);
  document.addEventListener('scroll', e => {
    if (opened && !opened.menu.contains(e.target)) dismiss();
  }, true);
  document.addEventListener('close', e => {
    if (opened && e.target.contains(opened.menu)) dismiss();
    if (lastEdit && e.target.contains(lastEdit.input)) lastEdit = null;
  }, true);
  window.addEventListener('blur', dismiss);
  window.addEventListener('resize', dismiss);
}
