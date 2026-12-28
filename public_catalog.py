"""魔盒与两个行情来源的外观名称映射。只依赖公开目录。"""
from collections import defaultdict
import re
import unicodedata


def normalize(name):
    text = unicodedata.normalize('NFKC', name).lower().strip().strip('【】[]')
    text = re.sub(r'[\s\u200b·•・‧∙]', '', text)
    return text[:-1] if text.endswith('盒子') else text


def clean(name):
    return re.sub(r'\s*[·•・‧∙]\s*', '·', name.strip())


def build_index(items, previous_names):
    # 先确定魔盒全名和有共同图号的成衣/部件，再匹配其他来源的唯一同名记录。
    ordered = sorted(items.values(), key=lambda v: 2 if v['key'].startswith('listed_')
                     else 1 if v['key'].startswith('goods_') else 0)
    by_name = {}
    for entry in ordered:
        by_name.setdefault(clean(entry['name']),entry)
    aliases, names = defaultdict(list), defaultdict(list)
    products, exact = {}, {}
    for raw in ordered:
        name = clean(raw['name'])
        row = by_name[name]
        part = by_name.get(name + '·衣')
        if (row['kind']=='outfit' and part and part['kind']=='part'
                and row['icon'] and part['icon']==row['icon']):
            row = part
        official = {'锦绣明辉(新)·衣':'锦绣明辉（新）·衣', '小饼·喵～':'小饼·喵~',
                    '小饼·嘿～':'小饼·嘿~'}.get(clean(row['name']),clean(row['name']))
        product = products.get(row['key'])
        # 不将两个已有独立挂牌的正式全名仅凭去掉标点强并。
        if product is None and raw['key'].startswith('listed_'):
            hits = {p['key']:p for p in names.get(normalize(name),[])}
            if len(hits)==1:
                candidate = next(iter(hits.values()))
                if not raw['icon'] or not candidate['icon'] or candidate['icon']==raw['icon']:
                    product = candidate
        if product is None:
            product = products[row['key']] = dict(row,name=official,aliases=[],referenceName=official,marketNames=[])
        if row is part:
            product['referenceName'] = official.removesuffix('·衣')
            exact[product['referenceName']] = product
            product['kind'] = 'outfit'
        exact[raw['name']] = exact[name] = exact[official] = product
        names[normalize(name)].append(product)
        for label in (name,raw['name']):
            if label not in product['marketNames']:
                product['marketNames'].append(label)
        terms = set(raw['aliases']) | previous_names.get(raw['key'], set()) | {name,raw['name']}
        product['aliases'] = sorted((set(product['aliases']) | terms) - {product['name']})
        for term in terms:
            aliases[normalize(term)].append(product)
    return exact, products, names, aliases
