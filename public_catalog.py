"""魔盒与两个行情来源的外观名称映射。只依赖公开目录。"""
from collections import defaultdict
import re
import unicodedata


def normalize(name):
    text = unicodedata.normalize('NFKC', name).lower().strip().strip('【】[]')
    text = re.sub(r'[\s\u200b·•・‧∙]', '', text)
    return text[:-1] if text.endswith('盒子') else text


def build_index(items, previous_names):
    # 魔盒中部分披风兼有成衣和挂件编号，保留全部 ID，按平台在售全名共用行情。
    by_name = {}
    for entry in items.values():
        by_name.setdefault(entry['name'], entry)
    aliases, names = defaultdict(list), defaultdict(list)
    products, exact = {}, {}
    for raw in items.values():
        name = raw['name']
        row = by_name[name]
        part = by_name.get(name + '·衣')
        # 万宝楼按部件全名查，爱剑三按成衣全名查。必须同时有两类编号且图号相同。
        if (row['kind'] == 'outfit' and part and part['kind'] == 'part'
                and row['icon'] and part['icon'] == row['icon']):
            row = part
        official = {'锦绣明辉(新)·衣':'锦绣明辉（新）·衣', '小饼·喵～':'小饼·喵~',
                    '小饼·嘿～':'小饼·嘿~'}.get(row['name'], row['name'])
        product = products.setdefault(row['key'],dict(row,name=official,aliases=[],referenceName=official))
        if row is part:
            product['referenceName'] = official.removesuffix('·衣')
            exact[product['referenceName']] = product
            product['kind'] = 'outfit'
        exact[name] = exact[official] = product
        names[normalize(name)].append(product)
        terms = set(raw['aliases']) | previous_names.get(raw['key'], set()) | {name}
        product['aliases'] = sorted((set(product['aliases']) | terms) - {official})
        for term in terms:
            aliases[normalize(term)].append(product)
    return exact, products, names, aliases
