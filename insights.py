"""自然周期报表和未卖出批次。所有汇总均使用整数分。"""
from datetime import date, timedelta
import db

WINDOW = {'day': 30, 'week': 12, 'month': 12, 'quarter': 8}


def bounds(period, day):
    if period == 'day':
        return day, day + timedelta(days=1)
    if period == 'week':
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=7)
    months = {'month': 1, 'quarter': 3}.get(period)
    if months is None:
        raise ValueError('请选择日、周、月或季。')
    start = day.replace(day=1, month=(day.month - 1) // months * months + 1)
    year, month = divmod(start.month - 1 + months, 12)
    return start, date(start.year + year, month + 1, 1)


def earnings(period, anchor=None, size=None):
    today = date.today()
    day = date.fromisoformat(anchor) if anchor else today
    start, stop = bounds(period, day)
    if start > today:
        raise ValueError('无法查看未来周期。')
    # 右端是所选自然周期。没有卖出的周期收益为 0，不沿用前一期收益。
    size = WINDOW[period] if size is None else size
    if type(size) is not int or not 4 <= size <= 120:
        raise ValueError('请选择 4 到 120 个周期。')
    starts = [start]
    while len(starts) < size and starts[-1] > date.min:
        starts.append(bounds(period, starts[-1] - timedelta(days=1))[0])
    points = {d.isoformat(): 0 for d in reversed(starts)}
    span = start.isoformat(), stop.isoformat()
    with db.transaction(write=False) as conn:
        buys = conn.execute("""
            SELECT COUNT(*), COALESCE(SUM(amount(price,qty)),0), COALESCE(SUM(qty),0)
            FROM buys WHERE qty > 0 AND buy_date >= ? AND buy_date < ?
        """, span).fetchone()
        # 在累计成本分摊后才筛选日期，跨周期卖出仍与原流水逐分一致。
        sales = conn.execute(db.SALE_ENTRIES + """
            SELECT trade_day, COUNT(*), SUM(gross_cents), SUM(qty), SUM(fee_cents),
                   SUM(gross_cents-fee_cents-cost_cents)
            FROM entries WHERE trade_day >= ? AND trade_day < ? GROUP BY trade_day
        """, (starts[-1].isoformat(), span[1])).fetchall()
    for sold, _, _, _, _, profit in sales:
        bucket, _ = bounds(period, date.fromisoformat(sold[:10]))
        points[bucket.isoformat()] += profit
    # 顶部仍只汇总所选周期，使用同一批已分摊成本的流水。
    selected = [row for row in sales if row[0] >= span[0]]
    return dict(today=today.isoformat(), latest=bounds(period, today)[0].isoformat(),
                start=span[0], end=(stop - timedelta(days=1)).isoformat(),
                previous=(start - timedelta(days=1)).isoformat() if start > date.min else None,
                next=span[1] if stop <= today else None, points=points, profit=points[span[0]],
                bought=buys[1], buyQty=buys[2], sold=sum(s[2] for s in selected),
                sellQty=sum(s[3] for s in selected), fee=sum(s[4] for s in selected),
                count=buys[0] + sum(s[1] for s in selected))


def positions(resolve):
    groups = {}
    rows = db.fetch(db._BATCHES + """
        SELECT id, item, acc, server, buy_date, price, qty AS original,
               qty-sold_qty AS qty, buy_total-sold_cost AS cost
        FROM batches WHERE qty>sold_qty ORDER BY buy_date,id
    """)
    for row in rows:
        entry = resolve(row['item'])
        key = entry['key'] if entry else None
        group = groups.setdefault(key or ('custom', row['item']), dict(
            name=entry['name'] if entry else row['item'], key=key,
            icon=entry['icon'] if entry else None, qty=0, cost=0, batches=[]))
        batch = dict(row)
        group['qty'] += batch['qty']
        group['cost'] += batch['cost']
        group['batches'].append(batch)
    return sorted(groups.values(), key=lambda g: -g['cost'])


def valuations(groups, quotes):
    totals = dict(qty=sum(g['qty'] for g in groups), cost=sum(g['cost'] for g in groups))
    totals['verifiedQty'] = sum(g['qty'] for g in groups if quotes.get(g['key'],{}).get('checkState')=='已核验'
                                and quotes.get(g['key'],{}).get('low'))
    for field in ('low', 'average'):
        value = covered = cost = 0
        times = []
        for group in groups:
            quote = quotes.get(group['key'], {})
            rate = quote.get('currentLow',quote.get('low')) if field=='low' else quote.get('average')
            if field=='average' and (quote.get('referenceFailed') or quote.get('referenceState')!='priced'):
                rate = None
            if field == 'low':
                group['unitCost'] = (group['cost'] + group['qty'] // 2) // group['qty']
                group['netLow'] = None if rate is None else rate - (rate * 5 + 50) // 100
                group['reference'] = quote.get('average')
                group.update({k:quote.get(k) for k in ('checkState','verifiedTime','snapshot','samples','count',
                             'referenceState','referencePages','referenceComplete',
                             'referenceDays','referenceTime','referenceLimited','referenceFailed','staleReference','quoted')})
            instant = quote.get('quoted' if field == 'low' else 'referenceTime')
            if rate is not None and instant:
                times.append(instant)
            for row in [*group['batches'], group]:
                row[field] = None if rate is None else row['qty'] * rate
                if field == 'low' and rate is not None:
                    # 与卖出相同，按每批总金额扣费到分，避免单价舍入误差随数量放大。
                    if row is group:
                        row[field] = sum(b[field] for b in group['batches'])
                    else:
                        row[field] -= (row[field] * 5 + 50) // 100
            if rate is not None:
                value += group[field]
                cost += group['cost']
                covered += group['qty']
        if times:
            totals[field + 'Oldest'] = min(times)
        # 缺价部分不产生虚构亏损。仅按有报价的那部分成本算盈亏。
        totals[field] = dict(value=value if covered else None, covered=covered, cost=cost)
    return dict(totals=totals, rows=groups)
