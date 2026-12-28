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
CREATE TABLE IF NOT EXISTS market_day_sources(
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


def encode_sources(day, sources, rows):
    if not isinstance(sources,dict) or any(name not in rows or v not in ('wbl','aijx3') for name,v in sources.items()):
        raise ValueError('日报来源异常')
    raw = json.dumps(sources,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    return day,hashlib.sha256(raw.encode()).hexdigest(),raw


def source_versions(conn,today):
    return {str(d):v for d,v in conn.execute(
        'SELECT day,version FROM market_day_sources WHERE day BETWEEN ? AND ?', (today-WINDOW+1,today))}


def save(conn, records, today, sources=()):
    conn.executemany('INSERT OR REPLACE INTO market_days VALUES (?,?,?)', records)
    conn.executemany('DELETE FROM market_day_sources WHERE day=?',[(r[0],) for r in records])
    conn.executemany('INSERT OR REPLACE INTO market_day_sources VALUES (?,?,?)', sources)
    conn.execute('DELETE FROM market_day_sources WHERE day < ?', (today-WINDOW+1,))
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
            previous = conn.execute('SELECT payload FROM market_day_sources WHERE day=?',(day,)).fetchone()
            sources = json.loads(previous[0]) if previous else {}
            changed = False
            for name,q in board['rows'].items():
                if not single and sources.get(name)=='wbl':
                    continue
                if name not in rows or ts > rows[name][2] or (single and ts == rows[name][2]):
                    value = [q['low'],q['count'],ts]
                    source = 'wbl' if single else 'aijx3'
                    if rows.get(name)!=value or sources.get(name)!=source:
                        rows[name] = value
                        sources[name] = source
                        changed = True
            if changed:
                save(conn,[encode_day(day,rows)],today,[encode_sources(day,sources,rows)])

    def source_versions(self,today):
        with closing(sqlite3.connect(self.path)) as conn:
            return source_versions(conn,today)

    def versions(self,today):
        with closing(sqlite3.connect(self.path)) as conn:
            return versions(conn,today)

    def read(self, days, today):
        check_days(days)
        if any(not today-WINDOW < d <= today for d in days):
            raise ValueError('超出行情窗口')
        with closing(sqlite3.connect(self.path)) as conn:
            marks = ','.join('?' for _ in days)
            return {str(day):dict(version=v,rows=json.loads(raw),sourceVersion=sv,
                                  sources=json.loads(meta) if meta else {})
                    for day,v,raw,sv,meta in conn.execute(
                        f'SELECT m.day,m.version,m.payload,s.version,s.payload FROM market_days m '
                        f'LEFT JOIN market_day_sources s ON s.day=m.day WHERE m.day IN ({marks})',days)}
