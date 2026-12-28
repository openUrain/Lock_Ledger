"""仅查询公开目录与在售详情。交易账号、批次、备注、手填名称均不作为查询参数。"""
from concurrent.futures import Future
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
import json
import re
import threading
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

BOX = 'https://node.jx3box.com/api/node/v2/exterior/list'
WBL = 'https://trade-api.seasunwbl.com/api/buyer/goods/list'
AI = 'https://www.aijx3.cn/api2/'
CHINA = timezone(timedelta(hours=8))


class Unavailable(Exception):
    pass


class PublicFeed:
    def __init__(self, timeout=12):
        self.timeout = timeout
        self.lock = threading.Lock()
        self.after = {}
        self.pending = {}

    def read(self, url, params=None, *, post=False, image=False):
        # 自选优先刷新与详情页可能同时请求同一外观的第一屏。
        key = (url, json.dumps(params, sort_keys=True), post, image)
        with self.lock:
            future = self.pending.get(key)
            if future is None:
                self.pending[key] = future = Future()
                owner = True
            else:
                owner = False
        if not owner:
            return future.result()
        try:
            for attempt in range(3):
                try:
                    value = self._read(url, params, post, image)
                    future.set_result(value)
                    return value
                except OSError as exc:
                    if attempt == 2 or isinstance(exc, HTTPError) and exc.code < 500:
                        raise
                    time.sleep(2 ** (attempt + 1))
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.pending.pop(key, None)

    def _download(self, url, payload, headers, cap):
        with urlopen(Request(url, data=payload, headers=headers), timeout=self.timeout) as response:
            return response.read(cap+1)

    def _read(self, url, params, post, image):
        host = urlsplit(url).hostname
        # 同一站点的所有任务共用限速器，包括手动刷新。
        while True:
            with self.lock:
                now = time.monotonic()
                delay = self.after.get(host, 0) - now
                if delay <= 0:
                    self.after[host] = now + (1.05 if host == 'www.aijx3.cn' else .8)
                    break
            time.sleep(delay)
        payload = None
        headers = {'User-Agent': 'LockLedger/1.3'}
        if post:
            payload = json.dumps(params, ensure_ascii=False).encode()
            headers['Content-Type'] = 'application/json'
        elif params:
            url += '?' + urlencode(params)
        try:
            cap = 524288 if image else 3_000_000
            data = self._download(url, payload, headers, cap)
            if len(data) > cap:
                raise Unavailable('数据超过预期大小')
        except HTTPError as exc:
            if exc.code in (403, 429):
                with self.lock:
                    self.after[host] = time.monotonic() + 60
                raise Unavailable('来源限制访问，请稍后再试') from None
            raise
        if image:
            return data
        result = json.loads(data)
        if result.get("code") == "ERROR21046":
            raise Unavailable("数据源要求缩小查询范围")
        if str(result.get('code')) != ('1' if url.startswith(WBL) else '0'):
            raise Unavailable('来源暂不支持此查询')
        return result['data']

    def exterior(self, progress, known, *, reconcile=False):
        """按类别从新到旧读取。常规检查每类只取最新一条，遇到已收录编号就停止。"""
        counts = defaultdict(int)
        for key in known:
            domain = key.partition('_')[0]
            if domain not in ('goods', 'listed'):
                counts[domain] += 1
        additions = {}
        for domain, baseline in sorted(counts.items()):
            scan_all = reconcile is True or reconcile == domain
            params = {'limit': 1, 'wbl_tradable': 'true', 'domain': domain}
            seen = set()
            added = 0
            for _ in range(1601):
                data = self.read(BOX, params)
                total = int(data['total'])
                rows = data['list']
                if not 0 < total <= 40000 or total < .9 * baseline or not rows or len(rows) > params['limit']:
                    raise Unavailable('道具目录条数异常')
                reached = False
                for row in rows:
                    key = row['key']
                    if (not row['wbl_tradable'] or not re.fullmatch('[a-z]+_[0-9]+', key)
                            or not key.startswith(domain + '_') or key in seen):
                        raise Unavailable('道具编号校验失败')
                    seen.add(key)
                    if key in known:
                        reached = True
                        continue
                    name, icon, aliases = row['name'], row['icon_id'], row['aliases']
                    if (not isinstance(name, str) or not name.strip() or len(name) > 128
                            or type(icon) is not int or not 0 < icon <= 1000000
                            or not isinstance(aliases, list)
                            or not all(isinstance(a, str) and len(a) <= 256 for a in aliases)):
                        raise Unavailable('道具记录校验失败')
                    additions[key] = dict(key=key, name=name, icon=icon, aliases=aliases, kind=domain)
                    added += 1
                # 新增条目也可能复用较早的编号。仅在数量增长仍未对齐时继续查找。
                remaining = total - baseline - added
                if (not scan_all and reached and remaining <= 0) or len(seen) == total:
                    break
                if not data.get('nextCursor') or len(seen) > total:
                    raise Unavailable('道具目录分页不完整')
                params['cursor'] = data['nextCursor']
                params['limit'] = 25 if reached or scan_all else min(25, max(1, remaining))
            else:
                raise Unavailable('目录超出分页限制')
            progress(f'发现 {len(additions)} 件新道具')
        return additions

    def icon(self, number):
        from PIL import Image
        raw = self.read(f'https://icon.jx3box.com/icon/{number}.png', image=True)
        with Image.open(BytesIO(raw)) as img:
            if img.format != 'PNG' or max(img.size) > 512:
                raise Unavailable('图标格式异常')
            img.verify()
        with Image.open(BytesIO(raw)) as img:
            img.load()
        return raw

    def publicity_count(self, name):
        """万宝楼筛选 1 返回公示中（商品状态 3）。只读取该外观的公示总数。"""
        data = self.read(WBL, {'goods_type': 3, 'filter[state]': 1,
                               'filter[role_appearance]': name, 'page': 1, 'size': 10})
        total = int(data['total_record'])
        rows = data['list']
        if not 0 <= total < 10000 or len(rows) != min(10, total):
            raise Unavailable('公示数量超出查询范围或分页异常')
        if any(r['state'] != 3 or r['info'] != name or r['single_unit_size'] != 1
               or r['remain_unit_count'] != 1 for r in rows):
            raise Unavailable('公示名称或状态不符')
        return total

    def listing(self, name, *, details):
        params = {'goods_type': 3, 'filter[state]': 2, 'filter[role_appearance]': name,
                  'sort[price]': 1, 'size': 10}
        offers = {}
        last_price = 0
        for page in range(1, 1001):
            data = self.read(WBL, dict(params, page=page))
            if page == 1:
                total = int(data['total_record'])
                if not 0<=total<10000 or (total and int(data['total_page'])!=(total+9)//10):
                    raise Unavailable('挂牌数量超出单项查询范围')
            if not total and not data['list']:
                return dict(low=None, count=0, prices=[])
            # 万宝楼实测翻页后 current_page 仍为 1，以页长、唯一寄售单号和总数核实覆盖。
            if int(data['total_record']) != total or len(data['list']) != min(10, total - (page-1)*10):
                raise Unavailable('挂牌分页异常')
            for row in data['list']:
                if (row.get('goods_type',3)!=3 or row['state'] != 5 or row['info'] != name or row['single_unit_size'] != 1
                        or row['remain_unit_count'] != 1 or type(row['single_unit_price']) is not int
                        or row['single_unit_price'] <= 0):
                    raise Unavailable('挂牌名称或状态不符')
                if row['single_unit_price']<last_price:
                    raise Unavailable('在售排序异常')
                last_price = row['single_unit_price']
                uid = row.get('consignment_id')
                if type(uid) not in (str,int) or not str(uid).strip() or type(uid) is int and uid<0:
                    if details:
                        raise Unavailable('缺少可靠寄售编号')
                    continue
                uid = str(uid).strip()
                if uid in offers:
                    raise Unavailable('寄售编号重复')
                offers[uid] = row['single_unit_price']
            if not details:
                return dict(low=data['list'][0]['single_unit_price'],count=total,prices=[])
            if page >= int(data['total_page']):
                break
        if len(offers) != total:
            raise Unavailable('在售列表发生变化，请重新刷新')
        return dict(low=min(offers.values()), count=total, prices=sorted(offers.values()))

    def reference(self, name):
        """独立的第三方 W 类样本。只取中国时区最近 30 个完整自然日。"""
        end = datetime.now(CHINA).date()
        start = end - timedelta(days=30)
        daily = defaultdict(list)
        previous = None
        last = None
        seen = set()
        evidence = []
        for page in range(1, 101):
            for attempt in range(2):
                data = self.read(AI + 'aijx3-wj/goods/getGoodsPriceRecord',
                                 dict(goodsName=name, current=page, size=100), post=True)
                if page == 1:
                    total = int(data['total'])
                    pages = (total + 99) // 100
                records = data['records']
                if (total < 0 or int(data['current']) != page or int(data['total']) != total
                        or int(data['pages']) not in ({pages} if total else {0,1})
                        or len(records) != min(100,total-(page-1)*100)):
                    raise Unavailable('历史记录分页异常')
                ids = [str(r['recordId']).strip() for r in records
                       if type(r.get('recordId')) in (str,int) and str(r['recordId']).strip()]
                added = len(set(ids)-seen)
                if not ids or (added and len(ids)-added<=max(2,len(ids)//20)):
                    break
            else:
                raise Unavailable(f'历史记录重叠，页 {page} 原始 {len(records)} 编号 {len(ids)} 新增 {added}')
            proof = dict(page=page,raw=len(records),identified=len(ids),added=added,samples=0,retries=attempt)
            evidence.append(proof)
            for row in records:
                uid = row.get('recordId')
                if type(uid) in (str,int) and str(uid).strip():
                    uid = str(uid).strip()
                    if uid in seen:
                        continue
                    seen.add(uid)
                observed = datetime.fromisoformat(row['tradeTime'])
                day = (observed if observed.tzinfo else observed.replace(tzinfo=CHINA)).astimezone(CHINA).date()
                if last and day > last:
                    raise Unavailable('历史记录顺序变化')
                last = day
                if row['sourceType'] == 'W' and row['goodsName'] == name and day < end:
                    if day < start:
                        previous = previous or day
                        if day < previous:
                            break
                    daily[day].append(cents(row['price']))
                    if day>=start:
                        proof['samples'] += 1
            # 当首日缺记录时，再取窗口之前最后一个有记录的完整自然日。
            if (last and last < start and (start in daily or previous and last < previous)) or page >= int(data['pages']):
                break
        else:
            raise Unavailable('历史记录过多')
        result = price_history(daily, end)
        # 实测热门品仅返回最近 300 条，未到窗口首日时不推断更早日期没有记录。
        result.update(referenceEvidence=evidence,referencePages=page,referenceTotal=total,
                      referenceOldest=last.isoformat() if last else None,
                      referenceLimited=bool(total>=300 and last and last>=start))
        return result

    def confirm_collapse(self, publicity, audit, vanished):
        """最多复核根和两个独立区间的第一页，再核对最多三件已消失的挂牌。"""
        status = 3 if publicity else 5
        def count(low,high=None):
            params = dict(tradeStatus=status,current=1,size=100,priceMin=low)
            if high is not None:
                params['priceMax'] = high
            data = self.read(AI+'aijx3-wblwg/record/queryByCondition',params,post=True)
            n = int(data['total'])
            if (n<0 or int(data['current'])!=1 or len(data['records'])!=min(100,n)
                    or any(r['tradeStatus']!=status or cents(r['priceNum'])<low*100 or
                           high is not None and cents(r['priceNum'])>high*100 for r in data['records'])):
                raise Unavailable('缩量复核区间不符')
            return n
        if not audit.get('root') or len(vanished)<2:
            return False
        root,left,right = count(0),count(0,500),count(501)
        audit.update(recheck=[root,left,right],checked=[])
        if root!=audit['root'] or left+right!=root:
            return False
        for product in vanished[:3]:
            for name in dict.fromkeys((product['name'],product['referenceName'])):
                n = self.publicity_count(name) if publicity else self.listing(name,details=False)['count']
                audit['checked'].append([name,n])
                if n:
                    return False
        return True

    def market(self, progress, *, publicity=False, audit=None):
        """逐层核对上游总数、叶子分区和真实寄售 ID。各来源独立发布。"""
        status = 3 if publicity else 5
        label = '公示' if publicity else '在售'
        metrics = audit if audit is not None else {}
        metrics.update(pages=0,retries=0,anomalies=[],partitions=0)
        url = AI + 'aijx3-wblwg/record/queryByCondition'

        def close(a,b):
            # 活动市场翻页时会有上、下架，沿用原先 1% 或两条的差额上限。
            return abs(a-b) <= max(2, a//100) and bool(a) == bool(b)

        def read_page(params, page, retry=True):
            if metrics['pages'] >= 2500:
                raise Unavailable('数据量超出预期')
            metrics['pages'] += 1
            data = self.read(url, dict(params,current=page),post=True)
            n, pages, rows = int(data['total']), int(data['pages']), data['records']
            if (int(data['current']) != page or n < 0 or pages < 0 or pages > 2500
                    or not isinstance(rows,list) or len(rows)>100 or bool(n)!=bool(rows)
                    or (n and (not pages or pages*100<n or pages>n or page>pages))
                    or (not n and pages>1)):
                metrics['anomalies'].append([params['priceMin'],params.get('priceMax'),page,n,'分页异常'])
                if retry:
                    metrics['retries'] += 1
                    return read_page(params,page,False)
                raise Unavailable('列表分页不完整')
            return n,pages,rows

        def scan(low, high, retry=True):
            params = dict(tradeStatus=status,size=100,priceMin=low)
            if high is not None:
                params['priceMax'] = high
            expected,pages,rows = read_page(params,1)
            if low == 0 and high is None:
                metrics['root'] = expected
            offers = {}
            incomplete = False
            if pages>20 and high!=low:
                mid = (low+high)//2 if high is not None else max(100,low*2)
                if mid>1000000:
                    raise Unavailable('价格区间异常')
                left,a,r = scan(low,mid)
                right,b,s = scan(mid+1,high)
                left.update(right)
                offers, subtotal, raw = left, a+b, r+s
            else:
                metrics['partitions'] += 1
                if pages > 101:
                    raise Unavailable('分区过大')
                subtotal,raw = expected,0
                for page in range(1,pages+1):
                    if page>1:
                        n,p,rows = read_page(params,page)
                        if not close(expected,n) or p!=pages:
                            incomplete = True
                            break
                    raw += len(rows)
                    for row in rows:
                        name,price,uid = row['wgName'],cents(row['priceNum']),row['recordId']
                        if (row['tradeStatus']!=status or not isinstance(name,str) or not name.strip()
                                or len(name)>128 or type(uid) not in (int,str) or not uid or price%100
                                or price<low*100 or high is not None and price>high*100):
                            raise Unavailable(f'{label}列表字段异常')
                        offers[str(uid)] = (name,price,row.get('goodsId'))
                    progress(f'已核对 {metrics["pages"]} 页{label}记录')
            if low==0 and high is None:
                metrics.update(partitionTotal=subtotal,raw=raw,unique=len(offers),gap=expected-len(offers))
            if incomplete or not close(expected,subtotal) or not close(expected,len(offers)):
                metrics['anomalies'].append([low,high,expected,subtotal,len(offers)])
                if retry:
                    metrics['retries'] += 1
                    # 仅重读有异常的区间。大区间先复核根数，避免重复整站抓取。
                    if pages <= 20 or high==low:
                        return scan(low, high, False)
                    checked = read_page(params,1)[0]
                    if close(expected,checked) and close(checked,subtotal) and close(checked,len(offers)):
                        return offers,subtotal,raw
                raise Unavailable(f'{label}区间覆盖不足，已保留上次快照')
            return offers,subtotal,raw

        offers,_,_ = scan(0,None)
        if not offers:
            raise Unavailable(f'未取得完整{label}列表')
        quotes = {}
        for name,price,goods in offers.values():
            if publicity:
                quotes[name] = quotes.get(name,0)+1
            else:
                q = quotes.setdefault(name,dict(low=price,count=0,goods=goods))
                q['count'] += 1
                q['low'] = min(price,q['low'])
        metrics['names'] = len(quotes)
        return quotes


def price_history(daily, end):
    """每日均价按分四舍五入，沿用值仅为画图使用，不参与统计和预警。"""
    def mean(values):
        return int((Decimal(sum(values)) / len(values)).to_integral_value(rounding=ROUND_HALF_UP))
    start = end - timedelta(days=30)
    prior = max((d for d, values in daily.items() if d < start and values), default=None)
    last = mean(daily[prior]) if prior else None
    prices, trend = [], []
    for i in range(30):
        day = start + timedelta(days=i)
        values = daily.get(day, ())
        if values:
            last = mean(values)
            prior = day
            prices.extend(values)
        trend.append(dict(day=day.isoformat(), price=last, samples=len(values),
                          sourceDay=prior.isoformat() if prior else None))
    return dict(average=mean(prices) if prices else None, high=max(prices, default=None),
                bottom=min(prices, default=None), samples=len(prices), trend=trend,
                referenceDays=sum(bool(r['samples']) for r in trend))


def cents(value):
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or amount <= 0 or amount > 10**12 or amount != int(amount):
        raise Unavailable('报价精度异常')
    return int(amount)
