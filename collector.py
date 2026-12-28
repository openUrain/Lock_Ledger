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
from quotes import merge, collapsed, reference_day, snapshot_value, snapshot_quote, verified, reference_info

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
        self.rounds = {k: read(state/(k+'.rounds.json')) if (state/(k+'.rounds.json')).exists() else []
                       for k in ('market','publicity')}
        self.singles = {}
        self.history_failures = {}
        self.references = {}
        self.history_sources = {}
        self.wake = {k:threading.Event() for k in ('market','publicity','catalog')}
        self.catalog_ready = threading.Event()
        self.boards = {}
        self.seed = {v['key']:v for v in read(ROOT/'catalog/seed.json')}
        for job in ('catalog','publicity','market'):
            path = state / (job + '.json')
            if path.exists():
                self.boards[job] = read(path)
        # 首轮采集完成前提供带真实采集时间的公开快照。
        if 'market' not in self.boards:
            sale = read(ROOT/'catalog/preview.json')
            self.boards['market'] = dict(started=sale['time'],finished=sale['finished'],rows=sale['rows'])
        self.archive = Archive(state, self.market_day())
        # 只导入有原始采集时间的在售快照。旧备份由部署工具按白名单提供。
        path = ROOT/'catalog/market-backup.json'
        if path.is_file():
            old = read(path)
            self.archive.record(dict(started=old.get('started',old.get('time')),rows=old['rows']),self.market_day())

        if 'publicity' not in self.boards:
            notice = read(ROOT/'catalog/publicity.json')
            self.boards['publicity'] = dict(started=notice['started'],finished=notice['finished'],rows=notice['counts'])
        # 内置的 goods_ 来自其他行情源，不属于魔盒的分页目录。
        self.catalog = {k:v for k,v in self.seed.items() if not k.startswith('goods_')}
        self.catalog.update(self.boards.get('catalog', {}).get('rows', {}))
        self.reindex()
        # 只重放有原始观测时间的单品。在旧缓存中，同义键下的无样本结果需要用规范名称复核。
        for path in state.glob('*.json'):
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
            elif path.name == key+'.json':
                self.record_single(target,self.cached(path))
        if (state/'market.json').exists():
            self.record_board(self.boards['market'])

    @staticmethod
    def cached(path):
        try:
            data = read(path)
            return data if isinstance(data,dict) else {}
        except (OSError,ValueError):
            return {}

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
            if key not in self.products or not verified(direct):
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

    def record_board(self,board):
        # 兼容带原始时标的单品文件晚于启动到达。
        for path in self.state.glob('*.json'):
            if path.stem in self.products and path.stem not in self.singles:
                self.record_single(path.stem,self.cached(path))
        rows = {}
        for name, q in board['rows'].items():
            p = self.exact.get(name)
            key = p['key'] if p else 'listed_'+hashlib.sha256(name.encode()).hexdigest()[:24]
            direct = self.singles.get(key,{})
            if verified(direct):
                # 同一报价反复出现不能延长核验时间。跨日冲突不沿用昨日直查。
                continue
            if p:
                rows[p['referenceName']] = snapshot_value(p,board['rows'])
            else:
                rows[name] = q
        if rows:
            self.archive.record(dict(started=board.get('upstreamTime') or board['started'],rows=rows),self.market_day())

    def record_single(self,key,q):
        with self.guard:
            key = self.redirects.get(key,key)
            if key not in self.products or not (q.get('quoted') or q.get('noticeTime')):
                return
            if 'quoted' in q and 'provider' not in q:
                q = dict(q,provider='万宝楼')
            q = merge(self.singles.get(key,{}),q)
            if (type(q.get('low')) is int and q['low']>0 and type(q.get('count')) is int and
                    q['count']>0 and type(q.get('quoted')) is int and 0<q['quoted']<=now()+60):
                name = self.products[key]['referenceName']
                self.archive.record(dict(started=q['quoted'],rows={name:q}),self.market_day(),single=True)
            self.singles[key] = q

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
                 'referencePages') if k in quote}

    @staticmethod
    def reference_day():
        # 中国时间 00:10 切换到新窗口。零点后已完成的新窗口无需再取一次。
        return reference_day(now())

    @classmethod
    def current_history(cls, quote):
        return quote.get('referenceTime',0) >= cls.reference_day()

    def collect_history(self):
        window = self.reference_day()
        products = self.products.copy()
        market = self.boards.get('market',{}).get('rows',{})
        # 跨日重排时优先未覆盖的商品，避免上轮尾部因断线被反复跳过。
        keys = sorted(products, key=lambda k:(
            self.references.get(k,{}).get('referenceTime',0)//86400,
            -market.get(products[k]['referenceName'],{}).get('count',0)))
        failed = 0
        for i, key in enumerate(keys,1):
            if window != self.reference_day():
                return None
            if not self.current_history(self.references.get(key,{})) and key in self.products:
                try:
                    if self.history(key,False)['failed']:
                        failed += 1
                except (KeyError, OSError, ValueError):
                    failed += 1
            self.status['history'] = f'{i}/{len(keys)} 待重试 {failed}'
        return failed

    def schedule_history(self):
        while True:
            try:
                failed = self.collect_history()
                if failed is None:
                    continue
                print('history', self.status.get('history'),flush=True)
                # 半小时补齐新目录，失败项延后重试，不重复采集今天已完成的条目。
                delay = 900 if failed else 1800
            except Exception as exc:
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
        started = now()
        progress('正在连接')
        print('start', group, flush=True)
        audit = dict(started=started,accepted=False)
        try:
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
                    # 下一独立轮次有相近覆盖及相同主体时，允许真实缩量。
                    last = (self.rounds[group] or [{}])[-1]
                    sample = sorted(rows)[:100]
                    if not (last.get('candidate') and started>last['started'] and
                            abs(len(rows)-last['names'])<=max(1,len(rows)//20) and
                            len(set(last['candidate']) & rows.keys())>=len(last['candidate'])*.9):
                        audit['candidate'] = sample
                        raise Unavailable('覆盖锐减待下一轮确认')
                    audit['confirmed'] = True
                board = dict(started=started,finished=now(),upstreamTime=None,rows=rows,audit=audit)
            with self.guard:
                path = self.state/(group+'.json')
                if path.exists() and started < self.boards[group]['started']:
                    raise Unavailable('较早采集已过期')
                audit.update(accepted=True,finished=board['finished'])
                if group=='market':
                    self.record_board(board)
                publish(path,encode(board))
                self.boards[group] = board
                if group == 'catalog':
                    self.catalog = rows
                if group != 'catalog' or new:
                    self.reindex()
            if group=='market' and hasattr(self,'sample_quotes'):
                self.sample_quotes(started)
            progress('已更新' if not board.get('missingIcons') else '已更新，部分图标待重试')
            print('done',group,len(rows),flush=True)
        except Exception as exc:
            audit.update(accepted=False,finished=now(),error=type(exc).__name__)
            progress('更新失败，保留上次结果')
            print('retained',group,type(exc).__name__,flush=True)
        finally:
            if group == 'catalog':
                self.catalog_ready.set()
            else:
                with self.guard:
                    self.rounds[group] = (self.rounds[group]+[audit])[-2:]
                    publish(self.state/(group+'.rounds.json'),encode(self.rounds[group]))

    def schedule(self, group):
        # 服务滚动升级时尊重最近完整快照的启动时间。
        last = self.boards.get(group,{}).get('started',0) if (self.state / (group+'.json')).exists() else 0
        if 0 <= now()-last < 3600:
            if group == 'catalog':
                self.catalog_ready.set()
            self.wake[group].wait(max(0,3600-(now()-last)))
        # 三个任务独立发布。公示与在售共用来源限速器和去重逻辑。
        while True:
            if group == 'catalog':
                self.wake[group].clear()
            started = time.monotonic()
            self.collect(group)
            interval = 300 if group == 'catalog' and '失败' in self.status[group] else 3600
            if group != 'catalog':
                self.wake[group].clear()
            self.wake[group].wait(max(60,interval - (time.monotonic()-started)))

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
            if not self.current_history(q) or (manual and started-q.get('referenceTime',0) >= 60):
                try:
                    data = self.feed.reference(self.products[key]['referenceName'])
                    q = dict(**data,referenceTime=started,referenceName=self.products[key]['referenceName'])
                    publish(path,encode(q))
                    self.index_history(key,q)
                except Exception as exc:
                    self.history_failures[key] = now()
                    print('history retained',type(exc).__name__,flush=True)
                    return dict(quote=q,failed=['参考价'])
            elif key not in self.references:
                # 重启时暂未挂牌，重新上架后复用当期文件并恢复摘要。
                self.index_history(self.history_sources.get(key,key),q)
            return dict(quote=reference_info(q),failed=[])

    def fetch(self, key, detail, manual):
        product = self.products[key]
        name, alt = product['name'], product['referenceName']
        with self.locks[key]:
            path = self.state / (key+'.json')
            q = merge(self.singles.get(key,{}),self.cached(path))
            cutoff = now() - (10 if manual else 3600)
            failed = []
            def source(n):
                return '万宝楼' if n == name else f'万宝楼「{n}」'
            if q.get('noticeTime',0) <= cutoff:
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
                    q = merge(q,dict(**sale,checkedFrom=start,quoted=sale.get('listingTime',now()),provider=source(n)))
                except Exception:
                    failed.append('在售明细' if detail else '在售')
                    # 多页抓取期间挂牌有变化时，仍可独立更新首页总数与最低价。
                    if detail:
                        try:
                            start = now()
                            sale = self.feed.listing(n,details=False)
                            q = merge(q,dict(count=sale['count'],low=sale['low'],checkedFrom=start,quoted=now(),provider=source(n)))
                        except Exception:
                            pass
            if detail:
                q = {k:v for k,v in q.items() if k in ('low','count','prices','provider','quoted','listingTime','checkedFrom',
                                                        'noticeCount','noticeTime','noticeSource')}
            if q:
                publish(path,encode(q))
                self.record_single(key,q)
            if not detail:
                q = {f:q[f] for f in ('low','count','provider','quoted','noticeCount','noticeTime','noticeSource') if f in q}
            return dict(quote=q,failed=failed)

    def reply(self, request):
        op = request['op']
        if op == 'status':
            return dict(status=self.status.copy(),rounds=self.rounds,requests=dict(self.feed.requests),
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
