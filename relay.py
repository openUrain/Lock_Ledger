"""只读取共享行情，不传输本地账本。"""
import base64
from concurrent.futures import Future, TimeoutError
import gzip
import http.client
from io import BytesIO
import json
import re
import socket
import threading
import time

from sources import Unavailable
from daily_market import check_days

HOST = 'lock-api.openurain.com'
MAX_BYTES = 6_000_000
PUBLIC_ID = re.compile(r'(?:[a-z]{2,24}_[0-9]{1,18}|listed_[0-9a-f]{24})')


def request_body(op, params):
    fields = {'summary':set(), 'daily':{'days'}, 'market':{'manual'}, 'publicity':{'manual'}, 'catalog':{'manual','incremental'},
              'verify':{'keys'},'focus':{'manual','keys'}, 'history':{'manual','keys'}, 'detail':{'manual','keys'},
              'icon':{'number'}}
    if op not in fields or params.keys() - fields[op]:
        raise ValueError('请求参数无效')
    for flag in ('manual','incremental'):
        if type(params.get(flag, False)) is not bool:
            raise ValueError('请求参数无效')
    if op == 'daily':
        check_days(params.get('days'))
    if 'keys' in fields[op]:
        keys = params.get('keys')
        if (type(keys) is not list or not 1 <= len(keys) <= (8 if op in ('focus','verify') else 1)
                or any(type(k) is not str or not PUBLIC_ID.fullmatch(k) for k in keys)):
            raise ValueError('商品编号无效')
    if op == 'icon' and (type(params.get('number')) is not int or not 0 < params['number'] < 10**10):
        raise ValueError('图标编号无效')
    return json.dumps(dict(op=op,**params),sort_keys=True,separators=(',',':')).encode()


class Relay:
    def __init__(self):
        self.pending = {}
        self.connections = set()
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def close(self):
        self.stopped.set()
        with self.lock:
            for conn in self.connections:
                if conn.sock:
                    try:
                        conn.sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                conn.close()

    def _post(self, body, timeout):
        conn = http.client.HTTPSConnection(HOST,timeout=min(timeout,10))
        with self.lock:
            if self.stopped.is_set():
                raise Unavailable('已暂停')
            self.connections.add(conn)
        try:
            conn.request('POST','/api/v1/query',body,{'Content-Type':'application/json',
                         'Accept-Encoding':'gzip','User-Agent':'LockLedger/1.3.10'})
            response = conn.getresponse()
            if response.status in (429,503):
                return None
            if response.status == 400:
                raise Unavailable('HTTP 400')
            if response.status != 200:
                raise Unavailable('行情暂不可用，已保留缓存')
            raw = response.read(MAX_BYTES+1)
            if len(raw) > MAX_BYTES:
                raise ValueError
            if response.getheader('Content-Encoding') == 'gzip':
                with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                    raw = stream.read(MAX_BYTES+1)
            if len(raw) > MAX_BYTES:
                raise ValueError
            result = json.loads(raw)
            if type(result) is not dict or result.get('ok') is not True or type(result.get('data')) is not dict:
                raise ValueError
            return result['data']
        finally:
            with self.lock:
                self.connections.discard(conn)
                conn.close()

    def call(self, op, timeout=25, **params):
        body = request_body(op,params)
        limit = min(timeout,180 if op in ('detail','history') else 25)
        with self.lock:
            if self.stopped.is_set():
                raise Unavailable('已暂停')
            owner = body not in self.pending
            job = self.pending.setdefault(body,Future())
        if not owner:
            try:
                return job.result(timeout=limit+1)
            except TimeoutError:
                raise Unavailable('行情请求超时，已保留缓存') from None
        try:
            end = time.monotonic()+limit
            for delay in (0,3,4,6,8) + (8,)*20:
                if time.monotonic()+delay >= end:
                    break
                if self.stopped.wait(delay):
                    raise Unavailable('已暂停')
                remaining = end-time.monotonic()
                if remaining <= 0:
                    break
                try:
                    data = self._post(body,remaining)
                except (OSError,http.client.HTTPException,ValueError,EOFError):
                    raise Unavailable('无法连接行情服务，已保留本地缓存') from None
                if data is not None:
                    job.set_result(data)
                    return data
            raise Unavailable('行情更新中，请稍后重试')
        except Exception as exc:
            job.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.pending.pop(body,None)

    def exterior(self, progress, manual=False):
        progress('正在检查新图标')
        result = self.call('catalog',manual=manual,incremental=True)
        board = result['board']
        if not board:
            suffix = '魔盒连接失败，稍后自动重试' if '失败' in result['status'] else '目录同步中'
            raise Unavailable(suffix+'，正在使用本地目录')
        self.catalog_status = result['status']
        self.catalog_time = board['finished']
        return board['rows']

    def icon(self, number):
        from PIL import Image
        raw = base64.b64decode(self.call('icon',number=number)['image'],validate=True)
        with Image.open(BytesIO(raw)) as img:
            if img.format != 'PNG' or max(img.size)>512:
                raise Unavailable('图标格式异常')
            img.verify()
        with Image.open(BytesIO(raw)) as img:
            img.load()
        return raw
