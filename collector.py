"""OVH 上的只读行情服务。仅绑定回环，所有上游请求限于已知外观和固定来源。"""
import base64
from collections import defaultdict, Counter
import gzip
import http.client
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs
import hashlib
import json
import os
from pathlib import Path
import socketserver
import threading
import time

from daily_market import Archive, beijing_day
from public_catalog import build_index
from sources import PublicFeed, Unavailable
from quotes import (VALID_FOR, archive_snapshot, snapshot_time, merge, collapsed, reference_day,
                    snapshot_value, verified, reference_info, reference_state, trusted_time, valid_sale)

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get('STATE_DIRECTORY', '/var/lib/lock-ledger'))
PORT = 18763


def now():
    return int(time.time())


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def read(path):
    return json.loads(path.read_bytes())


def publish(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)


class ServerFeed(PublicFeed):
    """同一任务复用受信任来源的 HTTPS 连接，所有任务仍共用每站限速器。"""
    def __init__(self):
        super().__init__(timeout=45)
        self.local = threading.local()
        self.requests = Counter()

    def _download(self, url, payload, headers, cap):
        target = urlsplit(url)
        host = target.hostname
        if target.scheme != 'https' or host not in {'node.jx3box.com','icon.jx3box.com','trade-api.seasunwbl.com','www.aijx3.cn'}:
            raise Unavailable('无效来源')
        if host=='trade-api.seasunwbl.com':
            params = parse_qs(target.query)
            kind = '公示' if params.get('filter[state]')==['1'] else (
                '在售首页' if params.get('page')==['1'] else '在售续页')
            with self.lock:
                self.requests[kind] += 1
        if not hasattr(self.local,'clients'):
            self.local.clients = {}
        clients = self.local.clients
        if host not in clients:
            clients[host] = http.client.HTTPSConnection(host,timeout=self.timeout)
        conn = clients[host]
        path = target.path + (('?' + target.query) if target.query else '')
        try:
            conn.request('POST' if payload else 'GET',path,payload,
                         headers | {'Connection':'keep-alive','Accept-Encoding':'gzip'})
            response = conn.getresponse()
            if response.status != 200:
                raise HTTPError(url,response.status,'source error',response.headers,None)
            raw = response.read(cap+1)
            if len(raw) > cap:
                raise Unavailable('响应过大')
            if response.getheader('Content-Encoding') == 'gzip':
                with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                    raw = stream.read(cap+1)
            return raw
        except Exception as exc:
            conn.close()
            if isinstance(exc,(http.client.HTTPException,EOFError)):
                raise OSError('连接中断') from exc
            raise


class Collector:
    def __init__(self, state):
        self.state = state
        state.mkdir(parents=True, exist_ok=True)
        self.feed = ServerFeed()
        self.guard = threading.RLock()
        self.locks = defaultdict(threading.Lock)
        self.status = {}
        self.diagnostics = {}
        self.threads = {}
        self.health = {k:dict(failures=0) for k in ('market','publicity','history','catalog')}
        self.pending_archive = []
        self.market_revision = 0
        self.next_retry = 0
        self.next_refill = 0
        self.rounds = {k:self.load_state(k+'.rounds.json') or [] for k in ('market','publicity')}
        self.singles = {}
        self.history_failures = {}
        self.references = {}
        self.history_sources = {}
        self.wake = {k:threading.Event() for k in ('market','publicity','catalog')}
        self.catalog_ready = threading.Event()
        self.boards = {}
        self.seed = {v['key']:v for v in read(ROOT/'catalog/seed.json')}
        for job in ('catalog','publicity','market'):
            board = self.load_state(job+'.json')
            if board:
                self.boards[job] = board
                self.health[job]['success'] = board['finished']
            else:
                self.status[job] = '尚无有效缓存，等待重新采集'
        # 首轮采集完成前提供带真实采集时间的公开快照。
        if 'market' not in self.boards:
            sale = read(ROOT/'catalog/preview.json')
            self.boards['market'] = dict(started=sale['time'],finished=sale['finished'],rows=sale['rows'])
        self.archive = Archive(state, self.market_day())
        replay = []
        # 只导入有原始采集时间的在售快照。旧备份由部署工具按白名单提供。
        path = ROOT/'catalog/market-backup.json'
        if path.is_file():
            old = read(path)
            replay.append((dict(started=old.get('started',old.get('time')),rows=old['rows']),False))

        if 'publicity' not in self.boards:
            notice = read(ROOT/'catalog/publicity.json')
            self.boards['publicity'] = dict(started=notice['started'],finished=notice['finished'],rows=notice['counts'])
        # 内置的 goods_ 来自其他行情源，不属于魔盒的分页目录。
        self.catalog = {k:v for k,v in self.seed.items() if not k.startswith('goods_')}
        self.catalog.update(self.boards.get('catalog', {}).get('rows', {}))
        self.reindex()
        # 只重放有原始观测时间的单品。在旧缓存中，同义键下的无样本结果需要用规范名称复核。
        paths = set(state.glob('*.json'))
        paths.update(p.with_suffix('.json') for p in state.glob('*.bak'))
        for path in sorted(paths):
            key = path.name.split('.')[0]
            target = self.redirects.get(key,key)
            if target not in self.products:
                continue
            if path.name == key+'.history.json':
                q = self.cached(path)
                if key!=target and not key.startswith('listed_'):
                    continue
                if self.valid_history(q) and not self.needs_review(target,q):
                    self.index_history(key,q)
                elif q.get('referenceFailed'):
                    self.history_failures[target] = q['failedAt']
            elif path.name == key+'.json':
                self.record_single(target,self.cached(path),replay)
        if self.health['market'].get('success'):
            self.record_board(self.boards['market'],replay)
        try:
            self.archive.record_many(replay,self.market_day())
        except Exception as exc:
            self.pending_archive = replay
            self.problem('archive',exc)
            self.status['market'] = '快照已发布，日报待补'

    def problem(self,name,exc):
        self.diagnostics[name] = dict(error=type(exc).__name__,time=now())
        print('diagnostic',name,type(exc).__name__,flush=True)

    def recovered(self,name):
        info = self.diagnostics.get(name)
        if info and not info.get('recovered'):
            info['recovered'] = now()

    def load_state(self,name):
        path = self.state/name
        for candidate in (path,path.with_suffix('.bak')):
            try:
                raw = candidate.read_bytes()
                value = json.loads(raw)
                if name.split('.')[0] not in ('market','publicity','catalog'):
                    return self.checked_cache(value,name.endswith('.history.json'))
                if name.endswith('.rounds.json'):
                    if not isinstance(value,list) or not all(isinstance(a,dict) and
                            type(a.get('accepted')) is bool and type(a.get('started')) is int for a in value):
                        raise ValueError
                    return value[-2:]
                rows = value['rows']
                if (not isinstance(rows,dict) or not rows or type(value['started']) is not int or
                        type(value['finished']) is not int or not 0<value['started']<=value['finished']<=now()+60
                        or not value.get('audit',{}).get('accepted',True)):
                    raise ValueError
                if name=='catalog.json':
                    if not all(v['key']==k and isinstance(v['aliases'],list) and isinstance(v['name'],str)
                               and v['name'].strip() and isinstance(v['kind'],str) and
                               (v['icon'] is None or type(v['icon']) is int) for k,v in rows.items()):
                        raise ValueError
                    build_index(self.seed | rows,{})
                elif name=='market.json':
                    if not all(n.strip() and valid_sale(q) and q['count'] for n,q in rows.items()):
                        raise ValueError
                elif not all(n.strip() and type(v) is int and v>0 for n,v in rows.items()):
                    raise ValueError
                if candidate!=path:
                    self.status[name[:-5]] = '缓存损坏，使用上次有效副本'
                return value
            except FileNotFoundError:
                continue
            except OSError as exc:
                self.problem(name,exc)
            except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
                if name not in self.diagnostics or self.diagnostics[name].get('recovered'):
                    self.problem(name,exc)
                try:
                    # 相同内容只留一份，避免每次启动和查询重复堆积损坏原件。
                    bad = candidate.with_suffix('.bad-'+hashlib.sha256(raw).hexdigest()[:16])
                    if not bad.exists():
                        bad.write_bytes(raw)
                except OSError as exc:
                    self.problem(name,exc)

    def diagnostic_write(self,path,data):
        try:
            publish(path,data)
            self.recovered(path.name)
        except OSError as exc:
            self.problem(path.name,exc)

    def outcome(self,job,error=None):
        info = self.health[job]
        if error:
            info.update(error=error,errorTime=now(),failures=info['failures']+1)
        else:
            if info['failures']:
                info['recovered'] = now()
            info.update(success=now(),failures=0)

    def retry_archive(self):
        with self.guard:
            if self.pending_archive:
                self.archive.record_many(self.pending_archive,self.market_day())
                self.pending_archive.clear()
                self.market_revision += 1
                self.recovered('archive')
                if '日报待补' in self.status.get('market',''):
                    self.status['market'] = '已更新'

    def maintenance(self):
        # 在售采集和轮次间休眠都可能持续很久，利用已有回环服务的定时回调补写。
        if hasattr(self,'refill') and time.monotonic()>=self.next_refill:
            self.next_refill = time.monotonic()+15
            self.refill()
        if self.pending_archive and time.monotonic()>=self.next_retry:
            self.next_retry = time.monotonic()+60
            try:
                self.retry_archive()
            except Exception as exc:
                self.problem('archive',exc)

    def cached(self,path):
        return self.load_state(path.name) or {}

    def checked_cache(self,q,history):
        if not isinstance(q,dict):
            raise ValueError
        at = now()
        for field in ('quoted','checkedFrom','listingTime','verifiedTime','noticeTime','referenceTime','failedAt'):
            if field in q:
                if isinstance(q[field],str) and q[field].isascii() and q[field].isdigit():
                    q[field] = int(q[field])
                if not trusted_time(q[field],at):
                    raise ValueError
        for field in ('provider','noticeSource','referenceName'):
            if field in q and (not isinstance(q[field],str) or not q[field].strip()):
                raise ValueError
        if history:
            # 原始文件必须能自行证明覆盖，不能复用上次摘要的结论。
            q.pop('referenceComplete',None)
            q.pop('referenceChecked',None)
            if 'referenceTime' not in q and q.get('referenceFailed') is True and q.get('failedAt'):
                return dict(referenceFailed=True,failedAt=q['failedAt'])
            if not self.valid_history(q):
                raise ValueError
            for field in ('high','bottom','referenceDays','referencePages','referenceTotal'):
                if q.get(field) is not None and (type(q[field]) is not int or q[field]<0):
                    raise ValueError
            if (any(type(q[k]) is not bool for k in ('referenceLimited','referenceFailed') if k in q) or
                    q.get('referenceOldest') is not None and not isinstance(q['referenceOldest'],str)):
                raise ValueError
            if q['samples'] and not (0<(q.get('bottom') or q['average'])<=q['average']<=(q.get('high') or q['average'])):
                raise ValueError
            trend = q.get('trend',[])
            if not isinstance(trend,list) or len(trend)>30:
                raise ValueError
            for r in trend:
                if type(r) is int and r>0:  # 兼容早期的纯价格序列
                    continue
                if (not isinstance(r,dict) or type(r.get('samples')) is not int or r['samples']<0 or
                        not isinstance(r.get('day'),str) or
                        (r.get('price') is not None and (type(r['price']) is not int or r['price']<=0)) or
                        (r['samples'] and not r.get('price'))):
                    raise ValueError
            return reference_info(q)
        if not (q.get('quoted') or q.get('noticeTime')):
            raise ValueError
        if any(k in q for k in ('quoted','low','count','prices','listingTime')):
            if (not q.get('quoted') or not valid_sale(q) or q.get('checkedFrom',0)>q['quoted']
                    or q.get('listingTime',0)>q['quoted'] or q.get('verifiedTime',q['quoted'])!=q['quoted']):
                raise ValueError
            q.setdefault('provider','万宝楼')
            q.setdefault('low',None)
            if not q['provider'].startswith('万宝楼') or '快照' in q['provider']:
                raise ValueError
            if 'prices' in q:
                prices = q['prices']
                if (not isinstance(prices,list) or any(type(p) is not int or p<=0 for p in prices)
                        or len(prices)!=q['count'] or min(prices,default=None)!=q.get('low')
                        or q.get('listingTime',q['quoted'])!=q['quoted']):
                    raise ValueError
        if 'noticeTime' in q or 'noticeCount' in q:
            if not q.get('noticeTime') or type(q.get('noticeCount')) is not int or q['noticeCount']<0:
                raise ValueError
        return {k:q[k] for k in ('quoted','provider','low','count','checkedFrom','prices','listingTime',
                                 'noticeTime','noticeCount','noticeSource') if k in q}

    @staticmethod
    def valid_history(q):
        return (type(q.get('referenceTime')) is int and 0<q['referenceTime']<=now()+60
                and type(q.get('samples')) is int and q['samples']>=0
                and (q['samples']==0 and q.get('average') is None
                     or q['samples']>0 and type(q.get('average')) is int and q['average']>0))

    def needs_review(self,key,q):
        p = self.products[key]
        return (not q.get('samples') and q.get('referenceName')!=p['referenceName']
                and any(n!=n.strip() or ' ·' in n for n in p.get('marketNames',[])))

    def effective_board(self, board):
        # 对外沿用旧全表结构。只额外传送被直查覆盖的原始行，新端可无损恢复来源。
        rows = board['rows'].copy()
        changed = {}
        for key,direct in self.singles.items():
            if key not in self.products or not verified(direct) or now()-verified(direct)>VALID_FOR:
                continue
            product = self.products[key]
            name = product['referenceName']
            for label in dict.fromkeys([name,product['name'],*product.get('marketNames',[])]):
                if label in rows or label==name:
                    changed[label] = rows.get(label)
                    if direct.get('low'):
                        rows[label] = dict(low=direct['low'],count=direct['count'])
                    else:
                        rows.pop(label,None)
        return dict(board,rows=rows,rawDifferences=changed)

    def record_board(self,board,replay=None):
        # 启动重放已读过所有单品，运行中才检查晚到的文件。
        if replay is None:
            for path in self.state.glob('*.json'):
                if path.stem in self.products and path.stem not in self.singles:
                    self.record_single(path.stem,self.cached(path))
        rows = {}
        instant = snapshot_time(board)
        for name, q in board['rows'].items():
            p = self.exact.get(name)
            key = p['key'] if p else 'listed_'+hashlib.sha256(name.encode()).hexdigest()[:24]
            value = snapshot_value(p,board['rows']) if p else q
            if archive_snapshot(self.singles.get(key,{}),value,instant):
                rows[p['referenceName'] if p else name] = value
        if rows:
            self.archive_observation(dict(started=instant,rows=rows),False,replay)

    def archive_observation(self,board,single,replay):
        if replay is not None:
            replay.append((board,single))
            return
        try:
            self.archive.record(board,self.market_day(),single=single)
        except Exception as exc:
            self.pending_archive.append((board,single))
            self.problem('archive',exc)
            self.status['market'] = '行情已发布，日报待补'

    def record_single(self,key,q,replay=None):
        with self.guard:
            key = self.redirects.get(key,key)
            if key not in self.products or not (q.get('quoted') or q.get('noticeTime')):
                return
            if 'quoted' in q and 'provider' not in q:
                q = dict(q,provider='万宝楼')
            old = self.singles.get(key,{})
            q = merge(old,q,now())
            if q==old:
                return
            self.singles[key] = q
            self.market_revision += 1
            if (type(q.get('low')) is int and q['low']>0 and type(q.get('count')) is int and
                    q['count']>0 and type(q.get('quoted')) is int and 0<q['quoted']<=now()+60):
                name = self.products[key]['referenceName']
                if verified(q) and (verified(q)!=verified(old) or q['low']!=old.get('low') or q['count']!=old.get('count')):
                    self.archive_observation(dict(started=q['quoted'],rows={name:q}),True,replay)

    def summaries(self):
        return {k:{field:v for field,v in q.items() if field not in ('prices','listingTime')}
                for k,q in self.singles.items() if k in self.products}


    @staticmethod
    def market_day():
        return beijing_day(now())

    def history_quote(self, key):
        # 转正后沿用有效临时键的完整趋势，下一次有效更新再写入正式键。
        source = self.history_sources.get(key,key)
        q = self.cached(self.state / (source+'.history.json'))
        if not self.valid_history(q) or self.needs_review(key,q):
            return {}
        return q

    def index_history(self, key, quote):
        with self.guard:
            source = key
            key = self.redirects.get(key,key)
            prior = self.references.get(key,{}).get('referenceTime',0)
            observed = quote.get('referenceTime',0)
            if key not in self.products or observed<prior:
                return
            if observed==prior and source!=key and self.history_sources.get(key)==key:
                return
            self.history_failures.pop(key,None)
            self.history_sources[key] = source
            reference_info(quote)
            self.references[key] = {k:quote[k] for k in
                ('referenceTime','average','samples','high','bottom','referenceDays','referenceLimited',
                 'referencePages','referenceComplete','referenceChecked') if k in quote}
            if quote.get('referenceFailed'):
                self.history_failures[key] = quote.get('failedAt',now())
            self.market_revision += 1

    @staticmethod
    def reference_day():
        # 中国时间 00:10 切换到新窗口。零点后已完成的新窗口无需再取一次。
        return reference_day(now())

    @classmethod
    def current_history(cls, quote):
        return trusted_time(quote.get('referenceTime'),now()) and quote['referenceTime'] >= cls.reference_day()

    def collect_history(self):
        window = self.reference_day()
        products = self.products.copy()
        market = self.boards.get('market',{}).get('rows',{})
        # 跨日重排时优先未覆盖的商品，避免上轮尾部因断线被反复跳过。
        # 上线时仅主动复核高样本旧均价。其他旧键由重点查询或下一次日更接续。
        priority = {k for k,q in self.references.copy().items() if k in products and
                    q.get('samples',0)>=300 and not q.get('referenceChecked') and
                    reference_state(q,now())=='review'}
        keys = sorted(products, key=lambda k:(k not in priority,
            self.references.get(k,{}).get('referenceTime',0)//86400,
            -market.get(products[k]['referenceName'],{}).get('count',0)))
        failed = 0
        for i, key in enumerate(keys,1):
            if window != self.reference_day():
                return None
            if (key in priority or key in self.history_failures or not self.current_history(self.references.get(key,{}))) and key in self.products:
                try:
                    if self.history(key,key in priority)['failed']:
                        failed += 1
                except (KeyError, OSError, ValueError):
                    failed += 1
            self.health['history']['progress'] = now()
            self.status['history'] = f'{i}/{len(keys)} 待重试 {failed}'
        return failed

    def schedule_history(self):
        self.threads['history'] = threading.current_thread()
        while True:
            try:
                failed = self.collect_history()
                if failed is None:
                    continue
                self.outcome('history','待重试' if failed else None)
                print('history', self.status.get('history'),flush=True)
                # 半小时补齐新目录，失败项延后重试，不重复采集今天已完成的条目。
                delay = 900 if failed else 1800
            except Exception as exc:
                self.outcome('history',type(exc).__name__)
                print('history retained',type(exc).__name__,flush=True)
                delay = 300
            time.sleep(min(delay, 86400 - (now()+8*3600-600)%86400))

    def reindex(self):
        items = self.seed | self.boards.get('catalog', {}).get('rows', {})
        exact, products, _, _ = build_index(items, {})
        for group in ('market', 'publicity'):
            for name in self.boards.get(group,{}).get('rows',{}):
                if name not in exact:
                    key = 'listed_' + hashlib.sha256(name.encode()).hexdigest()[:24]
                    products[key] = dict(name=name,referenceName=name,key=key)
        self.exact = exact
        self.redirects = {k:exact[v['name']]['key'] for k,v in items.items() if k not in products}
        for name,p in exact.items():
            old = 'listed_' + hashlib.sha256(name.encode()).hexdigest()[:24]
            self.redirects[old] = p['key']
        self.products = products
        for old in (self.singles.keys() | self.references.keys()) & self.redirects.keys():
            new = self.redirects[old]
            if old in self.singles:
                self.record_single(new,self.singles.pop(old))
            if old in self.references:
                self.index_history(self.history_sources.pop(old,old),self.references.pop(old))
        self.icons = {v['icon'] for v in items.values() if v.get('icon')}

    def collect(self, group):
        def progress(text):
            self.status[group] = text
            self.health[group]['progress'] = now()
        started = now()
        progress('正在连接')
        print('start', group, flush=True)
        audit = dict(started=started,accepted=False)
        published = False
        try:
            if group=='market':
                self.retry_archive()
            if group == 'catalog':
                self.catalog_ready.clear()
                old = self.boards.get(group,{})
                # 每轮只深查一个到期分类，其余照常增量，超时不重扫已完成的分类。
                domains = {k.partition('_')[0] for k in self.catalog if not k.startswith(('listed_','goods_'))}
                checked = {d:old.get('checkedDomains',{}).get(d,old.get('reconciled',0)) for d in domains}
                due = min((d for d in domains if started-checked[d]>=86400),
                          key=lambda d:(checked[d],d),default=None)
                updates = self.feed.exterior(progress,self.catalog,reconcile=due)
                if due:
                    checked[due] = started
                new = {k:v for k,v in updates.items() if k not in self.catalog}
                rows = self.catalog | new
                pending = set(old.get('missingIcons',[])) | ({v['icon'] for v in new.values()}-self.icons)
                for icon in sorted(pending)[:32]:
                    try:
                        self.get_icon(icon)
                        pending.discard(icon)
                    except (Unavailable,OSError,ValueError):
                        pass
                board = dict(started=started,finished=now(),rows=rows,missingIcons=sorted(pending),
                             checkedDomains=checked,reconciled=min(checked.values(),default=0))
            else:
                rows = self.feed.market(progress,publicity=group=='publicity',audit=audit)
                if group == 'market':
                    rows = {n:dict(low=q['low'],count=q['count']) for n,q in rows.items()}
                prior = self.boards[group]
                audit['names'] = len(rows)
                if collapsed(len(prior['rows']),len(rows)):
                    # 同一份残缺数据连续出现也不能替代独立复查。
                    categories = {}
                    for name in prior['rows']:
                        p = self.exact.get(name)
                        if p and snapshot_value(p,rows) is None:
                            categories.setdefault(p['kind'],p)
                        if len(categories)>=3:
                            break
                    audit['candidate'] = len(rows)
                    if not self.feed.confirm_collapse(group=='publicity',audit,list(categories.values())):
                        raise Unavailable('覆盖锐减，独立复核不足')
                    audit['confirmed'] = True
                board = dict(started=started,finished=now(),upstreamTime=None,rows=rows,audit=audit)
            with self.guard:
                path = self.state/(group+'.json')
                if self.health[group].get('success') and started < self.boards[group]['started']:
                    raise Unavailable('较早采集已过期')
                audit.update(accepted=True,finished=board['finished'])
                data = encode(board)
                publish(path,data)
                published = True
                self.boards[group] = board
                self.market_revision += 1
                self.recovered(path.name)
                self.diagnostic_write(path.with_suffix('.bak'),data)
                if group == 'catalog':
                    self.catalog = rows
                if group != 'catalog' or new:
                    self.reindex()
                if group=='market':
                    self.record_board(board)
            if group=='market' and hasattr(self,'sample_quotes'):
                self.sample_quotes(started)
            progress('快照已发布，日报待补' if group=='market' and self.pending_archive else
                     '已更新，部分图标待重试' if board.get('missingIcons') else '已更新')
            print('done',group,len(rows),flush=True)
        except Exception as exc:
            reason = str(exc)[:100] if isinstance(exc,Unavailable) else type(exc).__name__
            audit.update(accepted=published,finished=now(),error=reason)
            progress('快照已发布，后续处理待重试' if published else '更新失败，保留上次结果 · '+reason)
            print('published' if published else 'retained',group,reason,flush=True)
        finally:
            self.outcome(group,audit.get('error'))
            if group == 'catalog':
                self.catalog_ready.set()
            else:
                with self.guard:
                    self.rounds[group] = (self.rounds[group]+[audit])[-2:]
                    path = self.state/(group+'.rounds.json')
                    self.diagnostic_write(path,encode(self.rounds[group]))
                    self.diagnostic_write(path.with_suffix('.bak'),encode(self.rounds[group]))

    def schedule(self, group):
        # 服务滚动升级时尊重最近完整快照的启动时间。
        self.threads[group] = threading.current_thread()
        last = self.boards[group]['started'] if self.health[group].get('success') and group+'.json' not in self.diagnostics else 0
        if group=='market' and self.pending_archive:
            try:
                self.retry_archive()
            except Exception as exc:
                self.problem('archive',exc)
                last = 0
        if 0 <= now()-last < 3600:
            if group == 'catalog':
                self.catalog_ready.set()
            self.wake[group].wait(max(0,3600-(now()-last)))
        # 三个任务独立发布。公示与在售共用来源限速器和去重逻辑。
        while True:
            if group == 'catalog':
                self.wake[group].clear()
            started = time.monotonic()
            try:
                self.collect(group)
            except Exception as exc:
                self.outcome(group,type(exc).__name__)
                self.status[group] = '调度失败，稍后重试'
                print('schedule retained',group,type(exc).__name__,flush=True)
            failures = self.health[group]['failures']
            interval = min(3600,300*2**min(4,failures-1)) if failures else 3600
            if group != 'catalog':
                self.wake[group].clear()
            remaining = max(60,interval-(time.monotonic()-started))
            while group=='market' and self.pending_archive and remaining>60:
                self.wake[group].wait(60)
                remaining -= 60
                try:
                    self.retry_archive()
                except Exception as exc:
                    self.problem('archive',exc)
            self.wake[group].wait(remaining)

    def get_icon(self, number):
        with self.locks['icon-'+str(number)]:
            path = self.state / f'{number}.png'
            if not path.is_file():
                raw = self.feed.read(f'https://icon.jx3box.com/icon/{number}.png',image=True)
                if not raw.startswith(b'\x89PNG\r\n\x1a\n') or b'IEND' not in raw[-16:]:
                    raise Unavailable('图标不完整')
                publish(path,raw)
            return base64.b64encode(path.read_bytes()).decode()

    def history(self, key, manual):
        with self.locks['history-'+key]:
            path = self.state / (key+'.history.json')
            q = self.history_quote(key)
            started = now()
            if key in self.history_failures or not self.current_history(q) or (manual and started-q.get('referenceTime',0) >= 60):
                try:
                    data = self.feed.reference(self.products[key]['referenceName'])
                    candidate = self.checked_cache(dict(**data,referenceTime=started,
                        referenceName=self.products[key]['referenceName']),True)
                    raw = encode(candidate)
                    publish(path,raw)
                    self.recovered(path.name)
                    self.diagnostic_write(path.with_suffix('.bak'),raw)
                    q = candidate
                    self.index_history(key,q)
                except Exception as exc:
                    failed = dict(q,referenceFailed=True,failedAt=now())
                    self.history_failures[key] = failed['failedAt']
                    self.market_revision += 1
                    self.diagnostic_write(path,encode(failed))
                    if isinstance(exc,Unavailable) and str(exc).startswith('历史记录重叠'):
                        print('history incomplete',str(exc)[:100],flush=True)
                    print('history retained',type(exc).__name__,flush=True)
                    return dict(quote=failed,failed=['参考价'])
            elif key not in self.references:
                # 重启时暂未挂牌，重新上架后复用当期文件并恢复摘要。
                self.index_history(self.history_sources.get(key,key),q)
            return dict(quote=reference_info(q),failed=[])

    def fetch(self, key, detail, manual, *, verify_only=False):
        product = self.products[key]
        name, alt = product['name'], product['referenceName']
        with self.locks[key]:
            path = self.state / (key+'.json')
            q = merge(self.singles.get(key,{}),self.cached(path),now())
            cutoff = now() - (10 if manual else 3600)
            if self.diagnostics.get(path.name) and not self.diagnostics[path.name].get('recovered'):
                cutoff = now()+60
            failed = []
            def source(n):
                return '万宝楼' if n == name else f'万宝楼「{n}」'
            if not verify_only and q.get('noticeTime',0) <= cutoff:
                try:
                    n = name
                    count = self.feed.publicity_count(n)
                    if count == 0 and n != alt:
                        n, count = alt, self.feed.publicity_count(alt)
                    q.update(noticeCount=count,noticeSource=source(n),noticeTime=now())
                except Exception:
                    failed.append('公示')
            if (q.get('listingTime' if detail else 'quoted',0) <= cutoff
                    or detail and 'prices' not in q):
                try:
                    n = name
                    start = now()
                    sale = self.feed.listing(n,details=detail)
                    if not sale['count'] and n != alt:
                        n, sale = alt,self.feed.listing(alt,details=detail)
                    if not detail:
                        sale.pop('prices',None)
                    else:
                        sale['listingTime'] = now()
                    q = merge(q,dict(**sale,checkedFrom=start,quoted=sale.get('listingTime',now()),provider=source(n)),now())
                except Exception:
                    failed.append('在售明细' if detail else '在售')
                    # 多页抓取期间挂牌有变化时，仍可独立更新首页总数与最低价。
                    if detail:
                        try:
                            start = now()
                            sale = self.feed.listing(n,details=False)
                            q = merge(q,dict(count=sale['count'],low=sale['low'],checkedFrom=start,quoted=now(),provider=source(n)),now())
                        except Exception:
                            pass
            if detail:
                q = {k:v for k,v in q.items() if k in ('low','count','prices','provider','quoted','listingTime','checkedFrom',
                                                        'noticeCount','noticeTime','noticeSource')}
            if q:
                with self.guard:
                    q = self.checked_cache(merge(self.singles.get(key,{}),q,now()),False)
                    data = encode(q)
                    publish(path,data)
                    self.recovered(path.name)
                    self.record_single(key,q)
                    self.diagnostic_write(path.with_suffix('.bak'),data)
            if not detail:
                q = {f:q[f] for f in ('low','count','provider','quoted','noticeCount','noticeTime','noticeSource') if f in q}
            return dict(quote=q,failed=failed)

    def thread_status(self):
        return {k:dict(info,alive=bool(self.threads.get(k) and self.threads[k].is_alive()),
                       stalled=now()-max(info.get('progress',0),info.get('success',0))>5400)
                for k,info in self.health.items()}

    def daily_status(self):
        today = self.market_day()
        board = self.boards['market']
        if not self.health['market'].get('success') or beijing_day(snapshot_time(board))!=today:
            return dict(dailyGaps=None,dailyConflicts=None,dailyExplained=None)
        daily = self.archive.read([today],today).get(str(today),{})
        actual,origins = daily.get('rows',{}), daily.get('sources',{})
        rows = {}
        for name,q in board['rows'].items():
            p = self.exact.get(name)
            rows[p['referenceName'] if p else name] = snapshot_value(p,board['rows']) if p else q
        conflicts = explained = 0
        for n in rows.keys() & actual.keys():
            if [rows[n]['low'],rows[n]['count']]!=actual[n][:2]:
                if origins.get(n)=='wbl' and actual[n][2]>=snapshot_time(board):
                    explained += 1
                else:
                    conflicts += 1
        return dict(dailyGaps=len(rows.keys()-actual.keys()),dailyConflicts=conflicts,dailyExplained=explained)

    def gaps(self):
        return self.daily_status()['dailyGaps']

    def reply(self, request):
        op = request['op']
        if op == 'status':
            return dict(status=self.status.copy(),threads=self.thread_status(),diagnostics=self.diagnostics.copy(),
                        **self.daily_status(),pendingArchive=len(self.pending_archive),rounds=self.rounds,requests=dict(self.feed.requests),
                        historyFailures=len(self.products.keys() & self.history_failures.keys()),
                         queue=self.queue_stats() if hasattr(self,'queue_stats') else {},boards={n:[v['finished'],len(v['rows'])]
                         for n,v in self.boards.copy().items()})
        if op in ('publicity','market','catalog'):
            manual = request.get('manual') is True
            # 旧版仍可读取完整快照。新版只接收内置目录之后追加的记录。
            incremental = op == 'catalog' and request.get('incremental') is True
            if incremental and (manual or op not in self.boards):
                self.catalog_ready.wait(35)
            board = self.boards.get(op)
            if incremental and board:
                board = dict(board, rows={k:v for k,v in board['rows'].items() if k not in self.seed})
            if op=='market' and board:
                board = self.effective_board(board)
            return dict(board=board,status=self.status.get(op,'准备中'))
        if op == 'icon':
            number = request.get('number')
            if type(number) is int and number in self.icons:
                return dict(image=self.get_icon(number))
        if op == 'history':
            key, = request['keys']
            if key in self.products:
                return {key:self.history(key,request.get('manual') is True)}
        if op in ('detail','focus'):
            keys = request['keys']
            if not isinstance(keys,list) or not 1 <= len(keys) <= (1 if op=='detail' else 8):
                raise ValueError()
            return {key:self.fetch(key,op=='detail',request.get('manual') is True)
                    for key in dict.fromkeys(keys) if isinstance(key,str) and key in self.products}
        raise ValueError()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(12)
        try:
            req = json.loads(self.rfile.readline(4096))
            response = self.server.collector.reply(req)
            self.wfile.write(encode(dict(ok=True,data=response))+b'\n')
        except (BrokenPipeError,ConnectionResetError):
            return
        except Exception:
            self.wfile.write(b'{"ok":false}\n')


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def service_actions(self):
        self.collector.maintenance()


if __name__ == '__main__':
    with Server(('127.0.0.1',PORT),Handler) as server:
        from gateway import make_http
        worker = server.collector = Collector(STATE)
        http_server = make_http(worker)
        threading.Thread(target=http_server.run,daemon=True).start()
        threading.Thread(target=worker.schedule_history,daemon=True).start()
        for group in ('catalog','publicity','market'):
            threading.Thread(target=worker.schedule,args=(group,),daemon=True).start()
        server.serve_forever()
