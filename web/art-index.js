// 只用魔盒全名与魔盒给出的简称。模糊查找只列建议，绝不自动拿搜索首项配图。
export function normalize(text) {
  let key = String(text || '').normalize('NFKC').trim().toLowerCase();
  if ((key.startsWith('【') && key.endsWith('】')) || (key.startsWith('[') && key.endsWith(']'))) {
    key = key.slice(1, -1);
  }
  return key.replace(/[\s\u200b·•・‧∙]/gu, '');
}

function add(map, key, value) {
  if (!map.has(key)) map.set(key, []);
  map.get(key).push(value);
}

// 只合并纯格式不同且同图的记录。同图不同名可能是不同礼盒。
function distinct(values) {
  if (values.length < 2) return values;
  const seen = new Set();
  return values.filter(entry => {
    const key = entry.icon + '/' + entry.key;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export class ArtIndex {
  constructor(rows) {
    this.full = new Map();
    this.keys = new Map();
    this.aliases = new Map();
    this.sameImage = new Map();
    this.entries = rows.map(([name, icon, aliases, representative]) => {
      if (representative) this.sameImage.set(icon, representative);
      const key = normalize(name);
      const entry = { name, key, icon, aliases, terms: aliases.map(normalize) };
      add(this.full, name, entry);
      add(this.keys, key, entry);
      for (const term of entry.terms) add(this.aliases, term, entry);
      return entry;
    });
  }

  resolve(text) {
    const full = this.full.get(text);
    if (full) return { route: '全名', hits: distinct(full) };
    const key = normalize(text);
    const clean = this.keys.get(key);
    if (clean) return { route: '格式', hits: distinct(clean) };
    const hits = this.aliases.get(key) || [];
    let also;
    if (key.endsWith('盒子') && key.length > 2) also = this.aliases.get(key.slice(0, -1));
    else if (key.endsWith('盒') && key.length > 1) also = this.aliases.get(key + '子');
    return { route: '简称', hits: distinct(also ? [...hits, ...also] : hits) };
  }

  search(text, withNumber = false) {
    const raw = text.trim();
    const number = withNumber && /^#?[0-9]+$/.test(raw) ? Number(raw.replace('#', '')) : null;
    const key = normalize(raw);
    if (!key) return [];
    const exact = this.resolve(raw).hits;
    const numbered = [], prefix = [], other = [];
    for (const e of this.entries) {
      if (number === e.icon) numbered.push(e);
      else if (e.key.startsWith(key) || e.terms.some(alias => alias.startsWith(key))) prefix.push(e);
      else if (e.key.includes(key) || e.terms.some(alias => alias.includes(key))) other.push(e);
    }
    return distinct([...exact, ...numbered, ...prefix, ...other]);
  }
}

