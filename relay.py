"""通过本机 OpenSSH 的 ovh 配置直达远端回环。不创建本地监听端口。"""
import base64
import json
import os
from pathlib import Path
import subprocess
import threading

from sources import Unavailable


class Relay:
    def __init__(self):
        self.pending = set()
        self.lock = threading.Lock()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            for child in self.pending:
                if child.poll() is None:
                    child.terminate()

    def call(self, op, timeout=110, **params):
        ssh = str(Path(os.environ.get('SystemRoot',r'C:\Windows')) / 'System32/OpenSSH/ssh.exe') if os.name=='nt' else 'ssh'
        args = [ssh, '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=2',
                '-W', '127.0.0.1:18763', 'ovh']
        body = (json.dumps(dict(op=op,**params),separators=(',',':'))+'\n').encode()
        try:
            with self.lock:
                if self.closed:
                    raise Unavailable('已暂停')
                child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.pending.add(child)
            try:
                raw, _ = child.communicate(body,timeout=timeout)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise Unavailable('OVH 读取超时，保留本地缓存') from None
            finally:
                with self.lock:
                    self.pending.discard(child)
            if child.returncode or not raw:
                raise Unavailable('无法连接 OVH，请检查 ssh ovh。已保留缓存')
            result = json.loads(raw)
            if not result.get('ok'):
                raise Unavailable('OVH 行情暂不可用，已保留缓存')
            return result['data']
        except (OSError,ValueError):
            raise Unavailable('无法读取 OVH 行情，已保留本地缓存') from None

    def exterior(self, progress, manual=False):
        progress('通过 SSH 读取 OVH 目录')
        result = self.call('catalog',manual=manual,incremental=True)
        board = result['board']
        if not board:
            suffix = '魔盒连接失败，稍后自动重试' if '失败' in result['status'] else '目录同步中'
            raise Unavailable('OVH '+suffix+'，正在使用本地目录')
        self.catalog_status = result['status']
        self.catalog_time = board['finished']
        return board['rows']

    def icon(self, number):
        from io import BytesIO
        from PIL import Image
        raw = base64.b64decode(self.call('icon',number=number)['image'],validate=True)
        with Image.open(BytesIO(raw)) as img:
            if img.format != 'PNG' or max(img.size)>512:
                raise Unavailable('图标格式异常')
            img.verify()
        with Image.open(BytesIO(raw)) as img:
            img.load()
        return raw
