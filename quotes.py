"""桌面与采集端共用的观测时效、字段合并和快照保护。"""
from daily_market import beijing_day

GROUPS = {
    'quoted': ('low','count','provider','quoted','checkedFrom'),
    'noticeTime': ('noticeCount','noticeSource','noticeTime','noticeEnd'),
    'referenceTime': ('average','samples','high','bottom','trend','referenceTime','referenceDays','referenceLimited','referencePages','referenceFailed'),
    'listingTime': ('prices','listingTime'),
}


def reference_day(now):
    return beijing_day(now-600)*86400-28800


def collapsed(before, after):
    return before >= 20 and after * 2 < before


# 单品与全市场沿用原来的一小时更新周期，拉取第三方快照不延长核验期。
VALID_FOR = 3600


def verified(q):
    if not q.get('quoted') or '快照' in q.get('provider',''):
        return 0
    if (q.get('verifiedTime')==q['quoted'] or q.get('provider','').startswith('万宝楼')
            or (q.get('listingTime')==q['quoted'] and 'prices' in q)):
        return q['quoted']
    return 0


def snapshot_time(board):
    t = board.get('upstreamTime')
    return t if type(t) is int and 0<t<=board.get('finished',board['started'])+60 else board['started']


def consistent(q, value):
    return (q.get('low'),q.get('count')) == (value.get('low'),value.get('count'))


def archive_snapshot(direct, value, instant):
    t = verified(direct)
    return not t or (instant>t and consistent(direct,value) and
                     (beijing_day(instant)!=beijing_day(t) or instant-t>=VALID_FOR))


def conflict(q):
    s = q.get('snapshot',{})
    return bool(s and (s.get('upstream') or s['start'])>verified(q) and
                (s.get('missing') or (s.get('low'),s.get('count'))!=(q.get('low'),q.get('count'))))


def check_state(q, now):
    t = verified(q)
    if t:
        if now-t>=VALID_FOR or t>now+60:
            return '核验过期'
        return '待核验' if conflict(q) else '已核验'
    if q.get('quoted',0) and not -60<=now-q['quoted']<VALID_FOR*2:
        return '快照过期'
    if conflict(q):
        return '待核验'
    return '参考快照' if q.get('low') else '尚无在售数据'


def reference_info(q):
    trend = q.get('trend')
    if isinstance(trend,list) and len(trend)==30 and all(isinstance(x,dict) for x in trend):
        q['referenceDays'] = sum(bool(r.get('samples')) for r in trend)
        if (sum(r.get('samples',0) for r in trend)!=q.get('samples')
                or q.get('samples',0)>=300 and not trend[0].get('sourceDay')):
            q['referenceLimited'] = True
    return q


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
    snap = incoming.get('snapshot')
    previous = q.get('snapshot',{})
    if snap and snap['start']>=previous.get('start',0):
        if not (snap.get('upstream') and snap['upstream']<(previous.get('upstream') or 0)):
            q['snapshot'] = snap
    for field, names in GROUPS.items():
        t = incoming.get(field,0)
        last = old.get(field,0)
        if field=='quoted' and t:
            # 只有本地抓取时间的快照不是新直查。冲突候选保存在 snapshot，禁止先改正式价。
            if verified(old) and not verified(incoming):
                continue
            if snap and not verified(incoming) and (snap!=q.get('snapshot') or snap.get('missing') and last):
                continue
            if verified(incoming) and not verified(old):
                last = 0
        if field=='referenceTime' and not t and incoming.get('referenceFailed'):
            q['referenceFailed'] = True
        if t < last or (t and t == last and rank(incoming,field) < rank(old,field)):
            continue
        if field=='quoted' and t and verified(incoming):
            q['verifiedTime'] = t
        if field=='quoted' and t>last:
            q.pop('provider',None)
            q.pop('checkedFrom',None)
        if field=='noticeTime' and t>last:
            q.pop('noticeSource',None)
        if field=='referenceTime' and t==last and t and incoming.get('referenceFailed') is False:
            q.pop('referenceFailed',None)
        if field=='referenceTime' and t>last:
            for name in names:
                q.pop(name,None)
        q.update((k,incoming[k]) for k in names if k in incoming)
    # 过期直查与新快照一致时，按快照真实时间和来源展示，不延长直查时效。
    s = q.get('snapshot')
    if s and verified(q) and not s.get('missing') and consistent(q,s):
        at = s.get('upstream') or s['start']
        if at-verified(q)>=VALID_FOR:
            q.update(quoted=at,provider='爱剑三 · 万宝楼在售快照')
            q.pop('checkedFrom',None)
    if (q.get('listingTime',0) < q.get('quoted',0) or
            'prices' in q and (len(q['prices'])!=q.get('count') or
            min(q['prices'],default=None)!=q.get('low'))):
        q.pop('prices',None)
    return reference_info(q)


def snapshot_value(product, rows):
    for name in dict.fromkeys([product['referenceName'],product['name'],*product.get('marketNames',[])]):
        if name in rows:
            return rows[name]
    return None


def snapshot_quote(product,board,publicity=False):
    value = snapshot_value(product,board['rows'])
    if publicity:
        return dict(noticeCount=value if value is not None else 0,noticeTime=board['started'],
                    noticeEnd=board.get('finished',board['started']),noticeSource='爱剑三 · 万宝楼公示快照')
    start = board['started']
    end = board.get('finished',start)
    upstream = board.get('upstreamTime')
    if type(upstream) is not int or not 0<upstream<=end+60:
        upstream = None
    low,count = (value['low'],value['count']) if value else (None,0)
    return dict(low=low,count=count,provider='爱剑三 · 万宝楼在售快照',quoted=upstream or start,
                snapshot=dict(start=start,end=end,upstream=upstream,low=low,count=count,missing=value is None))
