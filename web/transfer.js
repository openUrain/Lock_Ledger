import { accountLabel } from './privacy.js';
import { $, esc, toast, openModal, api } from './common.js';
import { paginate } from './pagination.js';

async function readFilePayload(file) {
  if (/\.csv$/i.test(file.name)) {
    return { csv: await file.text() };
  }
  if (/\.xlsx$/i.test(file.name)) {
    const buf = new Uint8Array(await file.arrayBuffer());
    let bin = '';
    buf.forEach((b) => { bin += String.fromCharCode(b); });
    return { xlsx_b64: btoa(bin) };
  }
  throw new Error('仅支持 CSV 或 XLSX 文件');
}

async function exportResponse(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error('导出失败，请检查本地账本后重试。');
  return response;
}

async function download(path, filename) {
  // 桌面版（pywebview）：弹系统保存对话框，用户手动选路径
  if (window.pywebview && window.pywebview.api) {
    const text = await (await exportResponse(path)).text();
    const ok = await window.pywebview.api.save_export(filename, text);
    if (ok) toast('已导出到所选位置');
    return;
  }
  // 浏览器：优先弹系统保存对话框（手动选路径）
  if (window.showSaveFilePicker) {
    try {
      const handle = await window.showSaveFilePicker({
        suggestedName: filename,
        types: [{ description: 'CSV 文件', accept: { 'text/csv': ['.csv'] } }],
      });
      const data = await (await exportResponse(path)).text();
      const w = await handle.createWritable();
      await w.write(data);
      await w.close();
      toast('已导出到所选位置');
      return;
    } catch (e) {
      if (e.name === 'AbortError') return; // 用户取消
      // 其他错误走回退下载
    }
  }
  // 回退：浏览器直接下载
  const r = await exportResponse(path);
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

async function importFile(fileInputId, apiPath, after, mode) {
  const control = $(fileInputId);
  const file = control.files[0];
  if (!file) return;
  try {
    const payload = { ...await readFilePayload(file), mode };
    const report = await api(apiPath + '/preview', 'POST', payload);
    if (!await confirmImport(file.name, apiPath, report)) return;
    await api(apiPath, 'POST', { ...payload, receipt: report.receipt });
    await after();
  } catch (e) {
    toast(e.message, true);
  } finally {
    control.value = '';
  }
}

function confirmImport(fileName, apiPath, report) {
  const dialog = $('modal-import');
  const replace = report.mode === 'replace';
  const accounts = apiPath.includes('/accounts/');
  const failed = report.errors.length > 0;
  const verb = replace ? '替换' : '合并';
  $('import-title').textContent = verb + (accounts ? '账号' : '库存') + ' · 导入预览';
  $('import-file').textContent = fileName + '　共 ' + report.count + ' 行';
  const hints = [];
  if (failed) {
    hints.push(`有 ${report.errors.length} 处错误，请修正后重新选择文件。账本未更改。`);
  } else {
    if (accounts) {
      hints.push(`新增 ${report.count - report.updated} 个账号，更新 ${report.updated} 个账号。`);
      if (replace) hints.push(`同账号同区服保留关联。表格中未列出的账号会被移除，${report.detached} 笔买入将解除关联。`);
    } else {
      if (replace) hints.push(`将清空现有 ${report.old_buys} 笔买入和 ${report.old_sales} 条卖出流水。`);
      if (replace && report.unassigned) hints.push(`其中包括 ${report.unassigned} 笔未关联账号的买入。`);
      hints.push(`将${replace ? '导入' : '追加'} ${report.count} 笔买入。`);
    }
  }
  $('import-message').textContent = hints.join('');
  $('import-message').classList.toggle('warning', failed || replace);
  if (replace && !failed) {
    const note = document.createElement('span');
    note.className = 'import-note';
    note.textContent = '替换前会自动备份完整账本。备份失败时，导入会自动取消。';
    $('import-message').append(note);
  }
  const columns = failed ? ['行号', '需要修正的内容'] : report.columns;
  const rows = failed ? report.errors.map(e => [e.line || '—', e.message]) : report.sample;
  const table = $('preview-table');
  table.innerHTML = `<thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody></tbody>`;
  paginate('preview-table', rows, page => {
    table.tBodies[0].innerHTML = page.map(row =>
      `<tr>${row.map((c,i) => `<td>${columns[i] === "账号" && c ? accountLabel(c) : esc(c)}</td>`).join('')}</tr>`).join('');
  }, { reset: true });
  $('import-confirm').hidden = failed;
  $('import-confirm').className = failed ? 'hidden' : 'btn ' + (replace ? 'btn-destructive' : 'btn-primary');
  $('import-confirm').textContent = replace ? '备份并替换' : '确认合并';
  $('import-cancel').textContent = failed ? '关闭' : '取消';
  dialog.returnValue = '';
  openModal('modal-import');
  $('preview-table').parentElement.scrollTo(0, 0);
  return new Promise(resolve => {
    dialog.addEventListener('close', () => resolve(!failed && dialog.returnValue === 'yes'), { once: true });
  });
}

function bindImportMenu(btnId, menuId, fileId, apiPath, after) {
  let pendingMode = 'merge';
  const trigger = $(btnId);
  const menu = $(menuId);
  if (menu.showPopover) menu.popover = 'manual';
  $(btnId).setAttribute('aria-controls', menuId);
  $(btnId).setAttribute('aria-expanded', 'false');
  $(btnId).addEventListener('click', (e) => {
    e.stopPropagation();
    const opening = $(menuId).classList.contains('hidden');
    closeMenus();
    if (opening) {
      menu.classList.remove('hidden');
      if (menu.showPopover) menu.showPopover();
      const anchor = trigger.getBoundingClientRect();
      const rect = menu.getBoundingClientRect();
      const below = anchor.bottom + 6;
      const top = below + rect.height + 12 <= innerHeight ? below : anchor.top - rect.height - 6;
      menu.style.left = Math.max(12, Math.min(anchor.right - rect.width, innerWidth - rect.width - 12)) + 'px';
      menu.style.top = Math.max(12, top) + 'px';
      $(btnId).setAttribute('aria-expanded', 'true');
    }
  });
  $(menuId).querySelectorAll('.menu-item').forEach((it) => it.addEventListener('click', () => {
    const mode = it.dataset.mode || 'merge';
    closeMenus();
    $(btnId).focus();
    pendingMode = mode;
    $(fileId).value = '';
    $(fileId).click();
  }));
  $(fileId).addEventListener('change', async () => {
    $(btnId).disabled = true;
    try { await importFile(fileId, apiPath, after, pendingMode); }
    finally { $(btnId).disabled = false; }
  });
}

function closeMenus() {
  document.querySelectorAll('.menu-wrap .dropdown:not(.hidden)').forEach(menu => {
    menu.hidePopover?.();
    menu.classList.add('hidden');
  });
  document.querySelectorAll('.menu-trigger[aria-expanded="true"]').forEach(btn => btn.setAttribute('aria-expanded', 'false'));
}

export { download, bindImportMenu, closeMenus };
