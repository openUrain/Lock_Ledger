"""表格导入。预览只读，确认时在同一事务中复核整张表和原账本后再写。"""
import base64
from collections import defaultdict
from contextlib import closing
import csv
from datetime import datetime
from decimal import Decimal
import hashlib
import io
import json

import db
import ledger_schema
import transactions as tx

ALIASES = {
    "acc": ["账号", "账户", "账号ID", "账户ID", "id"],
    "zone": ["大区", "区域", "zone"],
    "server": ["区服", "服务器", "server"],
    "role": ["角色", "角色名", "role"],
    "remark": ["备注", "remark"],
    "item": ["道具", "道具名", "道具名称", "商品名称", "名称", "item"],
    "price": ["单价", "价格", "买入金额", "买入单价", "price"],
    "total": ["总价", "总成本", "total"],
    "qty": ["数量", "库存数量", "库存数", "qty"],
    "date": ["日期", "买入日期", "date"],
}
COLUMNS = {name.casefold(): key for key, names in ALIASES.items() for name in names}
DEFAULTS = {"accounts": ("acc", "zone", "server", "role", "remark"),
            "inventory": ("item", "acc", "server", "price", "qty", "remark")}


def value(cell):
    if isinstance(cell, datetime):
        return cell.date().isoformat()
    return "" if cell is None else str(cell).strip()


def rows(payload):
    if "csv" in payload:
        reader = csv.reader(io.StringIO(payload["csv"].removeprefix("\ufeff")), strict=True)
        try:
            for line in reader:
                yield reader.line_num, [value(c) for c in line]
        except csv.Error:
            raise ValueError("CSV 文件格式不正确，请检查引号和分隔符。") from None
    elif "xlsx_b64" in payload:
        import openpyxl
        try:
            contents = io.BytesIO(base64.b64decode(payload["xlsx_b64"], validate=True))
            with closing(openpyxl.load_workbook(contents, read_only=True, data_only=True)) as book:
                for n, line in enumerate(book.active.iter_rows(values_only=True), 1):
                    yield n, [value(c) for c in line]
        except Exception:
            raise ValueError("无法读取工作簿，请检查文件和当前工作表。") from None
    else:
        raise ValueError("请先选择 CSV 或 XLSX 文件。")


def parse(kind, payload):
    columns = None
    for n, cells in rows(payload):
        if not any(cells):
            continue
        if columns is None:
            mapped = [COLUMNS.get(c.casefold()) for c in cells]
            found = [key for key in mapped if key]
            if len(found) >= 2:
                if len(set(found)) != len(found):
                    raise ValueError("存在重复的列标题，请核对后重试。")
                columns = mapped
                continue
            columns = DEFAULTS[kind]
        yield n, defaultdict(str, {key: cell for key, cell in zip(columns, cells) if key})


def backup(kind):
    return ledger_schema.backup(db.DB_PATH, kind)


def accounts_row(r, known, seen):
    key = (r["acc"], r["server"])
    zone = r["zone"] or db.zone_of_server(key[1])
    if not key[0] or not r["role"]:
        raise ValueError("账号和角色名不能为空。")
    if key[1] not in db.ZONES.get(zone, []):
        raise ValueError("请核对大区和区服。")
    if key in seen:
        raise ValueError("表格中存在相同账号和区服。")
    if len(known[key]) > 1:
        raise ValueError("账本中该账号和区服有多条记录，请先核对。")
    seen.add(key)
    old = known[key][0] if known[key] else None
    return (key[0], zone, key[1], r["role"], r["remark"]), old


def stock_row(row, lookup):
    item, server = row["item"], row["server"]
    if not item:
        raise ValueError("请输入道具名称。")
    price = tx.price(row["price"])
    qty = tx.quantity(row["qty"])
    if row["total"]:
        total = tx.number(row["total"],"总价")
        if total*100 != int(total*100):
            raise ValueError("总价最多保留两位小数。")
        if tx.cents(price,qty) != int(total*100):
            # 旧版库存 CSV 将均摊单价显示到分，允许最多半分的显示误差。
            unit = tx.number(row["price"],"单价")
            if unit*100 != int(unit*100) or abs(unit*qty-total)>Decimal("0.005")*qty:
                raise ValueError("单价、数量和总价冲突，请核对该行。")
            price = float(total/qty)
            if tx.cents(price,qty) != int(total*100):
                raise ValueError("无法精确还原该行总成本。")
    tx.check_amount(price, qty)
    when = tx.valid_date(row["date"] or db.today())
    name, role = row["acc"], row["role"]
    if not name:
        raise ValueError("请填写账号。")
    choices = lookup[name]
    if server:
        choices = [a for a in choices if a["server"] == server]
    if len(choices) == 0:
        raise ValueError("未找到匹配的账号和区服，请检查账号表。")
    if len(choices) != 1:
        raise ValueError("无法唯一匹配账号，请指定账号 ID 和区服。")
    account = choices[0]
    if role and role != account["role"]:
        raise ValueError("角色名与账号不一致。")
    server = account["server"]
    if (row['zone'] and row['zone'] != account['zone']) or server not in db.ZONES.get(account["zone"], []):
        raise ValueError("账号的大区与区服不匹配。")
    args = account["id"], item, price, qty, server, when, row["remark"]
    display = [item, account["account_id"], server, price, qty, tx.cents(price,qty)/100, when, row["remark"]]
    return args, display


def prepare(conn, kind, payload, *, preview_rows=True):
    mode = payload.get("mode")
    if kind not in DEFAULTS or mode not in ("merge", "replace"):
        raise ValueError("请选择有效的导入类型和方式。")
    known = defaultdict(list)
    lookup = defaultdict(list)
    for a in conn.execute("SELECT * FROM accounts"):
        known[a['account_id'], a['server']].append(a)
        lookup[a["account_id"]].append(a)
    seen = set()
    valid, sample, errors = [], [], []
    count = 0
    for line, row in parse(kind, payload):
        count += 1
        try:
            if kind == "accounts":
                args, old = accounts_row(row, known, seen)
                valid.append((args, old))
                display = [*args, "更新" if old else "新增"]
            else:
                args, display = stock_row(row, lookup)
                valid.append(args)
            if preview_rows:
                sample.append([line] + display)
        except ValueError as error:
            errors.append({"line": line, "message": str(error)})
    if not count:
        errors.append({"line": None, "message": "文件里没有可导入的数据，请检查内容和表头。"})
    report = dict(count=count, sample=sample, errors=errors, mode=mode)
    if kind == "accounts":
        retained = {old["id"] for _, old in valid if old}
        report["updated"] = len(retained)
        report["detached"] = sum(r[0] not in retained for r in conn.execute(
            "SELECT account_id FROM buys WHERE account_id IS NOT NULL")) if mode == "replace" else 0
        report["columns"] = ["行号", "账号", "大区", "区服", "角色", "备注", "操作"]
    else:
        report["old_buys"], report["old_sales"], report["unassigned"] = conn.execute(
            "SELECT (SELECT COUNT(*) FROM buys),(SELECT COUNT(*) FROM sales),"
            "(SELECT COUNT(*) FROM buys WHERE account_id IS NULL)").fetchone()
        report["columns"] = ["行号", "道具名称", "账号", "区服", "单价", "数量", "总价", "日期", "备注"]
    if not errors:
        # 保证确认操作对应预览时那份文件、模式、导入日期和账本快照。
        digest = hashlib.sha256(conn.serialize())
        digest.update(json.dumps([kind, mode, db.today(), payload.get('csv'), payload.get('xlsx_b64')],
                                 ensure_ascii=False).encode('utf8'))
        report["receipt"] = digest.hexdigest()
    return report, valid


def preview(kind, payload):
    with db.transaction(write=False) as conn:
        return prepare(conn, kind, payload)[0]


def commit(kind, payload):
    with db.transaction() as conn:
        report, valid = prepare(conn, kind, payload, preview_rows=False)
        if report["errors"]:
            raise ValueError("表格校验未通过，没有写入任何记录。")
        if payload.get("receipt") != report["receipt"]:
            raise ValueError("表格或账本已变化，请重新选择文件并预览。")
        replace = report["mode"] == "replace"
        saved = backup(kind) if replace else None
        if kind == "accounts":
            if replace:
                keep = {a["id"] for _, a in valid if a}
                missing = [(r[0],) for r in conn.execute("SELECT id FROM accounts") if r[0] not in keep]
                conn.executemany("UPDATE buys SET account_id=NULL WHERE account_id=?", missing)
                conn.executemany("DELETE FROM accounts WHERE id=?", missing)
            for args, old in valid:
                if old and not replace and not args[-1]:
                    args = (*args[:-1], old["remark"])
                db.save_account(conn, *args, aid=old["id"] if old else None)
        else:
            if replace:
                conn.execute("DELETE FROM sales")
                conn.execute("DELETE FROM buys")
            conn.executemany("""
                INSERT INTO buys(account_id,item,price,qty,server,buy_date,remark) VALUES(?,?,?,?,?,?,?)
            """, valid)
        return {"ok": len(valid), "backup": saved}
