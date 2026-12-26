"""图标包只读。选图仅更新当前账本的图标偏好。"""
from base64 import b64encode
from contextlib import closing
from pathlib import Path
import sqlite3

import db

CATALOG = Path(__file__).resolve().with_name("artwork.sqlite")


def _catalog():
    if not CATALOG.is_file():
        raise ValueError("未找到离线图标包。请检查程序目录是否完整。")
    return sqlite3.connect(CATALOG.as_uri() + "?mode=ro&immutable=1", uri=True)


def _valid_icon(icon):
    return type(icon) is int and 0 < icon <= 1_000_000


def images(ids):
    if not isinstance(ids, list) or len(ids) > 128 or not all(map(_valid_icon, ids)):
        raise ValueError("每次最多读取 128 个有效图号。")
    unique = list(dict.fromkeys(ids))
    if not unique:
        return {}
    marks = ",".join("?" * len(unique))
    with closing(_catalog()) as conn:
        rows = conn.execute(f"SELECT id,data FROM png WHERE id IN ({marks})", unique)
        result = {key: b64encode(data).decode("ascii") for key, data in rows}
    missing = set(unique) - result.keys()
    if missing:
        import market
        for key in missing.copy():
            path = market.ROOT / 'icons' / f'{key}.png'
            if path.exists():
                result[key] = b64encode(path.read_bytes()).decode("ascii")
                missing.remove(key)
        if missing and (Path(db.BASE_DIR) / 'market.sqlite').exists():
            store = market.current()
            with store.lock:
                for key in missing:
                    row = store.conn.execute('SELECT data FROM images WHERE id=?', (key,)).fetchone()
                    if row:
                        result[key] = b64encode(row[0]).decode("ascii")
    return result


def choices():
    return [dict(row) for row in db.fetch(
        "SELECT item,account,server,label,icon FROM icon_choices ORDER BY item,account,server")]


def choose(data):
    scope = data["item"], data["account"], data["server"]
    if not all(isinstance(v, str) for v in scope) or not scope[0]:
        raise ValueError("请重新选择要修改图标的道具。")
    icon = data["icon"]
    if icon is not None:
        label = data["label"]
        if not _valid_icon(icon) or not isinstance(label, str):
            raise ValueError("请从离线库选择图标。")
        with closing(_catalog()) as library:
            if not library.execute("SELECT 1 FROM labels WHERE name=? AND icon=?", (label, icon)).fetchone():
                import market
                if not market.valid_choice(label, icon):
                    raise ValueError("名称和图号不匹配，请从离线库重新选择。")
    with db.transaction() as conn:
        if not conn.execute("""
            SELECT 1 FROM buys b LEFT JOIN accounts a ON a.id=b.account_id
            WHERE b.item=? AND COALESCE(a.account_id,'')=? AND COALESCE(b.server,'')=? LIMIT 1
        """, scope).fetchone():
            raise ValueError("这组记录已变更，请刷新后再选图。")
        if icon is None:
            changed = conn.execute("DELETE FROM icon_choices WHERE item=? AND account=? AND server=?", scope)
            if not changed.rowcount:
                raise ValueError("当前已使用自动匹配。")
        else:
            conn.execute("""
                INSERT INTO icon_choices(item,account,server,label,icon) VALUES(?,?,?,?,?)
                ON CONFLICT(item,account,server) DO UPDATE SET label=excluded.label,icon=excluded.icon
            """, scope + (label, icon))

