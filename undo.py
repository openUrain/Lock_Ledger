"""仅保存最近一次成功写入的变更。撤销按 SQLite 事务为单位，不回滚备份文件。"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import itertools
import threading
from time import monotonic
import uuid

_TABLES = ("accounts", "buys", "sales", "icon_choices", "server_tags")
_lock = threading.Lock()
_receipt = ContextVar("receipt", default=None)
_sequence = itertools.count(1)
# 界面倒计时 5 秒，额外预留一小段本机请求传输时间，避免最后一刻点击失效。
_TTL = 5.25


@dataclass
class Change:
    token: str
    rows: dict
    fingerprint: bytes
    deadline: float


_latest = None


@contextmanager
def request():
    """每个 HTTP 写请求单独收取提交后的凭据。只读预览、失败和撤销不会签发新凭据。"""
    token = _receipt.set({})
    try:
        yield _receipt.get()
    finally:
        _receipt.reset(token)


def receipt():
    return _receipt.get()


def _watch(conn):
    # 临时触发器跟随短连接释放。每个主键只收集第一次变动前的值。
    changes = {table: {} for table in _TABLES}

    def remember(table, key, *row):
        changes[table].setdefault(key, row or None)

    conn.create_function("remember", -1, remember)
    for table in _TABLES:
        fields = ",".join('OLD."' + row[1].replace('"', '""') + '"'
                          for row in conn.execute(f"PRAGMA table_info({table})"))
        for event, args in (("AFTER INSERT", "NEW.id"), ("BEFORE UPDATE", "OLD.id," + fields),
                            ("BEFORE DELETE", "OLD.id," + fields)):
            conn.execute(f"""CREATE TEMP TRIGGER track_{table}_{event.split()[1]} {event} ON main.{table}
                             BEGIN SELECT remember('{table}',{args}); END""")
    return changes


def _fingerprint(conn):
    # SQLite 在提交时会改文件头的版本和变更计数。只比较实际数据页和结构。
    return hashlib.sha256(memoryview(conn.serialize())[100:]).digest()


def _expire(token):
    global _latest
    with _lock:
        if _latest and token == _latest.token:
            _latest = None


@contextmanager
def write(conn):
    global _latest
    reply = _receipt.get()
    with _lock:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if reply is not None:
                rows = _watch(conn)
            yield conn
            if reply is not None:
                signature = _fingerprint(conn)
        # 到这里才真正提交。失败时保留上一笔的撤销机会。
        _latest = None
        if reply is not None:
            token = uuid.uuid4().hex
            _latest = Change(token, rows, signature, monotonic() + _TTL)
            reply.update(token=token, sequence=next(_sequence))
            timer = threading.Timer(_TTL, _expire, (token,))
            timer.daemon = True
            timer.start()


def restore(conn, token):
    global _latest
    with _lock:
        change = _latest
        if not change or change.token != token or monotonic() > change.deadline:
            raise ValueError("这次修改已过期或有更新的操作，未撤销。")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if _fingerprint(conn) != change.fingerprint:
                raise ValueError("账本已发生变化，无法撤销。请刷新核对。")
            for table in reversed(_TABLES):
                ids = [(key,) for key, old in change.rows[table].items() if old is None]
                conn.executemany(f"DELETE FROM {table} WHERE id=?", ids)
            for table in _TABLES:
                old = [row for row in change.rows[table].values() if row is not None]
                if old:
                    marks = ",".join("?" * len(old[0]))
                    conn.executemany(f"INSERT OR REPLACE INTO {table} VALUES({marks})", old)
        _latest = None

