// 双选滑块支持点击、拖动和方向键，拖动结束后忽略浏览器补发的点击。
export function bindSwitch(control, onSelect) {
  const buttons = [...control.querySelectorAll('button')];
  let drag;
  function select(next) {
    buttons.forEach((btn,i) => btn.setAttribute('aria-pressed',i === next));
    onSelect(buttons[next]);
  }
  for (const btn of buttons) {
    btn.onclick = e => {
      if (!e.detail || !drag?.moved) select(buttons.indexOf(btn));
    };
    btn.onkeydown = e => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
      e.preventDefault();
      const target = buttons[Number(e.key === 'ArrowRight' || e.key === 'End')];
      select(buttons.indexOf(target));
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
    drag.next = Number(fraction >= .5);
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
