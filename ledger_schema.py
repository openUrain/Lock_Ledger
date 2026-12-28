"""用一笔事务向旧账本追加字段、索引和配置表。任何一步未通过都不提交。"""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import uuid


class IncompatibleLedger(ValueError):
    """旧表结构或校验不符合要求。"""


def ledger_path():
    """与 1.1.9 安装版使用同一 Windows 用户的账本。"""
    return Path(os.environ.get("APPDATA", os.path.expanduser("~"))) / "GameLedger" / "game_ledger.db"


def ledger_exists(database):
    """只有主库及 SQLite 边文件确实都不存在，才按全新账本处理。"""
    path = Path(database)
    try:
        path.lstat()
    except FileNotFoundError:
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                Path(str(path) + suffix).lstat()
            except FileNotFoundError:
                continue
            raise IncompatibleLedger("发现账本日志，但主文件缺失。请保留整个账本目录并核对。")
        return False
    if not path.is_file() or not path.stat().st_size:
        raise IncompatibleLedger("账本文件为空或无法读取，请保留原文件并核对。")
    return True


TABLES = {
    "accounts": """id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL DEFAULT '',
        zone TEXT DEFAULT '', server TEXT DEFAULT '', role TEXT DEFAULT '', remark TEXT DEFAULT ''""",
    "buys": """id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, item TEXT NOT NULL,
        price REAL NOT NULL DEFAULT 0, qty INTEGER NOT NULL DEFAULT 1, server TEXT DEFAULT '',
        buy_date TEXT DEFAULT '', remark TEXT DEFAULT ''""",
    "sales": """id INTEGER PRIMARY KEY AUTOINCREMENT, buy_id INTEGER NOT NULL,
        price REAL NOT NULL DEFAULT 0, qty INTEGER NOT NULL DEFAULT 1, sale_date TEXT DEFAULT '',
        tax_rate REAL NOT NULL DEFAULT 0, sale_time TEXT DEFAULT '',
        remain_after INTEGER NOT NULL DEFAULT 0, remark TEXT DEFAULT ''""",
    "icon_choices": """id INTEGER PRIMARY KEY, item TEXT NOT NULL, account TEXT NOT NULL,
        server TEXT NOT NULL, label TEXT NOT NULL, icon INTEGER NOT NULL, UNIQUE(item, account, server)""",
    "server_tags": """id INTEGER PRIMARY KEY, server TEXT NOT NULL UNIQUE, color TEXT NOT NULL""",
}
REQUIRED = {
    "accounts": "id zone server role remark",
    "buys": "id account_id item price qty server buy_date remark",
    "sales": "id buy_id price qty sale_date remark",
    "icon_choices": "id item account server label icon",
    "server_tags": "id server color",
}
ADDITIONS = {
    "accounts": {"account_id": "TEXT NOT NULL DEFAULT ''"},
    "sales": {"tax_rate": "REAL NOT NULL DEFAULT 0", "sale_time": "TEXT DEFAULT ''",
              "remain_after": "INTEGER NOT NULL DEFAULT 0"},
}
INDEXES = {
    "idx_sales_buy": "sales(buy_id)",
    "idx_buys_fifo": "buys(item,server,account_id,buy_date,id)",
    "idx_buys_account": "buys(account_id)",
    "idx_account_server": "accounts(account_id,server)",
}


def _readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def _check(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise IncompatibleLedger("账本完整性校验未通过。")


def backup(database, kind):
    """调用方持有写锁。单独的只读连接通过 SQLite 复制已提交数据，包括 WAL 中的记录。"""
    directory = Path(database).parent / "backups"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"{stamp}-{kind}-{uuid.uuid4().hex}.db"
    temp = path.with_suffix(".partial")
    with closing(_readonly(database)) as src, closing(sqlite3.connect(temp)) as dst:
        src.backup(dst)
        _check(dst)
        # 将备份做成可独立复制的单文件。此设置仅作用于备份。
        if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise OSError("无法生成单文件备份。")
    os.replace(temp, path)
    return str(path)


def _columns(conn, tables):
    if not {"accounts", "buys", "sales"}.issubset(tables):
        raise IncompatibleLedger("缺少账号、买入或卖出表。")
    columns = {}
    for table in TABLES.keys() & tables:
        info = list(conn.execute(f"PRAGMA table_info({table})"))
        names = [field[1] for field in info]
        keys = [(field[1], field[2].upper()) for field in info if field[5]]
        if (keys != [("id", "INTEGER")] or not set(REQUIRED[table].split()).issubset(names)
                or table == "accounts" and not {"account_id", "name"}.intersection(names)):
            raise IncompatibleLedger("账本字段不匹配，请保留当前文件并用原版本核对。")
        columns[table] = names
    for table, key in (("icon_choices", ("item", "account", "server")), ("server_tags", ("server",))):
        if table in columns and not any(
            tuple(r[0] for r in conn.execute("SELECT name FROM pragma_index_info(?)", (idx[1],))) == key
            for idx in conn.execute(f"PRAGMA index_list({table})") if idx[2] and not idx[4]
        ):
            raise IncompatibleLedger("图标或标签配置表结构不兼容。")
    return columns


def _verify_original(conn, path, columns):
    """按主键分块核对旧表所有原列，避免大账本整库载入内存。"""
    with closing(_readonly(path)) as before:
        for table, names in columns.items():
            fields = ",".join('"' + name.replace('"', '""') + '"' for name in names)
            sql = f"SELECT {fields} FROM {table} ORDER BY id"
            expected, actual = before.execute(sql), conn.execute(sql)
            while True:
                rows = expected.fetchmany(512)
                if rows != [tuple(row) for row in actual.fetchmany(512)]:
                    raise IncompatibleLedger("升级前后记录不一致，已取消升级。")
                if not rows:
                    break


def backup_settings(folder, stem):
    files = [folder/name for name in ('market.sqlite','window-preferences.json',
                                      'table-preferences.json','account-defaults.json')]
    present = [p for p in files if p.is_file()]
    if not present:
        return
    target = folder/'backups'/(stem+'-settings')
    # 文件名含版本点号，直接追加临时后缀，保留唯一标识。
    temp = target.with_name(target.name+'.partial')
    temp.mkdir(parents=True)
    for path in present:
        dest = temp/path.name
        if path.suffix=='.sqlite':
            with closing(_readonly(path)) as src, closing(sqlite3.connect(dest)) as dst:
                src.backup(dst)
                _check(dst)
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]!='delete':
                    raise OSError("行情备份未完成。")
        else:
            raw = path.read_bytes()
            dest.write_bytes(raw)
            if dest.read_bytes()!=raw:
                raise OSError("偏好文件备份校验失败。")
    os.replace(temp,target)


def before_install(database):
    """安装前只检查原库并备份。表结构变更留给首次正常启动的事务。"""
    path = Path(database).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=1)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _check(conn)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = _columns(conn, tables)
        saved = backup(database, "before-install-1.3.10")
        _verify_original(conn, saved, columns)
        backup_settings(path.parent,Path(saved).stem)
        return Path(saved)

def initialize(conn, database, *, new_file):
    # 禁用 executescript 的隐式提交。DDL、旧列回填和结果校验共享同一写事务。
    conn.execute("BEGIN IMMEDIATE")
    names = [(row[0], row[1]) for row in conn.execute("SELECT type, name FROM sqlite_master")]
    tables = {name for kind, name in names if kind == "table"}
    fresh = new_file and not names
    old = {} if fresh else _columns(conn, tables)
    additions = [(table, col, sql) for table, columns in ADDITIONS.items() if table in old
                 for col, sql in columns.items() if col not in old[table]]
    indexes = {name for kind, name in names if kind == "index"}
    if TABLES.keys() <= tables and INDEXES.keys() <= indexes and not additions:
        return
    if not fresh:
        _check(conn)
        saved = backup(database, "before-upgrade")
    for table, sql in TABLES.items():
        if table not in tables:
            conn.execute(f"CREATE TABLE {table} ({sql})")
    for table, col, sql in additions:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {sql}")
        if col == "account_id":
            conn.execute("UPDATE accounts SET account_id=COALESCE(name,'')")
        elif col == "sale_time":
            conn.execute("UPDATE sales SET sale_time=sale_date || ' 00:00:00' WHERE sale_date != ''")
    for name, target in INDEXES.items():
        if name not in indexes:
            conn.execute(f"CREATE INDEX {name} ON {target}")
    if not fresh:
        _verify_original(conn, saved, old)
    _check(conn)
