import { $, api, esc, toast } from './common.js';
import { ArtIndex, normalize } from './art-index.js';

let library;
let loading;
let overrides = new Map();
let revision = 0;
const keyFor = (item, account, server) => JSON.stringify([item, account || '', server || '']);

export async function reloadChoices() {
  const request = ++revision;
  const rows = await api('/api/art/choices');
  if (request !== revision) return;
  overrides = new Map(rows.map(r => [keyFor(r.item, r.account, r.server), { name: r.label, icon: r.icon }]));
}

export function refreshArt() {
  library = null;
  loading = null;
  return prepareArt().then(repaintArt);
}

export function prepareArt() {
  if (library) return Promise.resolve(true);
  if (!loading) {
    loading = Promise.all([api('/art-names.json'), api('/api/market/art').catch(() => []), reloadChoices()]).then(([rows, extra]) => {
      const live = new Map(extra.map(row => [row[0], row]));
      for (const [name, , aliases] of rows) {
        const entry = live.get(name);
        if (entry) entry[2] = [...new Set([...entry[2], ...aliases])];
      }
      library = new ArtIndex([...extra, ...rows.filter(r => !live.has(r[0]))]);
      return true;
    }).catch(() => {
      loading = null;
      toast('无法读取离线图标包。仍可继续记账，请检查程序目录。', true);
      return false;
    });
  }
  return loading;
}

export function automatic(item) {
  return library?.resolve(item) || { hits: [], route: '' };
}

export function findArt(query) {
  return library?.search(query, true) || [];
}

export function chosen(item, account, server) {
  const manual = overrides.get(keyFor(item, account, server));
  if (manual) return { ...manual, manual: true, state: 'picked' };
  const { hits, route } = automatic(item);
  if (hits.length === 1) return { ...hits[0], state: 'auto', route };
  return { state: hits.length ? 'multiple' : 'empty', count: hits.length };
}

export async function saveChoice(item, account, server, entry) {
  const key = keyFor(item, account, server);
  const payload = { item, account, server, icon: entry?.icon ?? null, label: entry?.name };
  await api('/api/art/choose', 'POST', payload);
  revision++;
  if (entry) overrides.set(key, { name: entry.name, icon: entry.icon });
  else overrides.delete(key);
  repaintArt();
}

function groupArt(item, contexts) {
  const seen = new Set(), examples = [];
  for (const [account, server] of contexts) {
    const result = chosen(item, account, server);
    const id = library?.sameImage.get(result.icon) || result.icon || result.state;
    if (seen.has(id)) continue;
    seen.add(id);
    examples.push(result);
    if (examples.length === 2) break;
  }
  return examples.length === 2 ? { state: 'stack', examples } : examples[0] || { state: 'empty' };
}

// 每次只读当前渲染批次所需的图号。重复图号共享一次本机请求，图片只来自本机 SQLite。
const cache = new Map(), inFlight = new Map();
let queued = false;
async function fetchChunk(ids) {
  const { images } = await api('/api/art/images', 'POST', { ids });
  for (const id of ids) {
    if (images[id]) cache.set(id, 'data:image/png;base64,' + images[id]);
  }
  while (cache.size > 384) cache.delete(cache.keys().next().value);
}

function loadImages() {
  queued = false;
  const nodes = Array.from(document.querySelectorAll('img[data-art]:not([src]):not([data-loading])'));
  const ids = [...new Set(nodes.map(node => Number(node.dataset.art)).filter(id => !cache.has(id) && !inFlight.has(id)))];
  for (let start = 0; start < ids.length; start += 100) {
    const batch = ids.slice(start, start + 100);
    const work = fetchChunk(batch).catch(() => {
      toast('读取本地图标失败，重新打开此页可重试。', true);
    }).finally(() => batch.forEach(id => inFlight.delete(id)));
    for (const id of batch) inFlight.set(id, work);
  }
  for (const node of nodes) {
    const id = Number(node.dataset.art);
    const attach = () => {
      if (!node.isConnected) return;
      delete node.dataset.loading;
      if (cache.has(id)) node.src = cache.get(id);
      else node.replaceWith(placeholder());
    };
    if (inFlight.has(id)) {
      node.dataset.loading = '';
      inFlight.get(id).then(attach);
    } else attach();
  }
}

const ghost = `<svg class="art-ghost" viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 8.2 4.4v9.2L12 21l-8.2-4.4V7.4L12 3zm0 9 8.2-4.6M12 12 3.8 7.4M12 12v9M8 5.2l8 4.5"/></svg>`;

function placeholder() {
  const holder = document.createElement('span');
  holder.innerHTML = ghost;
  return holder.firstElementChild;
}

function picture(result) {
  if (!result.icon) return ghost;
  const id = Number(result.icon);
  if (!queued) {
    queued = true;
    queueMicrotask(loadImages);
  }
  return `<img data-art="${id}" alt="" draggable="false">`;
}

export function thumbnail(result) {
  if (result.state === 'stack') {
    const [front, back] = result.examples;
    return `<span class="art-stack" aria-hidden="true"><span class="art-tile">${picture(back)}</span><span class="art-tile">${picture(front)}</span></span>`;
  }
  const extra = result.state === 'multiple' ? ' art-question' : '';
  return `<span aria-hidden="true" class="art-tile${extra}">${picture(result)}</span>`;
}

export function describe(entry) {
  if (entry.state === 'multiple') return `${entry.count} 个候选，点击选择图标`;
  if (entry.state === 'empty') return '未匹配，点击搜索离线图标';
  if (entry.state === 'stack') return '各账号或区服的图标不同';
  return `${entry.name}  #${entry.icon}`;
}

function button(item, contexts) {
  const result = groupArt(item, contexts);
  const scope = encodeURIComponent(JSON.stringify([item, contexts]));
  const action = contexts.length > 1 ? '按账号和区服查看' : '选择图标';
  return `<button type="button" class="item-art" data-scope="${scope}" data-state="${result.state}"
    aria-label="${esc(item)}，${action}" aria-haspopup="dialog"
    title="${esc(describe(result))} · ${action}">${thumbnail(result)}</button>`;
}

export function readScope(node) {
  return JSON.parse(decodeURIComponent(node.dataset.scope));
}

export function itemLabel(item, account, server, contexts = null, display = item) {
  const scopes = contexts || [[account || '', server || '']];
  return `<span class="art-label">${button(item, scopes)}<span>${esc(display)}</span></span>`;
}

export function repaintArt() {
  for (const node of document.querySelectorAll('.item-art')) {
    const active = node === document.activeElement;
    const holder = node.parentElement;
    node.outerHTML = button(...readScope(node));
    if (active) holder.querySelector('.item-art')?.focus({ preventScroll: true });
  }
}

export function suggestions(text, history) {
  const key = normalize(text);
  if (!key) return history.map(value => ({ value, history: true }));
  const direct = history.filter(name => normalize(name).includes(key));
  const entries = direct.map(value => ({ value, history: true }));
  if (!library) return entries;
  const known = new Set(history), seen = new Set(direct), other = [];
  for (const hit of library.search(text)) {
    // 魔盒简称也能查到已记过的全名。直接命中的历史名、简称查到的历史名均优先于新名称。
    if (seen.has(hit.name)) continue;
    seen.add(hit.name);
    const alias = hit.aliases.find((_, i) => hit.terms[i].includes(key)) || hit.aliases[0];
    const option = { value: hit.name, history: known.has(hit.name), alias };
    (option.history ? entries : other).push(option);
  }
  return entries.concat(other);
}

export function optionLabel(option) {
  const { value, history, alias } = option;
  const result = chosen(value, $('buy-account').value, $('buy-server').value);
  const secondary = result.name && value !== result.name ? result.name :
    result.state === 'multiple' ? '多种图标' : alias || '';
  return `${thumbnail(result)}<span class="suggest-name">${esc(value)}${secondary ? `<small>${esc(secondary)}</small>` : ''}</span><small>${history ? '历史' : '离线库'}</small>`;
}

