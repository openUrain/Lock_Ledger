"""桌面与采集端共用的观测时效、字段合并和快照保护。"""
from daily_market import beijing_day

GROUPS = {
    'quoted': ('low','count','provider','quoted'),
    'noticeTime': ('noticeCount','noticeSource','noticeTime'),
    'referenceTime': ('average','samples','high','bottom','trend','referenceTime'),
    'listingTime': ('prices','listingTime'),
}


def reference_day(now):
    return beijing_day(now-600)*86400-28800


def collapsed(before, after):
    return before >= 20 and after * 2 < before


def rank(q, field):
    if field == 'quoted':
        if q.get('listingTime') and q.get('listingTime') == q.get('quoted') and 'prices' in q:
            return 3
        return 1 if '快照' in q.get('provider','') else 2
    if field == 'noticeTime':
        return 1 if '快照' in q.get('noticeSource','') else 2
    return 1


def merge(old, incoming):
    """按字段比较。时间相同时完整单品优先，摘要更新不会刷新明细时间。"""
    q = old.copy()
    for field, names in GROUPS.items():
        t = incoming.get(field,0)
        last = old.get(field,0)
        if t < last or (t and t == last and rank(incoming,field) < rank(old,field)):
            continue
        if field=='quoted' and t>last:
            q.pop('provider',None)
        if field=='noticeTime' and t>last:
            q.pop('noticeSource',None)
        if field=='referenceTime' and t>last:
            for name in names:
                q.pop(name,None)
        q.update((k,incoming[k]) for k in names if k in incoming)
    if (q.get('listingTime',0) < q.get('quoted',0) or
            'prices' in q and (len(q['prices'])!=q.get('count') or
            min(q['prices'],default=None)!=q.get('low'))):
        q.pop('prices',None)
    return q


def snapshot_value(product, rows):
    for name in dict.fromkeys([product['referenceName'],product['name'],*product.get('marketNames',[])]):
        if name in rows:
            return rows[name]
    return None


def snapshot_quote(product,board,publicity=False):
    value = snapshot_value(product,board['rows'])
    if publicity:
        return dict(noticeCount=value if value is not None else 0,noticeTime=board['started'],
                    noticeSource='爱剑三 · 万宝楼公示快照')
    return dict(low=value['low'] if value else None,count=value['count'] if value else 0,
                provider='爱剑三 · 万宝楼在售快照',quoted=board['started'])
