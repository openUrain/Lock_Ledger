import { $, api, refreshAfterWrite, toast } from './common.js';
import { reloadChoices, repaintArt } from './art.js';
import { reloadTags } from './server-tags.js';

// 一次事务对应一条浮窗。只接受递增的提交序号，晚到的响应不能覆盖新操作。
export function bindUndo() {
  const notice = $('undo-notice');
  const fill = $('undo-fill');
  const label = $('undo-label');
  const button = $('undo-action');
  const duration = 5000;
  let timer, animation, active, deadline;
  let sequence = 0;
  let art = false;
  let tags = false;

  for (const id of ['modal-detail', 'modal-sell']) {
    $(id).addEventListener('close', () => {
      if (notice.parentNode === $(id)) document.body.append(notice);
    });
  }

  function dismiss() {
    active = null;
    clearTimeout(timer);
    animation?.cancel();
    notice.hidden = true;
    if (notice.parentNode !== document.body) document.body.append(notice);
  }

  window.addEventListener('ledgerchange', ({ detail }) => {
    if (detail.sequence <= sequence) return;
    sequence = detail.sequence;
    clearTimeout(timer);
    animation?.cancel();
    active = detail.token;
    art = detail.art;
    tags = detail.tags;
    const parent = art && document.querySelector('#modal-detail[open], #modal-sell[open]');
    (parent || document.body).append(notice);
    deadline = performance.now() + duration;
    label.textContent = '修改成功';
    button.hidden = button.disabled = false;
    notice.hidden = false;
    notice.classList.remove('undone');
    animation = fill.animate([{ transform: 'scaleX(1)' }, { transform: 'scaleX(0)' }], {
      duration, fill: 'forwards', easing: 'linear',
    });
    timer = setTimeout(dismiss, duration);
  });

  button.addEventListener('click', async () => {
    if (!active || button.disabled) return;
    if (performance.now() >= deadline) return dismiss();
    const token = active;
    button.disabled = true;
    clearTimeout(timer);
    animation.pause();
    try {
      await api('/api/undo', 'POST', { token });
      if (active !== token) return;
      active = null;
      animation.cancel();
      button.hidden = true;
      notice.classList.add('undone');
      label.textContent = '已撤销';
      timer = setTimeout(dismiss, 1300);
      if (tags) {
        try { await reloadTags(); }
        catch { toast('已撤销，请刷新查看区服标签。', true); }
      } else if (art) {
        try {
          await reloadChoices();
          repaintArt();
        } catch {
          toast('已撤销，图标未能刷新。重新打开账本可再次加载。', true);
        }
      } else await refreshAfterWrite();
    } catch (e) {
      if (active !== token) return;
      dismiss();
      toast(e.message, true);
    }
  });
}
