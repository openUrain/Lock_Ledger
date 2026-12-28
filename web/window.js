import { defaultsSaved } from './accounts.js';
import { columnsSaved } from './columns.js';
import { $, toast, loadSettings, closeModal } from './common.js';
import { applyDisplay } from './appearance.js';

// 窗口操作仅在桌面入口启用。浏览器共用同一份外观设置界面。
const WindowControls = (() => {
  const root = document.documentElement;
  const desktop = new URLSearchParams(location.search).get('desktop') === '1' && !!window.chrome?.webview;
  if (desktop) root.classList.add('desktop');
  let api = null;

  function setMaximized(value) {
    root.classList.toggle('maximized', value);
    const button = $('win-max');
    button.title = value ? '还原' : '最大化';
    button.setAttribute('aria-label', button.title);
  }

  // 所有窗口偏好按触发顺序保存，连续切换时不让较早的写入覆盖最新选择。
  let writing = Promise.resolve();
  function preferences(mode = null) {
    if (!desktop || !api) return;
    const collapsed = !!loadSettings().batchesCollapsed;
    const closeToTray = mode === null ? null : mode === 'tray';
    writing = writing.then(() => api.save_preferences(closeToTray, null, collapsed))
      .then(() => true)
      .catch(async () => {
        await sync().catch(() => {});
        toast('无法保存窗口设置，请检查账本目录是否可写。', true);
        return false;
      });
    return writing;
  }

  async function sync() {
    api = window.pywebview.api;
    const state = await api.window_state();
    setMaximized(state.maximized);
    root.classList.toggle('native-drag', state.native_drag);
    applyDisplay(state);
    window.dispatchEvent(new CustomEvent('batchvisibility', { detail: !!state.batches_collapsed }));
    root.classList.add('window-ready');
    if (state.askClose) askClose();
  }

  function askClose() {
    const dialog = $('modal-close');
    if (dialog.open) return;
    dialog.showModal();
    $('close-tray').focus({ preventScroll: true });
  }

  async function chooseClose(mode) {
    const dialog = $('modal-close');
    if (dialog.hasAttribute('aria-busy')) return;
    dialog.setAttribute('aria-busy', 'true');
    try {
      if (!await preferences(mode)) return;
      closeModal('modal-close');
      action('close');
    } finally {
      dialog.removeAttribute('aria-busy');
    }
  }

  function action(name) {
    if (name === 'close') return window.close();
    api?.window_action(name).catch(() => toast('窗口操作未完成，请重试。', true));
  }

  function connect() {
    $('btn-settings').addEventListener('click', async () => {
      try {
        if (desktop) await api.open_settings();
        else await (await import('./settings.js')).openBrowserSettings();
      } catch { toast('无法打开设置，请重试。', true); }
    });
    if (!desktop) return;
    window.addEventListener('batchpreference', () => preferences());
    $('win-min').addEventListener('click', () => action('minimize'));
    $('win-max').addEventListener('click', () => action('maximize'));
    $('win-close').addEventListener('click', async () => {
      await Promise.all([writing, columnsSaved(), defaultsSaved()]);
      action('close');
    });
    $('close-tray').addEventListener('click', () => chooseClose('tray'));
    $('close-exit').addEventListener('click', () => chooseClose('exit'));
    $('close-cancel').addEventListener('click', () => {
      if (!$('modal-close').hasAttribute('aria-busy')) closeModal('modal-close');
    });
    window.chrome.webview.addEventListener('message', event => {
      if (typeof event.data?.maximized === 'boolean') setMaximized(event.data.maximized);
      if (event.data?.preferences) applyDisplay(event.data.preferences);
      if (event.data?.askClose) askClose();
    });
    const bar = document.querySelector('.topbar');
    const draggable = e => !root.classList.contains('native-drag') && !e.target.closest('button');
    bar.addEventListener('mousedown', e => {
      if (e.button === 0 && draggable(e)) action('drag');
    });
    bar.addEventListener('dblclick', e => { if (draggable(e)) action('maximize'); });
    for (const side of ['n', 's', 'w', 'e', 'nw', 'ne', 'se', 'sw']) {
      const edge = document.createElement('div');
      edge.className = 'resize-edge ' + side;
      edge.addEventListener('mousedown', e => { if (e.button === 0) action(side); });
      document.body.appendChild(edge);
    }
    const ready = () => sync().catch(() => toast('未能连接窗口控件，请按 Alt + F4 关闭后重新打开。', true));
    if (window.pywebview?.api?.window_state) ready();
    else window.addEventListener('pywebviewready', ready, { once: true });
  }
  return { connect };
})();

export { WindowControls };
