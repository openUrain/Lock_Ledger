"""交易校验、按账号分配批次和逐条手续费。调用方负责事务边界。"""
from datetime import date, datetime
from functools import lru_cache
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def number(value, label):
    try:
        n = Decimal(str(value).strip())
        if not n.is_finite() or n < 0 or n > 9007199254740991:
            raise ValueError
        return n
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label}必须是非负有限数。") from None


def quantity(value):
    n = number(value, "数量")
    if int(n) != n or n == 0:
        raise ValueError("数量须为正整数。")
    return int(n)


def price(value):
    return float(number(value, "单价"))


def valid_date(value, *, optional=False):
    if optional and value == "":
        return ""
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("日期无效，请使用年-月-日格式。") from None
    if value > today():
        raise ValueError("交易日期不能晚于今天。")
    return value


def today():
    return date.today().isoformat()


@lru_cache(maxsize=2048)
def cents(unit, qty, rate=1):
    """从十进制文本还原单价。仅在一条流水的成交总额或手续费计算完成后舍入。"""
    if not rate or not qty:
        return 0
    # 常用整分单价直接执行整数运算，历史高精度单价仍用 Decimal。
    scaled = round(unit * 100)
    if abs(scaled) < 2 ** 52 and scaled / 100 == unit:
        amount = scaled * qty
        if rate == 1:
            return amount
        if rate == .05 and amount >= 0:
            return (amount + 10) // 20
    result = Decimal(str(unit)) * qty * Decimal(str(rate)) * 100
    return int(result.to_integral_value(rounding=ROUND_HALF_UP))


def check_amount(unit, qty):
    if cents(unit, qty) > 9007199254740991:
        raise ValueError("总额超出可精确记录的范围，请检查单价和数量。")


def save_buy(conn, account_id, item, unit, qty, server, buy_date, remark="", *, bid=None):
    item, server = item.strip(), server.strip()
    if not item:
        raise ValueError("请输入道具名。")
    valid_date(buy_date, optional=account_id is None)
    qty = quantity(qty)
    unit = price(unit)
    check_amount(unit, qty)
    if account_id is not None:
        account_id = quantity(account_id)
    if bid is not None:
        old = conn.execute("SELECT * FROM buys WHERE id=?", (bid,)).fetchone()
        if old is None:
            raise ValueError("买入记录已变更，请刷新后重试。")
        sold, count = conn.execute(
            "SELECT COALESCE(SUM(qty),0), COUNT(*) FROM sales WHERE buy_id=?", (bid,)
        ).fetchone()
        if count:
            first = conn.execute("SELECT MIN(COALESCE(NULLIF(sale_date,''),substr(sale_time,1,10))) "
                                 "FROM sales WHERE buy_id=? AND qty>0",(bid,)).fetchone()[0]
            if first and buy_date > first:
                raise ValueError(f"买入日期不能晚于首次卖出日 {first}。")
        if count and (item, server, account_id) != (old["item"], old["server"], old["account_id"]):
            raise ValueError("该批次已有卖出，不能修改道具、区服或账号。")
        if qty < sold:
            raise ValueError(f"该批次已售出 {sold} 件，买入数量不能更少。")
    if account_id is not None and not conn.execute(
            "SELECT 1 FROM accounts WHERE id=? AND server=?", (account_id, server)).fetchone():
        raise ValueError("账号与区服不匹配，请重新选择。")
    args = (account_id, item, unit, qty, server, buy_date, remark)
    if bid is None:
        return conn.execute(
            "INSERT INTO buys(account_id,item,price,qty,server,buy_date,remark) VALUES(?,?,?,?,?,?,?)",
            args).lastrowid
    conn.execute("UPDATE buys SET account_id=?,item=?,price=?,qty=?,server=?,buy_date=?,remark=? WHERE id=?",
                 args + (bid,))
    return bid


def plan_sale(conn, account_id, item, server, unit, qty, rate, sale_date):
    valid_date(sale_date)
    if account_id is not None:
        account_id = quantity(account_id)
    qty, unit = quantity(qty), price(unit)
    rate = float(number(rate, "税率"))
    if rate not in (0, .05):
        raise ValueError("手续费率只能为 0 或 5%。")
    if not item or not server:
        raise ValueError("请选择道具和区服。")
    check_amount(unit, qty)
    rows = conn.execute("""
        SELECT b.id, b.qty - COALESCE((SELECT SUM(s.qty) FROM sales s WHERE s.buy_id=b.id),0) AS available
        FROM buys b WHERE b.account_id IS ? AND b.server=? AND b.item=?
          AND b.qty > 0 AND b.buy_date <= ?
        ORDER BY b.buy_date, b.id
    """, (account_id, server, item, sale_date)).fetchall()
    rows = [row for row in rows if row['available'] > 0]
    total = sum(row["available"] for row in rows)
    if total < qty:
        raise ValueError(f"截至 {sale_date}，所选账号可售库存不足，仅有 {total} 件。")
    left = qty
    batches = []
    for row in rows:
        take = min(left, row["available"])
        batches.append((row["id"], take))
        left -= take
        if left == 0:
            break
    gross = sum(cents(unit, n) for _, n in batches)
    fee = sum(cents(unit, n, rate) for _, n in batches)
    return {"sale_date": sale_date, "batches": batches, "remain": total - qty, "price": unit, "tax_rate": rate,
            "gross": gross / 100, "fee": fee / 100, "net": (gross - fee) / 100}


def record_sale(conn, plan, sale_date, remark):
    if valid_date(sale_date) != plan["sale_date"]:
        raise ValueError("卖出日期已变化，请重新预览。")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ids = []
    for bid, take in plan["batches"]:
        cur = conn.execute("""
            INSERT INTO sales(buy_id,price,qty,sale_date,tax_rate,sale_time,remain_after,remark)
            VALUES(?,?,?,?,?,?,?,?)
        """, (bid, plan["price"], take, sale_date, plan["tax_rate"], now, plan["remain"], remark))
        ids.append(cur.lastrowid)
    return ids
