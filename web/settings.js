import { $, api as request, loadSettings } from './common.js';
import { applyDisplay, defaults, tones } from './appearance.js';

let api, current, saving = Promise.resolve();
const fontSlots = ['unified', 'chinese', 'latin', 'digits'];
const all = query => document.querySelectorAll('.prefs ' + query);

// 用小幅账本示意图对照两种主题与两种关闭方式。
function illustration(type) {
  const close = type === 'tray' || type === 'exit';
  const svg = `<svg class="scene" viewBox="0 0 200 112" aria-hidden="true">
    <rect width="200" height="112" rx="11" fill="var(--sky)"/>
    <circle cx="${type === 'dark' ? 28 : 167}" cy="24" r="13" fill="var(--sun)"/>
    <path fill="var(--far)" d="M0 65Q24 37 68 63T150 56Q170 41 200 45V103H0Z"/>
    <path fill="var(--near)" d="M0 80Q34 60 83 76T200 63V102H0Z"/>
    <path fill="var(--bar)" d="M0 94h200v7q0 11-11 11H11Q0 112 0 101Z"/>
    <path d="M89 103h1m9 0h1m9 0h1m70 0h9" stroke="var(--faint)" stroke-width="5" stroke-linecap="round"/>
    <g transform="translate(${close ? 39 : 45} 13)">
      <rect y="4" width="110" height="72" rx="7" fill="#142b49" opacity=".13"/>
      <rect width="110" height="72" rx="7" fill="var(--paper)"/>
      <path d="M19 0v72M19 15h91" stroke="var(--rule)" stroke-width="1.6"/>
      <rect x="5" y="5" width="9" height="9" rx="3" fill="var(--strong)"/>
      <path d="M8 24h3m-3 11h3m-3 11h3m-3 11h3M28 8h19m48 0h7" stroke="var(--faint)" stroke-width="4" stroke-linecap="round"/>
      <path d="M30 26h16m12 0h11m12 0h15" stroke="var(--highlight)" stroke-width="8" stroke-linecap="round"/>
      <path d="M29 40h33m-33 11h44m-44 11h37" stroke="var(--rule)" stroke-width="5" stroke-linecap="round"/>
      <path d="M87 40h12m-12 11h12m-12 11h12" stroke="var(--strong)" stroke-linecap="round" stroke-width="4"/>
    </g>
    ${type === 'tray' ? '<path d="M153 56q15 7 14 31m-6-6 6 7 6-7" fill="none" stroke="var(--arrow)" stroke-linecap="round" stroke-linejoin="round" stroke-width="3"/><rect x="161" y="97" width="12" height="12" rx="4" fill="var(--arrow)"/><path d="M165 100v6h4" fill="none" stroke="white" stroke-width="1.5"/>' : ''}
    ${type === 'exit' ? '<circle cx="146" cy="17" r="11" fill="#de6973"/><path d="M142 13l8 8m0-8-8 8" stroke="white" stroke-width="2.3" stroke-linecap="round"/>' : ''}
  </svg>`;
  return svg;
}

let catalogTimer;
let catalogRequest = 0;

function stopCatalog() {
  clearTimeout(catalogTimer);
  catalogRequest++;
}

function renderCatalog({jobs, version, count, iconCount}) {
  const job = jobs.catalog;
  const data = JSON.parse(job.info || '{}');
  const time = data.catalogTime || job.success;
  // 首次同步尚未生成目录时，客户端保留本地数据，允许稍后再查。
  let message = job.success ? '已同步' : '正在使用内置数据';
  if (job.progress) message = '正在检查更新…';
  else if (job.error?.includes('目录同步中')) message = '道具图标正在同步，请稍后再检查。';
  else if (job.error || data.catalogStatus?.includes('失败')) message = '暂时无法更新，仍可使用本地数据。';
  else if (data.catalogStatus && data.catalogStatus !== '已更新') message = '正在检查新道具，当前显示上次结果。';
  $('catalog-status').textContent = !job.progress && !job.error && data.noticeError ? data.noticeError : message;
  $('catalog-version').textContent = 'V' + version;
  $('catalog-count').textContent = count.toLocaleString('zh-CN') + ' 件 · ' + iconCount.toLocaleString('zh-CN') + ' 个图标';
  $('catalog-time').textContent = time ? new Date(time * 1000).toLocaleString('zh-CN', {hour12:false}) : '尚未同步';
  $('catalog-added').textContent = data.added ?? '—';
  $('catalog-icons').textContent = data.newIcons ?? '—';
  $('catalog-refresh').disabled = !!job.progress;
}

// 设置在桌面端是独立窗口，只在查看「道具图标」时跟进同步进度。
async function loadCatalog(manual = false) {
  stopCatalog();
  const id = catalogRequest;
  try {
    if (manual) {
      $('catalog-refresh').disabled = true;
      $('catalog-status').textContent = '正在检查更新…';
      await request('/api/market', 'POST', {action:'refresh', scope:'catalog', manual:true});
      if (id !== catalogRequest) return;
    }
    const status = await request('/api/market/activity');
    if (id !== catalogRequest) return;
    renderCatalog(status);
    catalogTimer = setTimeout(loadCatalog, status.jobs.catalog.progress ? 1500 : 5000);
  } catch {
    if (id !== catalogRequest) return;
    $('catalog-status').textContent = '暂时无法获取更新状态，请稍后重试。';
    $('catalog-refresh').disabled = false;
  }
}

function pane(name) {
  for (const button of all('[data-pane]')) {
    const active = name === button.dataset.pane;
    button.setAttribute('aria-current', String(active));
    $(button.dataset.pane).hidden = !active;
  }
  document.querySelector('.prefs-content').scrollTop = 0;
  if (name === 'catalog') loadCatalog();
  else stopCatalog();
}

function render(state) {
  current = state;
  const v = { ...defaults, ...state.appearance };
  applyDisplay(state);
  for (const b of all('[data-close-mode]')) {
    b.disabled = !state.tray;
    b.setAttribute('aria-pressed', String(state.close_confirmed && state.close_to_tray === (b.dataset.closeMode === 'tray')));
  }
  $('close-hint').textContent = !state.tray ? '系统托盘暂不可用。' :
    !state.close_confirmed ? '首次关闭时会询问，也可以在这里提前选好。' :
    state.close_to_tray ? '双击托盘图标或桌面快捷方式即可重新打开账本。' : '点击关闭按钮后退出账本。';
  for (const b of all('[data-font-mode]')) b.setAttribute('aria-pressed', String(v.separate === (b.dataset.fontMode === 'separate')));
  for (const key of fontSlots) {
    const input = $(key);
    input.disabled = key !== 'unified' && !v.separate;
    input.value = v[key];
    if (input.selectedIndex < 0) input.selectedIndex = 0;
  }
  for (const b of all('[data-swatch]')) {
    const tone = b.dataset.swatch;
    b.style.setProperty('--swatch', tones[tone][state.light ? 1 : 2]);
    b.setAttribute('aria-pressed', String(v[b.parentNode.id] === tone));
  }
}

function showError(message) {
  $('prefs-error').hidden = !message;
  $('prefs-error').textContent = message;
}

function change(patch) {
  showError('');
  if (!api) {
    const { light = current.light, ...appearance } = patch;
    return render({ ...current, light, appearance: { ...current.appearance, ...appearance } });
  }
  saving = saving.then(() => api.change(patch)).then(render).catch(async () => {
    render(await api.read_settings().catch(() => current));
    showError('未能保存设置，请检查账本目录的写入权限。');
  });
}

function populateFonts({ chinese, latin }) {
  const combined = [...new Set([...chinese, ...latin])];
  for (const key of fontSlots) {
    const names = key === 'chinese' ? chinese : key === 'unified' ? combined : latin;
    const select = $(key);
    for (const name of names) {
      const option = new Option(name, name);
      option.style.fontFamily = JSON.stringify(name) + ', var(--ui-font)';
      select.add(option);
    }
    select.onchange = () => change({ [key]: select.value });
  }
  render(current);
}

async function close() {
  await saving;
  if (api) api.control('close');
  else $('modal-settings').close();
}

function setup() {
  for (const b of all('[data-pane]')) b.onclick = () => pane(b.dataset.pane);
  for (const b of all('[data-theme], [data-close-mode]')) {
    const { theme, closeMode } = b.dataset;
    b.insertAdjacentHTML('afterbegin', illustration(theme || closeMode));
    b.onclick = () => change(theme ? { light: theme === 'light' } : { close_to_tray: closeMode === 'tray' });
  }
  for (const b of all('[data-font-mode]')) b.onclick = () => change({ separate: b.dataset.fontMode === 'separate' });
  for (const key of ['profit', 'loss']) {
    for (const [tone, [name]] of Object.entries(tones)) {
      const b = document.createElement('button');
      b.dataset.swatch = tone;
      b.setAttribute('aria-label', name + '色');
      b.onclick = () => change({ [key]: tone });
      $(key).append(b);
    }
  }
  $('reset-fonts').onclick = () => change({ unified: '', separate: false, chinese: '', latin: '', digits: '' });
  $('reset-colors').onclick = () => change({ profit: defaults.profit, loss: defaults.loss });
  $('catalog-refresh').onclick = () => loadCatalog(true);
  $('prefs-close').onclick = close;
  $('prefs-min').hidden = !api;
  document.querySelector('[data-pane="general"]').hidden = !api;
  pane('appearance');
  if (!api) return;
  $('prefs-min').onclick = () => api.control('minimize');
  document.querySelector('.prefs-bar').onmousedown = e => {
    if (e.button === 0 && !e.target.closest('button')) api.control('drag');
  };
  document.addEventListener('pointerdown', () => document.documentElement.classList.remove('keyboard'), true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') close();
    if (e.key === 'Tab' || e.key.startsWith('Arrow')) document.documentElement.classList.add('keyboard');
  });
  document.addEventListener('contextmenu', e => e.preventDefault());
  window.chrome.webview.addEventListener('message', e => {
    if (e.data?.preferences) render(e.data.preferences);
  });
}

export async function openBrowserSettings() {
  const dialog = $('modal-settings');
  if (!dialog.childElementCount) {
    const sheet = document.createElement('link');
    sheet.rel = 'stylesheet';
    sheet.href = 'settings.css';
    document.head.append(sheet);
    const html = await (await fetch('settings.html')).text();
    dialog.append(new DOMParser().parseFromString(html, 'text/html').querySelector('.prefs'));
    setup();
    dialog.addEventListener('close', stopCatalog);
    const settings = loadSettings();
    render({ light: settings.theme === 'light', appearance: settings.appearance });
    populateFonts({ chinese: ['Microsoft YaHei UI', 'SimSun', 'KaiTi', 'Noto Sans SC', 'Noto Serif SC'],
      latin: ['Segoe UI', 'Arial', 'Georgia', 'Consolas', 'Times New Roman'] });
  }
  pane('appearance');
  dialog.showModal();
}

async function boot() {
  api = window.pywebview.api;
  setup();
  render(await api.read_settings());
  try {
    populateFonts(await api.fonts());
  } catch { showError('读取系统字体失败，请重新打开设置。'); }
  document.documentElement.dataset.ready = 'true';
}

if (location.pathname === '/settings.html') {
  if (window.pywebview?.api?.read_settings) boot();
  else window.addEventListener('pywebviewready', boot, { once: true });
}
