"""全市场在售日报。价格单位为分，日期为北京时间自然日序号。"""
from contextlib import closing
import hashlib
import json
import sqlite3

WINDOW = 90
PAGE = 7
SCHEMA = """
CREATE TABLE IF NOT EXISTS market_days(
 day INTEGER PRIMARY KEY, version TEXT NOT NULL, payload TEXT NOT NULL
);
"""


def beijing_day(timestamp):
    return (timestamp + 28800) // 86400


def check_days(days):
    if (type(days) is not list or not 1 <= len(days) <= PAGE
            or any(type(day) is not int or not 0 < day < 100000 for day in days)
            or len(set(days)) != len(days)):
        raise ValueError('无效行情日期')


def encode_day(day, rows):
    if not isinstance(rows,dict) or not rows:
        raise ValueError('缺少在售记录')
    for name, entry in rows.items():
        if (not isinstance(name,str) or not name or not isinstance(entry,list) or len(entry)!=3
                or any(type(n) is not int or n <= 0 for n in entry)
                or beijing_day(entry[2]) != day):
            raise ValueError('在售记录异常')
    payload = json.dumps(rows,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    return day, hashlib.sha256(payload.encode()).hexdigest(), payload


def versions(conn, today):
    return {str(day):v for day,v in conn.execute(
        'SELECT day,version FROM market_days WHERE day BETWEEN ? AND ?', (today-WINDOW+1,today))}


def save(conn, records, today):
    conn.executemany('INSERT OR REPLACE INTO market_days VALUES (?,?,?)', records)
    conn.execute('DELETE FROM market_days WHERE day < ?', (today-WINDOW+1,))


class Archive:
    """服务端按名称保留每个自然日最后一笔有效在售报价，不将下架记为零。"""
    def __init__(self, folder, today):
        self.path = folder / 'market-days.sqlite'
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript(SCHEMA)
            save(conn, [], today)

    def record(self, board, today, *, single=False):
        ts = board['started']
        day = beijing_day(ts)
        if not today-WINDOW < day <= today:
            return
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            old = conn.execute('SELECT payload FROM market_days WHERE day=?',(day,)).fetchone()
            rows = json.loads(old[0]) if old else {}
            for name,q in board['rows'].items():
                if name not in rows or ts > rows[name][2] or (single and ts == rows[name][2]):
                    rows[name] = [q['low'],q['count'],ts]
            save(conn,[encode_day(day,rows)],today)

    def versions(self,today):
        with closing(sqlite3.connect(self.path)) as conn:
            return versions(conn,today)

    def read(self, days, today):
        check_days(days)
        if any(not today-WINDOW < d <= today for d in days):
            raise ValueError('超出行情窗口')
        with closing(sqlite3.connect(self.path)) as conn:
            marks = ','.join('?' for _ in days)
            return {str(day):dict(version=v,rows=json.loads(raw)) for day,v,raw in conn.execute(
                f'SELECT day,version,payload FROM market_days WHERE day IN ({marks})',days)}
