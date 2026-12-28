"""只读 WSGI 边界。与本机维护协议共享一个 Collector，不开放维护指令。"""
from collections import OrderedDict
from daily_market import check_days
from http import HTTPStatus
import json
import logging
import queue
import re
from collections import Counter
from quotes import (merge, snapshot_quote, snapshot_value, check_state, conflict, reference_state,
                    consistent, verified)

PUBLIC_ID = re.compile(r"(?:[a-z]{2,24}_[0-9]{1,18}|listed_[0-9a-f]{24})")
import threading
import time


def validate(req, collector):
    if type(req) is not dict or type(req.get('op')) is not str:
        raise ValueError
    op = req['op']
    allowed = {'op', 'manual'}
    if type(req.get('manual', False)) is not bool:
        raise ValueError
    if op == 'summary':
        allowed = {'op'}
    elif op == 'catalog':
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
    elif op in ('focus', 'detail', 'history','verify'):
        allowed.add('keys')
        keys = req.get('keys')
        if type(keys) is not list or not 1 <= len(keys) <= (8 if op in ('focus','verify') else 1):
            raise ValueError
        if any(type(k) is not str or not PUBLIC_ID.fullmatch(k) or
               (op not in ('focus','verify') and collector.redirects.get(k,k) not in collector.products) for k in keys):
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
        self.lock = threading.RLock()
        self.inflight = set()
        self.after = {}
        self.snapshot = {}
        self.failed = {}
        self.active = set()
        self.counts = Counter()
        self.since = {}
        self.candidates = {}
        self.attempts = Counter()
        self.longest_wait = 0
        self.workers = []
        self.c.queue_stats = self.stats
        if workers:
            self.c.sample_quotes = self.sample_quotes
            self.c.refill = self.refill
            if self.c.health['market'].get('success'):
                self.sample_quotes(self.c.boards['market']['started'])
        for _ in range(workers):
            thread = threading.Thread(target=self.work, daemon=True)
            self.workers.append(thread)
            thread.start()

    def sample_quotes(self, started):
        # 每轮只建立一次候选表。等待从发现冲突的发布时间算起，跨轮保留。
        c = self.c
        board = c.boards['market']
        rows = board['rows']
        found, expiring = {}, []
        for key,q in c.singles.copy().items():
            if key not in c.products or not verified(q) or q['quoted']>=started:
                continue
            value = snapshot_value(c.products[key],rows)
            if not value and not q.get('count'):
                continue  # 官方已确认售罄，快照也没有重新上架迹象
            if not value or not consistent(q,value):
                low = (value or {}).get('low')
                delta = abs((q.get('low') or 0)-(low or 0))
                found[key] = (0 if delta else 1,-delta)
            elif started-q['quoted']>=3000:
                expiring.append((q['quoted'],key))
        ordinary = sorted({c.exact[n]['key'] for n in rows if n in c.exact}-found.keys())
        if ordinary:
            found[ordinary[(started//3600)%len(ordinary)]] = (-1,0)
        for _,key in sorted(expiring)[:2]:
            found.setdefault(key,(2,0))
        with self.lock:
            candidates = {}
            for k,(group,delta) in found.items():
                previous = self.candidates.get(k)
                since = previous[0] if previous and previous[1] in (0,1) else board['finished']
                candidates[k] = (since,group,delta,started)
            self.counts['candidates'] += len(candidates.keys()-self.candidates.keys())
            self.candidates = candidates
            self.refill()

    def refill(self):
        with self.lock:
            if not self.candidates:
                return
            now = int(time.time())
            def priority(k):
                since,group,delta,_ = self.candidates[k]
                return (-1 if group==-1 else 0 if group==1 and now-since>=300 else group,
                        since,delta,k)
            for key in sorted(self.candidates,key=priority):
                if key not in self.c.products or verified(self.c.singles.get(key,{}))>=self.candidates[key][3]:
                    self.candidates.pop(key)
                    continue
                tag = ('verify',key)
                if tag in self.inflight or ('detail',key) in self.inflight or self.after.get(tag,0)>time.monotonic():
                    continue
                if self.tasks.qsize()>=4:
                    break
                self.enqueue('verify',key,2)

    def stats(self):
        with self.lock:
            oldest = min((t for (op,_),t in self.since.items() if op=='verify'),default=None)
            now = int(time.time())
            waiting = [t for k,(t,*_) in self.candidates.items() if ('verify',k) not in self.inflight]
            conflicts = [t for t,group,_,_ in self.candidates.values() if group in (0,1)]
            return dict(verifyWait=int(time.time())-oldest if oldest else None,longestWait=self.longest_wait,
                        candidateCount=len(waiting),candidateWait=now-min(waiting) if waiting else None,
                        conflicts=len(conflicts),oldestConflict=now-min(conflicts) if conflicts else None,
                        workers=sum(w.is_alive() for w in self.workers),counts=dict(self.counts),waiting=self.tasks.qsize(),active=len(self.active),
                        oldest=min(self.since.values(),default=None),
                        failures=[k for tag,k in self.failed if tag=='history' and k in self.c.products][:20])

    def work(self):
        while True:
            _,tag = self.tasks.get()
            op,key = tag
            with self.lock:
                self.active.add(tag)
                self.counts[op+'Accepted'] += 1
                if op=='verify':
                    self.longest_wait = max(self.longest_wait,int(time.time())-self.since[tag])
            errors = []
            try:
                if op == 'history':
                    errors = self.c.history(key, True)['failed']
                elif op == 'icon':
                    self.c.get_icon(key)
                elif op == 'verify':
                    errors = self.c.fetch(key, False, True,verify_only=True)['failed']
                else:
                    errors = self.c.fetch(key, True, True)['failed']
            except Exception as exc:
                errors = ['参考价' if op=='history' else '图标' if op=='icon' else '在售明细']
                print('query retained',op,type(exc).__name__,flush=True)
            finally:
                with self.lock:
                    if op in ('verify','detail'):
                        self.snapshot.pop(('market',False),None)
                    self.active.discard(tag)
                    self.inflight.discard(tag)
                    self.since.pop(tag,None)
                    self.after[tag] = time.monotonic() + (60 if op=='detail' else 30)
                    self.counts[op+('Failed' if errors else 'Done')] += 1
                    if errors:
                        self.failed[tag] = errors
                        self.attempts[tag] += 1
                        self.after[tag] = time.monotonic()+min(900,30*2**min(self.attempts[tag]-1,5))
                    else:
                        self.failed.pop(tag,None)
                        self.attempts.pop(tag,None)
                    self.refill()
                self.tasks.task_done()

    def enqueue(self, op, key, priority=0):
        tag = (op,key)
        with self.lock:
            if op=='verify' and ('detail',key) in self.inflight:
                return 'running'
            if tag in self.inflight:
                return 'running' if tag in self.active else 'queued'
            if self.after.get(tag,0)>time.monotonic():
                return 'failed' if tag in self.failed else 'cooldown'
            if not priority or self.tasks.qsize()<32:
                try:
                    # 同级先到先服务。每级最多让后到的高优先任务插队 30 秒。
                    self.tasks.put_nowait((time.monotonic()+priority*30,tag))
                    self.inflight.add(tag)
                    self.since[tag] = int(time.time())
                    self.counts[op+'Queued'] += 1
                    return 'queued'
                except queue.Full:
                    pass
            self.counts[op+'Deferred'] += 1
            return 'deferred'

    def summary(self):
        with self.c.guard:
            references = {k:dict(q,referenceFailed=True) if k in self.c.history_failures else q
                          for k,q in self.c.references.items() if k in self.c.products}
            missing = (self.c.history_failures.keys() & self.c.products.keys()) - references.keys()
            now = int(time.time())
            groups = Counter(reference_state(q,now) for q in references.values())
            groups['missing'] += len(self.c.products)-len(references)
            unavailable = sum(q.get('referenceFailed',False) and reference_state(q,now)=='priced'
                              for q in references.values())
            return dict(references=references,failedReferences=sorted(missing),singles=self.c.summaries(),
                        verifySupported=True,dailyVersions=self.c.archive.versions(self.c.market_day()),
                        dailySources=self.c.archive.source_versions(self.c.market_day()),
                        coverage=dict(total=len(self.c.products),categories=dict(groups),
                            eligible=groups['priced']-unavailable,
                            failed=len(self.c.products.keys() & self.c.history_failures.keys()),
                            current=sum(self.c.current_history(q) for q in references.values())))

    def query(self, req, op):
        c = self.c
        if op == 'summary':
            return self.summary()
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
                    data['board'] = c.effective_board(board)
                    data.update(self.summary())
            return data
        if op == 'icon':
            n = req['number']
            if not (c.state / f'{n}.png').is_file():
                self.enqueue(op, n)
                return None
            return dict(image=c.get_icon(n))
        results = {}
        for requested in req['keys']:
            key = c.redirects.get(requested,requested)
            if key not in c.products:
                results[requested] = dict(quote={},failed=['编号失效'],pending=False,state='invalid')
                continue
            operation = 'history' if op=='focus' else op
            tag = operation,key
            history = c.references.get(key,{})
            if key in c.history_failures:
                history = dict(history,referenceFailed=True)
            if op=='history':
                q = c.history_quote(key)
                if key in c.history_failures:
                    q['referenceFailed'] = True
            else:
                q = merge(c.singles.get(key,{}),c.cached(c.state/(key+'.json')))
                # 一小时内也可能已发布更新的全表，旧明细只能作为上次观测。
                if op in ('focus','verify','detail'):
                    for source in (('market',) if op=='detail' else ('market','publicity')):
                        board = c.boards.get(source)
                        if board and board['rows'] and (op!='detail' or q):
                            q = merge(q,snapshot_quote(c.products[key],board,source=='publicity'))
                if op in ('focus','verify'):
                    q = {k:v for k,v in q.items() if k not in ('prices','listingTime')}
                    if op=='focus':
                        q.update(history)
            with self.lock:
                # 重点商品优先复核；已核查但覆盖受限的记录不在轮询中反复消耗配额。
                inspect_old = (operation=='history' and
                               (not history.get('referenceChecked') or req.get('manual') and not history.get('referenceComplete'))
                               and time.time()-history.get('referenceTime',0)>=60)
                if (operation=='history' and not history.get('referenceFailed') and c.current_history(history) and (op=='focus' or q)
                        and not inspect_old and tag not in self.inflight and tag not in self.failed):
                    state = 'complete' if history.get('samples') else 'empty'
                    self.failed.pop(tag,None)
                elif operation=='verify' and check_state(q,int(time.time()))=='已核验' and not (
                        req.get('manual') and time.time()-verified(q)>=10):
                    state = 'complete' if q.get('count') else 'empty'
                elif operation=='detail' and tag not in self.inflight and tag not in self.failed and (
                        not conflict(q) and 'prices' in q and q.get('listingTime',0)>=time.time()-(60 if req.get('manual') else 3600)):
                    state = 'complete' if q.get('count') else 'empty'
                else:
                    state = self.enqueue(operation,key,int(op in ('focus','verify')))
                    if state=='cooldown':
                        state = 'complete' if q and op!='verify' and not conflict(q) else 'deferred'
                failed = list(self.failed.get(tag,[])) if state=='failed' else []
            if not q and op not in ('focus','verify') and state in ('queued','running','deferred'):
                return None
            results[requested] = dict(quote=q,failed=failed,pending=state in ('queued','running'),
                                      state=state,canonical=key)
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
                if (any(not t.is_alive() for t in self.c.threads.values()) or
                        any(not t.is_alive() for t in self.workers)):
                    return send(503)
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
            if not self.budget.accept(client, 3 if op in ('market','catalog','detail','daily','summary') else 1):
                return send(429)
            if op in ('market','catalog','publicity'):
                cache_key = (op,req.get('incremental',False))
                with self.lock:
                    revision = self.c.market_revision
                    until, raw, saved = self.snapshot.get(cache_key,(0,None,None))
                    if time.monotonic() >= until or saved!=revision:
                        data = self.query(req, op)
                        if data is None:
                            return send(503)
                        raw = json.dumps(dict(ok=True,data=data),ensure_ascii=False,
                                         separators=(',',':'),allow_nan=False).encode()
                        self.snapshot[cache_key] = (time.monotonic()+10,raw,revision)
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
