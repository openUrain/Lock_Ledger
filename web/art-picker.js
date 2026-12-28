import { accountText } from './privacy.js';
import { $, esc, openModal, closeModal, toast } from './common.js';
import { prepareArt, chosen, automatic, findArt, thumbnail, readScope, saveChoice } from './art.js';

const perPage = 32;
const scopeName = ([account, server]) => accountText(account) + ' · ' + (server || '未指定区服');
const arrow = '<svg class="art-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="m8 5 5 5-5 5"/></svg>';
const tick = '<svg class="art-check" viewBox="0 0 20 20" aria-hidden="true"><path d="m4 10 4 4 8-8"/></svg>';

function stateText(match) {
  if (match.manual) return '手动选择';
  if (match.state === 'multiple') return `${match.count} 个候选`;
  if (!match.icon) return '未匹配';
  return match.route + '匹配';
}

export function bindArtPicker() {
  const dialog = $('modal-art'), search = $('art-search'), list = $('art-list');
  let item, contexts, scope, current, results, shown, lastIndex;

  function header(title, scopeLine, result) {
    $('art-title').textContent = title;
    $('art-overview').innerHTML = `${result ? thumbnail(result) : ''}
      <span><b>${esc(item)}</b><small>${esc(scopeLine)}</small></span>`;
    dialog.querySelector('.modal-body').scrollTop = 0;
    list.scrollTop = 0;
  }

  function showGroup() {
    scope = null;
    $('art-back').hidden = $('art-chooser').hidden = $('art-reset').hidden = true;
    $('art-hint').textContent = '选择账号和区服，单独更换这组记录的图片。';
    header('各账号的图标', `共 ${contexts.length} 组账号和区服`);
    $('art-caption').textContent = '账号与区服';
    list.innerHTML = contexts.map((pair, i) => {
      const entry = chosen(item, ...pair);
      const info = entry.icon ? `${stateText(entry)} · ${entry.name}  #${entry.icon}` : stateText(entry);
      return `<button class="art-option" data-context="${i}" type="button">
        ${thumbnail(entry)}<span><b>${esc(scopeName(pair))}</b><small>${esc(info)}</small></span>${arrow}</button>`;
    }).join('');
    if (!dialog.open) openModal(dialog.id);
    list.children[lastIndex || 0]?.focus({ preventScroll: true });
  }

  function showPicker(index) {
    lastIndex = index;
    scope = contexts[index];
    current = chosen(item, ...scope);
    $('art-back').hidden = contexts.length <= 1;
    $('art-chooser').hidden = false;
    $('art-reset').hidden = !current.manual;
    $('art-hint').textContent = '只更换图片，保留记账名称和金额。';
    header('选择图标', scopeName(scope) + ' · ' + stateText(current), current);
    search.value = '';
    renderResults();
    if (!dialog.open) openModal(dialog.id);
    search.focus({ preventScroll: true });
  }

  function append() {
    list.querySelector('.art-more')?.remove();
    const end = Math.min(shown + perPage, results.length);
    let content = '';
    for (let i = shown; i < end; i++) {
      const option = results[i];
      const same = current.icon === option.icon && current.name === option.name;
      const detail = [`图号 ${option.icon}`, ...(option.aliases || []).slice(0, 2)].join(' · ');
      content += `<button type="button" class="art-option" data-index="${i}" data-icon="${option.icon}"
          aria-pressed="${same}" ${same ? 'aria-label="' + esc(option.name) + '，当前图标"' : ''}>
          ${thumbnail(option)}<span><b>${esc(option.name)}</b><small>${esc(detail)}</small></span>${same ? tick : ''}
        </button>`;
    }
    shown = end;
    if (shown < results.length) content += '<button type="button" class="art-more">显示更多</button>';
    list.insertAdjacentHTML('beforeend', content);
  }

  function renderResults() {
    if (!scope) return;
    const query = search.value.trim();
    results = query ? findArt(query) : [...automatic(item).hits];
    if (!query && current.manual && !results.some(e => e.icon === current.icon && e.name === current.name)) {
      results.unshift(current);
    }
    $('art-caption').textContent = (query ? '离线搜索' : '匹配结果') + ' · ' + results.length;
    list.replaceChildren();
    list.scrollTop = 0;
    shown = 0;
    if (results.length) append();
    else {
      list.innerHTML = query
        ? '<p class="art-empty">没找到这个图标，试试完整名称或其他关键词。</p>'
        : '<p class="art-empty">没有自动匹配的图标。<br>在上方输入关键词，从离线库里选一张。</p>';
    }
  }

  async function commit(entry) {
    if (!scope || dialog.hasAttribute('aria-busy')) return;
    if (entry && entry.name === current.name && entry.icon === current.icon) return closeModal(dialog.id);
    dialog.setAttribute('aria-busy', 'true');
    try {
      await saveChoice(item, ...scope, entry);
      closeModal(dialog.id);
    } catch (error) {
      toast(error.message, true);
    } finally {
      dialog.removeAttribute('aria-busy');
    }
  }

  // 在捕获阶段拦截图标事件，不触发行选择、卖出操作或库存双击。
  document.addEventListener('click', async event => {
    const button = event.target.closest('button.item-art');
    if (!button) return;
    event.stopPropagation();
    if (dialog.open || !await prepareArt() || !button.isConnected) return;
    [item, contexts] = readScope(button);
    lastIndex = 0;
    if (contexts.length > 1) showGroup();
    else showPicker(0);
  }, true);
  document.addEventListener('dblclick', event => {
    if (event.target.closest('button.item-art')) event.stopPropagation();
  }, true);
  list.addEventListener('click', event => {
    const target = event.target.closest('button');
    if (!target || dialog.hasAttribute('aria-busy')) return;
    if (target.hasAttribute('data-context')) showPicker(Number(target.dataset.context));
    else if (target.hasAttribute('data-index')) commit(results[Number(target.dataset.index)]);
    else if (target.classList.contains('art-more')) {
      const next = shown;
      append();
      list.children[next]?.focus();
    }
  });
  search.addEventListener('input', e => { if (!e.isComposing) renderResults(); });
  search.addEventListener('compositionend', renderResults);
  dialog.addEventListener('keydown', event => {
    if (event.isComposing || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    const button = event.target.closest('#art-list button');
    if (event.target !== search && !button) return;
    event.preventDefault();
    if (event.key === 'ArrowDown') (button ? button.nextElementSibling : list.querySelector('button'))?.focus();
    else if (button) (button.previousElementSibling || (scope && search))?.focus?.();
  });
  $('art-back').addEventListener('click', () => { if (!dialog.hasAttribute('aria-busy')) showGroup(); });
  $('art-reset').addEventListener('click', () => commit(null));
}

