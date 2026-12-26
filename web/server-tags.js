import { api, esc, toast } from './common.js';

const palette = [
  ['rose', '浅红'], ['coral', '珊瑚'], ['orange', '杏橙'], ['gold', '浅黄'], ['sand', '沙棕'],
  ['lime', '青柠'], ['mint', '薄荷绿'], ['jade', '翡翠'], ['teal', '湖青'], ['cyan', '天青'],
  ['sky', '浅蓝'], ['blue', '蓝色'], ['indigo', '靛蓝'], ['violet', '浅紫'], ['orchid', '兰紫'],
  ['pink', '桃粉'], ['berry', '莓红'], ['cocoa', '可可'], ['slate', '灰蓝'], ['gray', '灰色'],
];
let colors = new Map();
let request = 0;

export function serverLabel(name, fallback = '') {
  if (!name?.trim()) return esc(fallback);
  const color = colors.get(name);
  return `<span class="server-tag" data-server-tag="${esc(name)}"${color ? ` data-tone="${esc(color)}"` : ''}
      aria-haspopup="menu" tabindex="-1" title="右键设置区服标签">${esc(name)}</span>`;
}

export async function reloadTags() {
  const current = ++request;
  const { tags } = await api('/api/server-tags');
  if (current !== request) return;
  colors = new Map(Object.entries(tags));
  for (const label of document.querySelectorAll('[data-server-tag]')) {
    const color = colors.get(label.dataset.serverTag);
    if (color) label.dataset.tone = color;
    else delete label.dataset.tone;
  }
}

async function save(server, color) {
  try {
    await api('/api/server-tags', 'POST', { server, color });
  } catch (e) {
    toast(e.message, true);
    return;
  }
  try { await reloadTags(); }
  catch { toast('区服标签已保存，请刷新查看。', true); }
}

export function tagOptions(label) {
  const server = label.dataset.serverTag;
  const selected = colors.get(server);
  return {
    kind: 'tags',
    title: server + ' · 区服标签',
    items: [
      ...palette.map(([tone, name]) => ({
        name, tone, checked: tone === selected,
        run: () => tone !== selected && save(server, tone),
      })),
      { name: '清除标签', separator: true, disabled: !selected, run: () => save(server, null) },
    ],
  };
}
