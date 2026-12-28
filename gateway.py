"""只读 WSGI 边界。与本机维护协议共享一个 Collector，不开放维护指令。"""
from collections import OrderedDict
from daily_market import check_days
from http import HTTPStatus
import json
import logging
import queue
import threading
import time


def validate(req, collector):
    if type(req) is not dict or type(req.get('op')) is not str:
        raise ValueError
    op = req['op']
    allowed = {'op', 'manual'}
    if type(req.get('manual', False)) is not bool:
        raise ValueError
    if op == 'catalog':
        allowed.add('incremental')
        if type(req.get('incremental', False)) is not bool:
            raise ValueError
    elif op == 'daily':
        allowed = {'op','days'}
        check_days(req.get('days'))
    elif op == 'icon':
        allowed = {'op', 'number'}
        n = req.get('number')
        if type(n) is not int or not 0 < n < 10**10 or n not in collector.icons:
            raise ValueError
    elif op in ('focus', 'detail', 'history'):
        allowed.add('keys')
        keys = req.get('keys')
        if type(keys) is not list or not 1 <= len(keys) <= (8 if op == 'focus' else 1):
            raise ValueError
        if any(type(k) is not str or not 1 <= len(k) <= 80 or k not in collector.products for k in keys):
            raise ValueError
        if len(set(keys)) != len(keys):
            raise ValueError
    elif op not in ('market', 'publicity'):
        raise ValueError
    if req.keys() - allowed:
        raise ValueError
    return op


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


class Budget:
    def __init__(self):
        self.clients = OrderedDict()
        self.lock = threading.Lock()

    def accept(self, client, cost):
        with self.lock:
            now = time.monotonic()
            for key, capacity, rate in ((None, 260, 28), (client, 65, 2)):
                balance, last = self.clients.pop(key, (capacity, now))
                balance = min(capacity, balance + (now - last) * rate)
                self.clients[key] = (max(0, balance - cost), now)
                if balance < cost:
                    return False
            if len(self.clients) > 4096:
                self.clients.popitem(last=False)
            return True


class Gateway:
    def __init__(self, collector, workers=2):
        self.c = collector
        self.budget = Budget()
        self.tasks = queue.PriorityQueue(48)
        self.lock = threading.Lock()
        self.inflight = set()
        self.after = {}
        self.snapshot = {}
        for _ in range(workers):
            threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        while True:
            _, tag = self.tasks.get()
            op, key = tag
            try:
                if op == 'history':
                    self.c.history(key, False)
                elif op == 'icon':
                    self.c.get_icon(key)
                else:
                    self.c.fetch(key, True, True)
            except Exception as exc:
                print('query retained', op, type(exc).__name__, flush=True)
            finally:
                with self.lock:
                    self.inflight.discard(tag)
                    self.after[tag] = time.monotonic() + (60 if op == 'detail' else 30)
                self.tasks.task_done()

    def enqueue(self, op, key, priority=0):
        tag = (op, key)
        with self.lock:
            if tag in self.inflight or self.after.get(tag, 0) > time.monotonic():
                return
            if priority and self.tasks.qsize() >= 32:
                return
            try:
                self.tasks.put_nowait((priority, tag))
                self.inflight.add(tag)
            except queue.Full:
                pass

    def query(self, req, op):
        c = self.c
        if op == 'daily':
            return c.archive.read(req['days'],c.market_day())
        if op in ('catalog', 'publicity', 'market'):
            # 手动操作只能重新读取共享快照，绝不唤醒全站采集。
            board = c.boards.get(op)
            if not board or not board['rows']:
                return None
            if op == 'catalog' and req.get('incremental'):
                board = dict(board, rows={k:v for k,v in board['rows'].items() if k not in c.seed})
            data = dict(board=board, status=c.status.get(op, '已更新'))
            if op == 'market':
                with c.guard:
                    data['references'] = c.references.copy()
                data['dailyVersions'] = c.archive.versions(c.market_day())
            return data
        if op == 'icon':
            n = req['number']
            if not (c.state / f'{n}.png').is_file():
                self.enqueue(op, n)
                return None
            return dict(image=c.get_icon(n))
        results = {}
        for key in req['keys']:
            history = op == 'history'
            path = c.state / (key + ('.history.json' if history else '.json'))
            q = json.loads(path.read_bytes()) if path.exists() else {}
            if op == 'focus':
                q = {k:v for k,v in q.items() if k not in ('prices','listingTime')}
                # 单品明细缺失时也能直接读取已完成的公示和在售快照。
                product = c.products[key]
                for source, stamp in (('market','quoted'), ('publicity','noticeTime')):
                    board = c.boards.get(source)
                    if not board or not board['rows'] or board['started'] <= q.get(stamp,0):
                        continue
                    rows = board['rows']
                    value = rows.get(product['referenceName'],rows.get(product['name']))
                    if source == 'market':
                        q.update(low=value['low'] if value else None, count=value['count'] if value else 0,
                                 provider='爱剑三 · 万宝楼在售快照', quoted=board['started'])
                    else:
                        q.update(noticeCount=value if value is not None else 0,
                                 noticeSource='爱剑三 · 万宝楼公示快照', noticeTime=board['started'])
                if not c.current_history(c.references.get(key,{})):
                    self.enqueue('history', key, 1)
                q.update(c.references.get(key, {}))
            elif history:
                if not c.current_history(q):
                    self.enqueue(op, key)
            elif q.get('listingTime', 0) < time.time() - (60 if req.get('manual') else 3600):
                self.enqueue(op, key)
            if op != 'focus' and not q:
                return None
            results[key] = dict(quote=q, failed=[], pending=(op,key) in self.inflight)
        return results

    def __call__(self, env, start_response):
        def send(code, data=None, raw=None):
            if raw is None:
                raw = json.dumps(dict(ok=True,data=data) if code == 200 else dict(ok=False),
                                 ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
            headers = [('Content-Type','application/json; charset=utf-8'), ('Cache-Control','no-store'),
                       ('Content-Length',str(len(raw))), ('X-Content-Type-Options','nosniff')]
            if code in (429,503):
                headers.append(('Retry-After','3'))
            start_response(str(code)+' '+HTTPStatus(code).phrase,headers)
            return [raw]
        try:
            client = env.get('REMOTE_ADDR','local')
            if not self.budget.accept(client, 1):
                return send(429)
            path = env['PATH_INFO']
            if env.get('QUERY_STRING'):
                return send(400)
            if path == '/healthz' and env['REQUEST_METHOD'] == 'GET':
                return send(200, raw=b'{"ok":true}')
            if path != '/api/v1/query':
                return send(404)
            if env['REQUEST_METHOD'] != 'POST':
                return send(405)
            size = int(env.get('CONTENT_LENGTH') or '0')
            if not 0 < size <= 2048 or env.get('CONTENT_TYPE','').split(';')[0].strip() != 'application/json':
                return send(400)
            req = json.loads(env['wsgi.input'].read(size).decode('utf8'), object_pairs_hook=unique_fields)
            op = validate(req, self.c)
            if not self.budget.accept(client, 3 if op in ('market','catalog','detail','daily') else 1):
                return send(429)
            if op in ('market','catalog','publicity'):
                cache_key = (op,req.get('incremental',False))
                with self.lock:
                    until, raw = self.snapshot.get(cache_key,(0,None))
                    if time.monotonic() >= until:
                        data = self.query(req, op)
                        if data is None:
                            return send(503)
                        raw = json.dumps(dict(ok=True,data=data),ensure_ascii=False,
                                         separators=(',',':'),allow_nan=False).encode()
                        self.snapshot[cache_key] = (time.monotonic()+10,raw)
                return send(200, raw=raw)
            data = self.query(req, op)
            return send(503) if data is None else send(200, data)
        except (ValueError, RecursionError):
            return send(400)
        except Exception:
            return send(503)


def make_http(collector):
    from waitress import create_server
    # 只信任本机 Caddy 覆写的客户端地址。禁止在错误页输出追踪信息。
    logging.getLogger('waitress').setLevel(logging.ERROR)
    return create_server(Gateway(collector), host='127.0.0.1', port=18764, threads=5,
                         trusted_proxy='127.0.0.1', trusted_proxy_headers={'x-forwarded-for'},
                         connection_limit=40, channel_timeout=12, cleanup_interval=3,
                         max_request_header_size=8192, max_request_body_size=2049,
                         expose_tracebacks=False)
