# -*- coding: utf-8 -*-
"""游戏记账 - 数据库层（SQLite）"""
import json
import os
import sqlite3
from contextlib import closing, contextmanager
import transactions as tx
import undo
import ledger_schema

DB_PATH = str(ledger_schema.ledger_path())
BASE_DIR = os.path.dirname(DB_PATH)

# 区服列表：大区 -> 小区
ZONES = {
    "万宝楼": ["万宝楼"],
    "无界区": ["有人赴约", "山海相逢", "万象长安", "眉间雪"],
    "双线区": ["青梅煮酒", "天鹅坪", "破阵子", "飞龙在天"],
    "电信区": ["幽月轮", "斗转星移", "剑胆琴心", "乾坤一掷", "唯我独尊",
               "梦江南", "绝代天骄", "蝶恋花", "龙争虎斗", "长安城"],
}

ALL_SERVERS = [s for servers in ZONES.values() for s in servers]


def zone_of_server(server):
    for zone, servers in ZONES.items():
        if server in servers:
            return zone
    return ""


def get_conn():
    os.makedirs(BASE_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("amount", 2, tx.cents, deterministic=True)
    conn.create_function("fee", 3, tx.cents, deterministic=True)
    return conn


def init_db():
    new_file = not ledger_schema.ledger_exists(DB_PATH)
    with closing(get_conn()) as conn, conn:
        ledger_schema.initialize(conn, DB_PATH, new_file=new_file)


def today():
    return tx.today()


@contextmanager
def transaction(*, write=True):
    with closing(get_conn()) as conn:
        if write:
            with undo.write(conn):
                yield conn
        else:
            with conn:
                conn.execute("BEGIN")
                yield conn


def undo_latest(token):
    with closing(get_conn()) as conn:
        undo.restore(conn, token)


def fetch(sql, params=()):
    with closing(get_conn()) as conn:
        return conn.execute(sql, params).fetchall()


def one(sql, params):
    with closing(get_conn()) as conn:
        return conn.execute(sql, params).fetchone()


def list_accounts():
    return fetch("SELECT * FROM accounts ORDER BY id")


def get_account(account_id):
    return one("SELECT * FROM accounts WHERE id=?", (account_id,))


def save_account(conn, account_id, zone, server, role, remark, aid=None):
    name, server, zone, role = (v.strip() for v in (account_id, server, zone, role))
    if not name or not role:
        raise ValueError("请填写账号和角色名。")
    if server not in ZONES.get(zone, []):
        raise ValueError("大区与区服不匹配。")
    if conn.execute("SELECT 1 FROM accounts WHERE account_id=? AND server=? AND id IS NOT ?",
                    (name, server, aid)).fetchone():
        raise ValueError("该区服已存在此账号，请编辑原记录。")
    args = name, zone, server, role, remark
    if aid is None:
        if any(col[1] == "name" for col in conn.execute("PRAGMA table_info(accounts)")):
            return conn.execute("INSERT INTO accounts(name,account_id,zone,server,role,remark) VALUES(?,?,?,?,?,?)",
                                (name,) + args).lastrowid
        return conn.execute("INSERT INTO accounts(account_id,zone,server,role,remark) VALUES(?,?,?,?,?)",
                            args).lastrowid
    existing = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if not existing:
        raise ValueError("账号不存在，请刷新。")
    if (existing["account_id"], existing["server"]) != (name, server):
        if conn.execute("SELECT 1 FROM buys b JOIN sales s ON b.id=s.buy_id WHERE b.account_id=? LIMIT 1",
                        (aid,)).fetchone():
            raise ValueError("这个账号已有卖出记录，不能更改账号 ID 或区服。")
        if existing["server"] != server and conn.execute(
                "SELECT 1 FROM buys WHERE account_id=? LIMIT 1", (aid,)).fetchone():
            raise ValueError("该账号仍有关联库存，请先调整买入记录的归属。")
    conn.execute("UPDATE accounts SET account_id=?,zone=?,server=?,role=?,remark=? WHERE id=?",
                 args + (aid,))
    return aid


def add_account(account_id, zone, server, role="", remark=""):
    with transaction() as conn:
        return save_account(conn, account_id, zone, server, role, remark)


def update_account(aid, account_id, zone, server, role="", remark=""):
    with transaction() as conn:
        return save_account(conn, account_id, zone, server, role, remark, aid)


def delete_account(aid):
    with transaction() as conn:
        conn.execute("UPDATE buys SET account_id=NULL WHERE account_id=?", (aid,))
        if not conn.execute("DELETE FROM accounts WHERE id=?", (aid,)).rowcount:
            raise ValueError("账号不存在，请刷新。")


def add_buy(account_id, item, price, qty, server, buy_date, remark=""):
    with transaction() as conn:
        return tx.save_buy(conn, account_id, item, price, qty, server, buy_date, remark)


def update_buy(bid, account_id, item, price, qty, server, buy_date, remark=""):
    with transaction() as conn:
        return tx.save_buy(conn, account_id, item, price, qty, server, buy_date, remark, bid=bid)


def delete_buy(bid):
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM sales WHERE buy_id=? LIMIT 1", (bid,)).fetchone():
            raise ValueError("该买入已有卖出记录，不能删除。")
        if not conn.execute("DELETE FROM buys WHERE id=?", (bid,)).rowcount:
            raise ValueError("买入记录不存在，请刷新。")


def get_buy(bid):
    return one("SELECT * FROM buys WHERE id=?", (bid,))


def sold_qty_of(bid):
    return one("SELECT COALESCE(SUM(qty),0) FROM sales WHERE buy_id=?", (bid,))[0]


def list_buys(item=None, server=None, account_id="*"):
    clauses, args = [], []
    for column, value in (("b.item", item), ("b.server", server)):
        if value is not None:
            clauses.append(column + "=?")
            args.append(value)
    if account_id != "*":
        clauses.append("b.account_id IS ?")
        args.append(account_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return fetch("""
        SELECT b.*, a.account_id AS acc_id, a.server AS acc_server,
               COALESCE(SUM(s.qty),0) AS sold_qty,
               COALESCE(SUM(amount(s.price,s.qty)-fee(s.price,s.qty,s.tax_rate)),0)/100.0 AS sold_amt
        FROM buys b LEFT JOIN accounts a ON a.id=b.account_id
        LEFT JOIN sales s ON s.buy_id=b.id
    """ + where + """
        GROUP BY b.id HAVING b.qty > COALESCE(SUM(s.qty),0)
        ORDER BY b.buy_date DESC,b.id DESC
    """, args)


def sale_preview(item, server, price, qty, tax_rate=0, *, account_id, sale_date):
    with closing(get_conn()) as conn:
        return tx.plan_sale(conn, account_id, item, server, price, qty, tax_rate, sale_date)


def sell_fifo(item, server, price, qty, sale_date, tax_rate=0, remark="", *, account_id,
              expected_batches=None, details=False):
    with transaction() as conn:
        plan = tx.plan_sale(conn, account_id, item, server, price, qty, tax_rate, sale_date)
        if expected_batches is not None and expected_batches != [list(b) for b in plan["batches"]]:
            raise ValueError("库存已变化，请重新确认卖出金额。")
        ids = tx.record_sale(conn, plan, sale_date, remark)
        return dict(plan, ids=ids) if details else ids


def delete_sale(sid):
    with transaction() as conn:
        if not conn.execute("DELETE FROM sales WHERE id=?", (sid,)).rowcount:
            raise ValueError("卖出记录不存在，请刷新。")


def get_sale(sid):
    return one("SELECT * FROM sales WHERE id=?", (sid,))


SALE_ENTRIES = """
        WITH running AS (
            SELECT *, SUM(qty) OVER (PARTITION BY buy_id ORDER BY id ROWS UNBOUNDED PRECEDING) AS cumulative_qty
            FROM sales WHERE qty>0
        ), entries AS MATERIALIZED (
            SELECT s.*, COALESCE(NULLIF(s.sale_date,''),substr(s.sale_time,1,10)) AS trade_day,
                   b.item, b.server, b.price AS buy_price, a.account_id AS account,
                   amount(s.price,s.qty) AS gross_cents, fee(s.price,s.qty,s.tax_rate) AS fee_cents,
                   -- 用相邻累计成本之差分摊，保留原始高精度买入价并消除逐条舍入尾差。
                   amount(b.price,s.cumulative_qty)-amount(b.price,s.cumulative_qty-s.qty) AS cost_cents
            FROM running s JOIN buys b ON b.id=s.buy_id AND b.qty>0 LEFT JOIN accounts a ON a.id=b.account_id
        )
"""


def list_sales():
    # 只重算显示余额。同日先计入买入，再按流水 ID 扣减，原始分摊仍由 entries 计算。
    return fetch(SALE_ENTRIES + """
        , movements AS (
            SELECT account_id,item,server,buy_date AS day,0 AS sale_id,qty FROM buys WHERE qty>0
            UNION ALL
            SELECT b.account_id,e.item,e.server,e.trade_day,e.id,-e.qty
            FROM entries e JOIN buys b ON b.id=e.buy_id
        ), balances AS (
            SELECT sale_id,SUM(qty) OVER (PARTITION BY account_id,item,server
                ORDER BY day,sale_id ROWS UNBOUNDED PRECEDING) AS balance FROM movements
        )
        SELECT id,buy_id,price,qty,sale_date,tax_rate,sale_time,balance AS remain_after,remark,
               cumulative_qty,trade_day,item,server,buy_price,account,gross_cents,fee_cents,cost_cents,
               fee_cents/100.0 AS fee, (gross_cents-fee_cents)/100.0 AS net,
               (gross_cents-fee_cents-cost_cents)/100.0 AS profit
        FROM entries JOIN balances ON sale_id=id ORDER BY trade_day DESC,id DESC
    """)


# 统计和库存共用按批次聚合的流水，所有金额在汇总后才从分换回显示单位。
_BATCHES = """
    WITH sold AS (
        SELECT buy_id, COUNT(*) AS sale_cnt, SUM(qty) AS sold_qty,
               SUM(amount(price,qty)) AS gross, SUM(fee(price,qty,tax_rate)) AS fees
        FROM sales WHERE qty>0 GROUP BY buy_id
    ), batches AS (
        SELECT b.*, a.account_id AS acc, a.server AS acc_server,
               COALESCE(s.sale_cnt,0) AS sale_cnt, COALESCE(s.sold_qty,0) AS sold_qty,
               amount(b.price,b.qty) AS buy_total,
               CASE WHEN s.sold_qty > 0 THEN amount(b.price,s.sold_qty) ELSE 0 END AS sold_cost,
               COALESCE(s.gross-s.fees,0) AS sold_amt, COALESCE(s.fees,0) AS tax
        FROM buys b LEFT JOIN accounts a ON a.id=b.account_id LEFT JOIN sold s ON s.buy_id=b.id
        WHERE b.qty > 0
    )
"""
_SUMS = """
    COUNT(*) AS buy_cnt, COALESCE(SUM(buy_total),0)/100.0 AS buy_total,
    COALESCE(SUM(sold_amt),0)/100.0 AS sold_amt, COALESCE(SUM(tax),0)/100.0 AS tax,
    COALESCE(SUM(sold_qty),0) AS sold_qty, COALESCE(SUM(sale_cnt),0) AS sale_cnt,
    COALESCE(SUM(sold_cost),0)/100.0 AS sold_cost,
    COALESCE(SUM(sold_amt-sold_cost),0)/100.0 AS profit,
    COALESCE(SUM(buy_total-sold_cost),0)/100.0 AS remain_cost
"""


def stats_overview():
    return dict(one(_BATCHES + "SELECT " + _SUMS + " FROM batches", ()))


def stats_group(group_col, *, overview=False):
    label = {"b.server": "server", "b.item": "item",
             "a.account_id": "acc || ' @' || COALESCE(acc_server,'')"}[group_col]
    # 保留在库分组的完整交易金额，选图只取仍有余量的归属。
    scopes = "" if label != "item" else """,
        json_group_array(DISTINCT json_array(COALESCE(acc,''), COALESCE(server,'')))
            FILTER (WHERE qty > sold_qty) AS contexts"""
    server_field = ",server AS server" if label == "server" else ""
    groups = f"""
        SELECT COALESCE(NULLIF({label},''),'(未指定)') AS label, {_SUMS} {scopes} {server_field}
        FROM batches GROUP BY {label} HAVING MAX(qty - sold_qty) > 0
    """
    if overview:
        # 总计直接取自同一份全量批次，不能把可见分组相加。NULL 标识唯一的总计行。
        extra = ", NULL" if scopes or server_field else ""
        groups += f" UNION ALL SELECT NULL, {_SUMS} {extra} FROM batches"
    rows = [dict(row) for row in fetch(_BATCHES + f"""
        SELECT * FROM ({groups}) ORDER BY label IS NOT NULL, buy_total DESC, label
    """)]
    if overview:
        total = rows.pop(0)
    if scopes:
        for row in rows:
            row['contexts'] = sorted(json.loads(row['contexts']))
    if overview:
        fields = ("buy_total", "sold_amt", "tax", "profit", "remain_cost")
        return {"rows": rows, "overview": {k: total[k] for k in fields}}
    return rows


def inventory(group="server"):
    grouping, label, account, pk = {
        "all": ("item,server,account_id", "server", "acc", "account_id"),
        "account": ("item,acc", "acc", "''", "NULL"),
        "server": ("item,server", "server", "''", "NULL"),
    }[group]
    rows = fetch(_BATCHES + f"""
        SELECT item, COALESCE({label},'') AS label, COALESCE({account},'') AS account,
               {pk} AS account_id, SUM(qty) AS buy_qty, SUM(qty-sold_qty) AS remain,
               COALESCE(MAX(remark),'') AS remark, {_SUMS}
        FROM batches WHERE qty > sold_qty GROUP BY {grouping} ORDER BY item, label, account
    """)
    return [dict(r, price=r["remain_cost"]/r["remain"]) for r in rows]


def date_warnings():
    # 原样保留历史关系，逐条列出影响，供本人自行核对。
    return [dict(row) for row in fetch('''
        SELECT '买入' AS kind,id,item,buy_date AS day,qty,'库存和成本' AS impact
        FROM buys WHERE buy_date>?
        UNION ALL
        SELECT '卖出',s.id,b.item,COALESCE(NULLIF(s.sale_date,''),substr(s.sale_time,1,10)),s.qty,
               '库存和已实现收益'
        FROM sales s JOIN buys b ON b.id=s.buy_id
        WHERE COALESCE(NULLIF(s.sale_date,''),substr(s.sale_time,1,10))>?
           OR COALESCE(NULLIF(s.sale_date,''),substr(s.sale_time,1,10)) BETWEEN '0001-01-01' AND date(b.buy_date,'-1 day')
    ''',(today(),today()))]


def stock_options():
    rows = fetch("""
        SELECT DISTINCT a.account_id, b.server, b.item
        FROM buys b LEFT JOIN accounts a ON a.id=b.account_id
        WHERE b.qty > COALESCE((SELECT SUM(s.qty) FROM sales s WHERE s.buy_id=b.id),0)
    """)
    return {"item_names": sorted({r["item"] for r in rows if r["item"]}),
            "servers": sorted({r["server"] for r in rows if r["server"]}),
            "account_ids": sorted({r["account_id"] for r in rows if r["account_id"]})}


TAG_COLORS = (
    'rose', 'coral', 'orange', 'gold', 'sand',
    'lime', 'mint', 'jade', 'teal', 'cyan',
    'sky', 'blue', 'indigo', 'violet', 'orchid',
    'pink', 'berry', 'cocoa', 'slate', 'gray',
)


def server_tags():
    return {r["server"]: r["color"] for r in fetch("SELECT server,color FROM server_tags")
            if r["color"] in TAG_COLORS}


def set_server_tag(server, color):
    if not isinstance(server, str) or not server.strip() or (color is not None and color not in TAG_COLORS):
        raise ValueError("请选择区服及可用的标签颜色。")
    with transaction() as conn:
        # 历史区服可能已从当前列表移除，以账本中的实际区服名为准。
        if not conn.execute("""SELECT 1 FROM accounts WHERE server=?
                             UNION ALL SELECT 1 FROM buys WHERE server=? LIMIT 1""",
                            (server, server)).fetchone():
            raise ValueError("区服已不存在，请刷新后重试。")
        if color is None:
            conn.execute("DELETE FROM server_tags WHERE server=?", (server,))
        else:
            conn.execute("""INSERT INTO server_tags(server,color) VALUES(?,?)
                            ON CONFLICT(server) DO UPDATE SET color=excluded.color""", (server, color))
