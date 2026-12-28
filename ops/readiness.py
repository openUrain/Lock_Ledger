"""部署前读取原有日报目录，切换后分别验证接口、采集进度和正式发布。"""
import http.client
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time

STATE = Path('/var/lib/lock-ledger')


def baseline(folder, upgrade):
    path = folder/'market-days.sqlite'
    days = set()
    if path.is_file():
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as conn:
            days = {str(d) for d, in conn.execute('SELECT day FROM market_days')}
    if not days and (upgrade or any((folder/name).exists() for name in ('market.json','market.bak'))):
        raise RuntimeError('已有发布或在售快照但缺少历史，停止切换')
    return days


def request(data=None):
    conn = http.client.HTTPConnection('127.0.0.1',18764,timeout=4)
    try:
        if data is None:
            conn.request('GET','/healthz')
        else:
            conn.request('POST','/api/v1/query',json.dumps(data),{'Content-Type':'application/json'})
        res = conn.getresponse()
        if res.status!=200:
            raise OSError(res.status)
        reply = json.loads(res.read())
        if not reply['ok']:
            raise ValueError
        return reply.get('data')
    finally:
        conn.close()


def probe():
    if subprocess.call(['systemctl','is-active','--quiet','lock-ledger']):
        return None
    try:
        request()
        summary = request(dict(op='summary'))
        if summary['coverage']['total']<=1000:
            raise ValueError
        with socket.create_connection(('127.0.0.1',18763),4) as s:
            s.sendall(b'{"op":"status"}\n')
            state = json.loads(s.makefile().readline())['data']
        market = state['threads']['market']
        days = set(summary['dailyVersions'])
        if days:
            recent = max(days,key=int)
            if not request(dict(op='daily',days=[int(recent)]))[recent]['rows']:
                raise ValueError
        return dict(available=True,days=days,progress=market.get('progress'),
                    published=bool(market.get('success') and days and not state['pendingArchive']))
    except (OSError,ValueError,KeyError,http.client.HTTPException):
        return dict(available=False)


def observe(previous, check=probe, clock=time.monotonic, sleep=time.sleep):
    start = moved = clock()
    progress = None
    available = False
    while clock()-start < (75 if previous else 3600):
        state = check()
        if state is None:
            print('process exited',flush=True)
            return False
        if state['available']:
            if not available:
                print('query ready',flush=True)
                available = True
            if state['published'] and previous<=state['days']:
                print('history readable' if previous else 'first publication ready',flush=True)
                return True
            if state['progress'] and state['progress']!=progress:
                if progress is None:
                    print('collecting first board' if not previous else 'checking history',flush=True)
                progress,moved = state['progress'],clock()
        if not previous and (clock()-moved>=180 or not available and clock()-start>=75):
            print('startup stalled',flush=True)
            return False
        sleep(2 if previous or not available else 10)
    print('readiness timeout',flush=True)
    return False


if __name__=='__main__':
    if sys.argv[1]=='baseline':
        print(','.join(sorted(baseline(STATE,bool(sys.argv[2])))))
    else:
        expected = set(filter(None,sys.argv[2].split(',')))
        sys.exit(0 if observe(expected) else 1)
