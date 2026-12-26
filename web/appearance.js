import { applyTheme } from './common.js';

// 成交盈亏有专用色，菜单、警告和校验继续使用原有语义色。
export const tones = {
  red: ['红', '#c63343', '#ff8592'],
  orange: ['橙', '#b44d12', '#ffab70'],
  ochre: ['金', '#916507', '#eec465'],
  green: ['绿', '#087948', '#58d796'],
  teal: ['青', '#02747c', '#55ced7'],
  blue: ['蓝', '#2264bd', '#80b7ff'],
  purple: ['紫', '#7751b8', '#bd9afa'],
  pink: ['粉', '#b7377a', '#ff8ec9'],
};
export const defaults = {
  unified: '', separate: false, chinese: '', latin: '', digits: '', profit: 'red', loss: 'green',
};

const ranges = {
  latin: 'U+0041-005A,U+0061-007A,U+00C0-024F',
  digits: 'U+0030-0039,U+002B-002E,U+0025,U+2212,U+FF10-FF19',
  chinese: 'U+2E80-303F,U+3100-312F,U+3400-9FFF,U+F900-FAFF,U+FF01-FF0F,U+FF1A-FFEF,U+20000-323AF',
  unified: 'U+0-10FFFF',
};
const fonts = new Map();

function applyFonts(options) {
  const families = [];
  for (const [slot, unicodeRange] of Object.entries(ranges)) {
    const name = (slot === 'unified' || options.separate) && options[slot];
    const previous = fonts.get(slot);
    if (previous && previous.name !== name) {
      document.fonts.delete(previous.face);
      fonts.delete(slot);
    }
    if (!name) continue;
    const alias = 'Ledger-' + slot;
    if (!fonts.has(slot)) {
      const sources = [name, name + ' Regular'].map(n => 'local(' + JSON.stringify(n) + ')');
      const face = new FontFace(alias, sources.join(', '), { unicodeRange });
      document.fonts.add(face);
      fonts.set(slot, { name, face });
    }
    families.push(alias);
  }
  families.push('"Segoe UI"', '"Microsoft YaHei UI"', 'sans-serif');
  document.body.style.setProperty('--ui-font', families.join(', '));
}

export function applyDisplay(state) {
  const theme = state.light ? 'light' : 'dark';
  const appearance = { ...defaults, ...state.appearance };
  applyTheme(theme, appearance);
  for (const key of ['profit', 'loss']) {
    const tone = Object.hasOwn(tones, appearance[key]) ? appearance[key] : defaults[key];
    document.body.style.setProperty('--' + key, tones[tone][state.light ? 1 : 2]);
  }
  applyFonts(appearance);
  document.fonts.ready.then(() => window.dispatchEvent(new Event('fontschanged')));
}

export function profitClass(value) {
  return value > 0 ? 'pos' : value < 0 ? 'neg' : 'neutral';
}
