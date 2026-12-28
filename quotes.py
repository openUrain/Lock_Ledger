"""桌面与采集端共用的观测时效、字段合并和快照保护。"""
import time
from datetime import date, timedelta
from daily_market import beijing_day

GROUPS = {
    'quoted': ('low','count','provider','quoted','checkedFrom'),
    'noticeTime': ('noticeCount','noticeSource','noticeTime','noticeEnd'),
    'referenceTime': ('average','samples','high','bottom','trend','referenceTime','referenceDays',
                      'referenceLimited','referencePages','referenceFailed','referenceComplete','referenceChecked'),
    'listingTime': ('prices','listingTime'),
}


def reference_day(now):
    return beijing_day(now-600)*86400-28800


def collapsed(before, after):
    return before >= 20 and after * 2 < before


# 单品与全市场沿用原来的一小时更新周期，拉取第三方快照不延长核验期。
VALID_FOR = 3600
SNAPSHOT_TTL = 2 * VALID_FOR


def trusted_time(value, now):
    return type(value) is int and 0 < value <= now + 60


def valid_sale(q):
    price, count = q.get('low'), q.get('count')
    return type(count) is int and (count == 0 and price is None or
                                  count > 0 and type(price) is int and price > 0)


def verified(q):
    if (type(q.get('quoted')) is not int or q['quoted']<=0 or
            not isinstance(q.get('provider',''),str) or '快照' in q.get('provider','')):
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
    if not s:
        return False
    t = verified(q)
    return bool((s.get('upstream') or s['start']) > (t or q.get('quoted',0)) and
                (not consistent(q,s) if t else s.get('missing') and q.get('low')))


def check_state(q, now):
    t = verified(q)
    s = q.get('snapshot') or {}
    at = s.get('upstream') or s.get('start')
    if trusted_time(at,now) and conflict(q):
        return '待核验'
    if t:
        if -60<=now-t<VALID_FOR:
            return '已核验'
        if (trusted_time(at,now) and t<at and now-at<SNAPSHOT_TTL and
                s.get('low') and consistent(q,s)):
            return '参考快照'
        return '核验过期'
    if q.get('quoted') and not (trusted_time(q['quoted'],now) and now-q['quoted']<SNAPSHOT_TTL):
        return '快照过期'
    return '参考快照' if q.get('low') and q.get('quoted') else '尚无在售数据'


def current_quote(q, now, expiries):
    """仅投影展示值。原始核验与候选分别保留，跨过期边界不依赖新回包。"""
    state = q['checkState'] = check_state(q,now)
    t = verified(q)
    if t:
        q['verifiedTime'] = t
        if state=='参考快照':
            s = q['snapshot']
            q.update(quoted=s.get('upstream') or s['start'],provider='爱剑三 · 万宝楼在售快照')
    q['currentLow'] = q.get('low') if state in ('已核验','参考快照') else None
    if q.get('quoted') and trusted_time(q['quoted'],now):
        expiry = q['quoted'] + (VALID_FOR if verified(q) else SNAPSHOT_TTL)
        if expiry>now:
            expiries.add(expiry)
    if 'noticeCount' in q:
        at = q.get('noticeTime')
        if not trusted_time(at,now) or now-at>=SNAPSHOT_TTL:
            q.update(staleNotice=True,lastNoticeCount=q['noticeCount'],noticeCount=None)
        else:
            expiries.add(at+SNAPSHOT_TTL)
    if q.get('listingTime',0)<q.get('quoted',0):
        q.pop('prices',None)


def complete_pages(q):
    """从原始分页证据判定，只有页数、均价或当期时间均不构成覆盖证明。"""
    proof,trend = q.get('referenceEvidence'),q.get('trend')
    if (not isinstance(proof,list) or not proof or len(proof)>100 or
            q.get('referencePages',len(proof))!=len(proof) or q.get('referenceLimited')
            or not isinstance(trend,list) or len(trend)!=30 or not q.get('referenceTime')):
        return False
    samples = raw = 0
    for i,p in enumerate(proof,1):
        if not isinstance(p,dict) or any(type(p.get(k)) is not int for k in
                                       ('raw','identified','added','samples','retries')):
            return False
        if (not 0<=p['samples']<=p['raw']<=100 or p['raw']!=p['identified'] or
                p['added']!=p['identified'] or p['retries'] not in (0,1) or
                i<len(proof) and p['raw']!=100 or p.get('page',i)!=i):
            return False
        samples += p['samples']
        raw += p['raw']
    end = date(1970,1,1)+timedelta(days=beijing_day(q['referenceTime']))
    start = end-timedelta(days=30)
    total = q.get('referenceTotal')
    if total is None:
        # 旧分页只能从确实读到的尾页确认结束。
        if proof[-1]['raw']==100:
            return False
    elif (type(total) is not int or total<raw or
            (total>raw and (not q.get('referenceOldest') or q['referenceOldest']>=start.isoformat()))):
        return False
    if any(not isinstance(r,dict) or r.get('day')!=(start+timedelta(days=i)).isoformat() or
           type(r.get('samples')) is not int or r['samples']<0 or
           (r['samples'] and (r.get('sourceDay')!=r['day'] or type(r.get('price')) is not int or r['price']<=0))
           for i,r in enumerate(trend)):
        return False
    return (samples==q.get('samples')==sum(r['samples'] for r in trend)
            and sum(bool(r['samples']) for r in trend)==q.get('referenceDays'))


def reference_info(q):
    trend = q.get('trend')
    if isinstance(trend,list) and len(trend)==30 and all(isinstance(x,dict) for x in trend):
        days = sum(bool(r.get('samples')) for r in trend)
        if (days!=q.get('referenceDays',days) or sum(r.get('samples',0) for r in trend)!=q.get('samples')
                or q.get('samples',0)>=300 and not trend[0].get('sourceDay')):
            q['referenceLimited'] = True
        q['referenceDays'] = days
    if 'referenceEvidence' in q:
        q['referenceChecked'] = True
        q['referenceComplete'] = complete_pages(q)
    return q


def reference_state(q, now):
    t = q.get('referenceTime')
    if not t:
        return 'missing'
    if not trusted_time(t,now) or t<reference_day(now):
        return 'expired'
    if q.get('referenceLimited'):
        return 'limited'
    if (q.get('referenceComplete') is not True or type(q.get('samples')) is not int
            or q['samples']<0 or type(q.get('referencePages')) is not int or q['referencePages']<=0
            or type(q.get('referenceDays')) is not int or not 0<=q['referenceDays']<=min(30,q['samples'])
            or q['samples']>q['referencePages']*100):
        return 'review'
    if not q['samples'] and q.get('average') is None:
        return 'empty'
    if q['referenceDays'] and type(q.get('average')) is int and q['average']>0:
        return 'priced'
    return 'review'


def rank(q, field):
    if field == 'quoted':
        if q.get('listingTime') and q.get('listingTime') == q.get('quoted') and 'prices' in q:
            return 3
        return 1 if '快照' in q.get('provider','') else 2
    if field == 'noticeTime':
        return 1 if '快照' in q.get('noticeSource','') else 2
    return 1


def merge(old, incoming, now=None):
    """按字段比较。时间相同时完整单品优先，摘要更新不会刷新明细时间。"""
    if now is None:
        now = int(time.time())
    q = old.copy()
    # 1.3.9 在同价同量时可能将展示来源切成快照，原核验时间仍是比较基准。
    anchor = q.get('verifiedTime')
    if (trusted_time(anchor,now) and not verified(q) and '快照' in str(q.get('provider',''))
            and consistent(q,q.get('snapshot',{}))):
        q.update(quoted=anchor,provider='万宝楼')
    for field,names in GROUPS.items():
        if field in q and not trusted_time(q[field],now):
            for name in names:
                q.pop(name,None)
            if field=='quoted':
                q.pop('verifiedTime',None)
    snap = incoming.get('snapshot')
    previous = q.get('snapshot',{})
    if previous and not (trusted_time(previous.get('start'),now)
                         and trusted_time(previous.get('upstream') or previous['start'],now)):
        q.pop('snapshot')
        previous = {}
    if snap and not (trusted_time(snap.get('start'),now) and trusted_time(snap.get('upstream') or snap['start'],now)):
        snap = None
    if snap and snap['start']>=previous.get('start',0):
        if not (snap.get('upstream') and snap['upstream']<(previous.get('upstream') or 0)):
            q['snapshot'] = snap
    for field, names in GROUPS.items():
        t = incoming.get(field,0)
        if field in incoming and not trusted_time(t,now):
            continue
        last = q.get(field,0)
        if field=='quoted' and t:
            # 只有本地抓取时间的快照不是新直查。冲突候选保存在 snapshot，禁止先改正式价。
            if verified(q) and not verified(incoming):
                continue
            if (verified(q)==t==verified(incoming) and not consistent(q,incoming)
                    and rank(incoming,field)<=rank(q,field)):
                continue
            if snap and not verified(incoming) and (snap!=q.get('snapshot') or snap.get('missing') and last):
                continue
            if verified(incoming) and not verified(q):
                last = 0
        if field=='referenceTime' and not t and incoming.get('referenceFailed'):
            q['referenceFailed'] = True
        if t < last or (t and t == last and rank(incoming,field) < rank(q,field)):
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
