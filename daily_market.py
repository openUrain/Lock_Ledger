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
        self.record_many([(board,single)],today)

    def record_many(self, observations, today):
        """按日合并重放，冲突快照不能改写直查，同秒优先官方。"""
        groups = {}
        for board,single in observations:
            ts = board['started']
            day = beijing_day(ts)
            if today-WINDOW < day <= today:
                groups.setdefault(day,[]).append((ts,single,board['rows']))
        if not groups:
            return
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            records,metadata = [],[]
            for day,updates in groups.items():
                old = conn.execute('SELECT m.payload,s.payload FROM market_days m LEFT JOIN '
                    'market_day_sources s USING(day) WHERE m.day=?',(day,)).fetchone()
                rows = json.loads(old[0]) if old else {}
                sources = json.loads(old[1]) if old and old[1] else {}
                changed = False
                for ts,single,items in sorted(updates,key=lambda v:v[:2]):
                    for name,q in items.items():
                        prev = rows.get(name)
                        value = [q['low'],q['count'],ts]
                        source = 'wbl' if single else 'aijx3'
                        if prev:
                            if ts<prev[2] or (ts==prev[2] and not single and sources.get(name)):
                                continue
                            if not single and sources.get(name)=='wbl' and prev[:2]!=value[:2]:
                                continue
                        if prev!=value or sources.get(name)!=source:
                            rows[name],sources[name] = value,source
                            changed = True
                if changed:
                    records.append(encode_day(day,rows))
                    metadata.append(encode_sources(day,sources,rows))
            if records:
                save(conn,records,today,metadata)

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
