"""OVH 上的只读行情服务。仅绑定回环，所有上游请求限于已知外观和固定来源。"""
import base64
from collections import defaultdict
import gzip
import http.client
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlsplit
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

    def _download(self, url, payload, headers, cap):
        target = urlsplit(url)
        host = target.hostname
        if target.scheme != 'https' or host not in {'node.jx3box.com','icon.jx3box.com','trade-api.seasunwbl.com','www.aijx3.cn'}:
            raise Unavailable('无效来源')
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
        self.wake = {k:threading.Event() for k in ('market','publicity','catalog')}
        self.last_manual = defaultdict(int)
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
        for path in (ROOT/'catalog/preview.json', ROOT/'catalog/market-backup.json'):
            if path.is_file():
                old = read(path)
                self.archive.record(dict(started=old.get('started',old.get('time')),rows=old['rows']),self.market_day())
        if (state/'market.json').exists():
            self.archive.record(self.boards['market'],self.market_day())
        if 'publicity' not in self.boards:
            notice = read(ROOT/'catalog/publicity.json')
            self.boards['publicity'] = dict(started=notice['started'],finished=notice['finished'],rows=notice['counts'])
        # 内置的 goods_ 来自其他行情源，不属于魔盒的分页目录。
        self.catalog = {k:v for k,v in self.seed.items() if not k.startswith('goods_')}
        self.catalog.update(self.boards.get('catalog', {}).get('rows', {}))
        self.reindex()
        self.references = {}
        for key in self.products:
            path = self.state / (key+'.history.json')
            if path.exists():
                self.index_history(key, read(path))

    @staticmethod
    def market_day():
        return beijing_day(now())

    def index_history(self, key, quote):
        with self.guard:
            self.references[key] = {k:quote[k] for k in
                ('referenceTime','average','samples','high','bottom') if k in quote}

    @staticmethod
    def reference_day():
        # 中国时间 00:10 切换到新窗口。零点后已完成的新窗口无需再取一次。
        return ((now()+8*3600-600)//86400)*86400 - 8*3600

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
        self.products = products
        self.icons = {v['icon'] for v in items.values() if v.get('icon')}

    def collect(self, group):
        def progress(text):
            self.status[group] = text
        started = now()
        progress('正在连接')
        print('start', group, flush=True)
        new = {}
        try:
            if group == 'catalog':
                self.catalog_ready.clear()
                updates = self.feed.exterior(progress, self.catalog)
                new = {k:v for k,v in updates.items() if k not in self.catalog}
                for icon in sorted({v['icon'] for v in new.values()} - self.icons):
                    self.get_icon(icon)
                rows = self.catalog | new
            else:
                rows = self.feed.market(progress, publicity=group=='publicity')
                if group == 'market':
                    rows = {n:dict(low=q['low'],count=q['count']) for n,q in rows.items()}
            board = dict(started=started,finished=now(),rows=rows)
            if group == 'market':
                self.archive.record(board,self.market_day())
            publish(self.state / (group+'.json'),encode(board))
            with self.guard:
                self.boards[group] = board
                if group == 'catalog':
                    self.catalog = rows
                if group != 'catalog' or new:
                    self.reindex()
            progress('已更新')
            print('done',group,len(rows),flush=True)
        except Exception as exc:
            progress('更新失败，保留上次结果')
            print('retained',group,type(exc).__name__,flush=True)
        finally:
            if group == 'catalog':
                self.catalog_ready.set()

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
            interval = 300 if group == 'catalog' and self.status[group] != '已更新' else 3600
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
            q = read(path) if path.exists() else {}
            started = now()
            if not self.current_history(q) or (manual and started-q.get('referenceTime',0) >= 60):
                try:
                    data = self.feed.reference(self.products[key]['referenceName'])
                    q = dict(**data,referenceTime=started)
                    publish(path,encode(q))
                    self.index_history(key,q)
                except Exception as exc:
                    print('history retained',type(exc).__name__,flush=True)
                    return dict(quote=q,failed=['参考价'])
            return dict(quote=q,failed=[])

    def fetch(self, key, detail, manual):
        product = self.products[key]
        name, alt = product['name'], product['referenceName']
        with self.locks[key]:
            path = self.state / (key+'.json')
            q = read(path) if path.exists() else {}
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
            if q.get('listingTime' if detail else 'quoted',0) <= cutoff:
                try:
                    n = name
                    sale = self.feed.listing(n,details=detail)
                    if not sale['count'] and n != alt:
                        n, sale = alt,self.feed.listing(alt,details=detail)
                    if not detail:
                        sale.pop('prices',None)
                    else:
                        sale['listingTime'] = now()
                    q.update(**sale,quoted=now(),provider=source(n))
                except Exception:
                    failed.append('在售明细' if detail else '在售')
                    # 多页抓取期间挂牌有变化时，仍可独立更新首页总数与最低价。
                    if detail:
                        try:
                            sale = self.feed.listing(n,details=False)
                            q.update(count=sale['count'],low=sale['low'],quoted=now(),provider=source(n))
                        except Exception:
                            pass
            if detail:
                q = {k:v for k,v in q.items() if k in ('low','count','prices','provider','quoted','listingTime',
                                                        'noticeCount','noticeTime','noticeSource')}
            if q:
                publish(path,encode(q))
            if not detail:
                q = {f:q[f] for f in ('low','count','provider','quoted','noticeCount','noticeTime','noticeSource') if f in q}
            return dict(quote=q,failed=failed)

    def reply(self, request):
        op = request['op']
        if op == 'status':
            return dict(status=self.status.copy(),boards={n:[v['finished'],len(v['rows'])]
                         for n,v in self.boards.copy().items()})
        if op in ('publicity','market','catalog'):
            manual = request.get('manual') is True
            with self.guard:
                if manual and now()-self.last_manual[op]>60:
                    self.last_manual[op] = now()
                    if op != 'catalog' or self.catalog_ready.is_set():
                        if op == 'catalog':
                            self.catalog_ready.clear()
                        self.wake[op].set()
            # 旧版仍可读取完整快照。新版只接收内置目录之后追加的记录。
            incremental = op == 'catalog' and request.get('incremental') is True
            if incremental and (manual or op not in self.boards):
                self.catalog_ready.wait(35)
            board = self.boards.get(op)
            if incremental and board:
                board = dict(board, rows={k:v for k,v in board['rows'].items() if k not in self.seed})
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
