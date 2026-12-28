import concurrent.futures
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import db


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.saved = db.BASE_DIR, db.DB_PATH
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db.BASE_DIR = self.tmp.name
        db.DB_PATH = str(Path(db.BASE_DIR) / 'game_ledger.db')
        self.addCleanup(self.restore)
        db.init_db()
        self.a = db.add_account("A", "电信区", "梦江南", "甲")
        self.b = db.add_account("B", "电信区", "梦江南", "乙")
        self.c = db.add_account("A", "电信区", "长安城", "丙")

    def restore(self):
        db.BASE_DIR, db.DB_PATH = self.saved

    def buy(self, account, qty=1, price=1, date="2026-01-02", name="石头"):
        return db.add_buy(account, name, price, qty, "梦江南", date, "")

    def sell(self, account, qty=1, price=1, rate=0):
        return db.sell_fifo("石头", "梦江南", price, qty, "2026-02-12", rate,
                            account_id=account)


class Entries(LedgerCase):
    def test_backdated_balance_and_same_day_order(self):
        self.buy(self.a,10)
        self.buy(self.b,16)
        later, = self.sell(self.a,3)
        earlier, = db.sell_fifo("石头","梦江南",1,2,"2026-01-15",account_id=self.a)
        self.assertEqual([s['remain_after'] for s in db.list_sales()],[5,8])
        self.assertEqual(db.get_sale(later)['remain_after'],7)
        db.delete_sale(earlier)
        self.assertEqual(db.list_sales()[0]['remain_after'],7)
        self.sell(self.a,1)
        self.assertEqual([s['remain_after'] for s in db.list_sales()],[6,7])

    def test_scope_fifo_and_restore(self):
        self.buy(self.b, 20)
        later = self.buy(self.a, 5)
        earlier = self.buy(self.a, 2, 9, "2025-12-31")
        same_day = self.buy(self.a, 3, 3, "2025-12-31")
        ids = self.sell(self.a, 4, 12)
        self.assertEqual([db.get_sale(i)['buy_id'] for i in ids], [earlier, same_day])
        self.assertEqual(db.sold_qty_of(later), 0)
        self.assertEqual(db.get_sale(ids[0])['remain_after'], 6)
        with self.assertRaises(ValueError):
            self.sell(self.a, 7)
        db.delete_sale(ids[0])
        self.assertEqual(db.sold_qty_of(earlier), 0)
        self.assertEqual(db.sold_qty_of(same_day), 2)
        self.assertEqual([r['remain'] for r in db.inventory('all') if r['account']=='B'], [20])

    def test_unassigned_is_an_independent_group(self):
        other = self.buy(self.b)
        unassigned = self.buy(None)
        self.sell(None)
        self.assertEqual(db.sold_qty_of(other), 0)
        self.assertEqual(db.sold_qty_of(unassigned), 1)

    def test_per_line_half_up(self):
        self.buy(self.a, price=0)
        self.buy(self.a, price=0)
        self.sell(self.a, 2, .10, .05)
        st = db.stats_overview()
        self.assertEqual((st['tax'],st['profit'],st['sold_amt']),(.02,.18,.18))
        for group in ('all','account','server'):
            self.assertEqual(db.inventory(group), [])
        for col in ('b.item','b.server','a.account_id'):
            self.assertEqual(db.stats_group(col), [])
        self.assertEqual([r['fee'] for r in db.list_sales()],[.01,.01])

    def test_fractional_batch_cost(self):
        first = self.buy(self.a, 3, price=.005)
        second = self.buy(self.b, 2, price=.005)
        sale = self.sell(self.a, 1, .1, .05)[0]
        self.sell(self.b, 1, .1, .05)
        self.sell(self.a, 1, .1, .05)
        self.sell(self.a, 1, .1, .05)
        def check(want):
            sales = db.list_sales()
            self.assertEqual([r['cost_cents'] for r in reversed(sales) if r['buy_id'] == first], want)
            self.assertEqual([r['cost_cents'] for r in sales if r['buy_id'] == second],[1])
            totals = db.stats_overview()
            self.assertEqual(sum(r['cost_cents'] for r in sales), round(totals['sold_cost'] * 100))
            self.assertEqual(round(sum(r['profit'] for r in sales), 2), totals['profit'])
            self.assertEqual(round(totals['sold_cost'] + totals['remain_cost'], 2), totals['buy_total'])
            self.assertEqual(round(sum(r['remain_cost'] for r in db.inventory('all')), 2), totals['remain_cost'])
        check([1, 0, 1])
        db.delete_sale(sale)
        check([1, 0])
        db.update_buy(first, self.a, '石头', .015, 3, '梦江南', '2026-01-02')
        self.assertEqual(db.get_buy(first)['price'], .015)
        check([2, 1])

    def test_corrections(self):
        bid = self.buy(self.a, 3)
        self.sell(self.a, 2, 10)
        for account,name,qty,server in ((self.b,'石头',3,'梦江南'),(self.a,'其他',3,'梦江南'),
                                        (self.a,'石头',1,'梦江南'),(self.a,'石头',2,'长安城')):
            with self.assertRaises(ValueError):
                db.update_buy(bid, account, name, 1, qty, server, '2026-02-08')
        with self.assertRaises(ValueError):
            db.delete_buy(bid)
        db.update_buy(bid, self.a, '石头', 5, 4, '梦江南', '2026-02-08', '修正')
        self.assertEqual(db.stats_overview()['profit'], 10)
        self.assertEqual(db.list_sales()[0]['profit'], 10)
        self.assertEqual(db.get_buy(bid)['remark'], '修正')

    def test_validation(self):
        self.buy(self.a,5)
        for q in (1.2, True, -1, 0, "", None):
            with self.assertRaises(ValueError):
                self.sell(self.a,q)
        for price in (-1, '', 'Infinity', float('nan'), None):
            with self.assertRaises(ValueError):
                self.buy(self.a,price=price)
        with self.assertRaises(ValueError):
            self.buy(self.c)
        with self.assertRaises(ValueError):
            self.sell(self.a, rate=.15)
        self.assertEqual(db.stats_overview()['sale_cnt'],0)

    def test_concurrent_sale(self):
        self.buy(self.a)
        gate=threading.Barrier(6)
        def buy_last(_):
            gate.wait()
            try:
                return bool(self.sell(self.a))
            except ValueError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(buy_last,range(6))),1)
        self.assertEqual(db.stats_overview()['sale_cnt'],1)

    def test_migration(self):
        old = Path(db.BASE_DIR) / 'old.db'
        con=sqlite3.connect(old)
        con.executescript("""
        CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT,zone TEXT,server TEXT,role TEXT,remark TEXT);
        INSERT INTO accounts VALUES(2,'老账号','电信区','梦江南','角色','旧备注');
        CREATE TABLE buys(id INTEGER PRIMARY KEY,account_id INTEGER,item TEXT,price REAL,qty INTEGER,
                          server TEXT,buy_date TEXT,remark TEXT);
        INSERT INTO buys VALUES(1,2,'老道具',5,3,'梦江南','2020-01-01','');
        CREATE TABLE sales(id INTEGER PRIMARY KEY,buy_id INTEGER,price REAL,qty INTEGER,sale_date TEXT,remark TEXT);
        INSERT INTO sales VALUES(1,1,10,2,'2020-02-01','旧记录');
        """)
        con.close()
        db.DB_PATH=str(old)
        db.init_db()
        db.init_db()
        self.assertEqual(db.get_account(2)['account_id'],'老账号')
        self.assertEqual(db.get_sale(1)['sale_time'],'2020-02-01 00:00:00')

class BusinessDates(LedgerCase):
    def test_dated_fifo_revalidated_and_backdated_reports(self):
        import insights
        early = self.buy(self.a,1,100,'2026-11-01')
        same = self.buy(self.a,1,100,'2026-11-28')
        late = self.buy(self.a,5,100,'2026-12-25')
        self.buy(self.b,10,100,'2026-11-01')
        args = dict(item='石头',server='梦江南',account_id=self.a,price=130,
                    sale_date='2026-11-28',tax_rate=.05)
        for func in (db.sale_preview,db.sell_fifo):
            with self.assertRaises(ValueError):
                func(qty=3,**args)
        self.assertEqual(db.list_sales(),[])
        self.assertEqual(db.sale_preview(qty=2,**args)['batches'],[(early,1),(same,1)])
        db.sell_fifo(qty=2,**args)
        self.assertEqual(db.sold_qty_of(late),0)
        self.assertEqual(insights.earnings('month','2026-11-01')['profit'],4700)
        with self.assertRaises(ValueError):
            db.update_buy(early,self.a,'石头',100,1,'梦江南','2026-12-01')
        db.sell_fifo('石头','梦江南',150,1,'2026-12-25',account_id=self.a)
        self.assertEqual(db.list_sales()[0]['trade_day'],'2026-12-25')

    def test_future_and_legacy_zero_qty(self):
        import insights, ledger_import
        from datetime import date, timedelta
        today = db.today()
        future = (date.today()+timedelta(days=3)).isoformat()
        self.buy(self.a,1,0,today)
        with self.assertRaises(ValueError):
            self.buy(self.a,date=future)
        with self.assertRaises(ValueError):
            db.sell_fifo('石头','梦江南',100,1,future,account_id=self.a)
        self.assertEqual(db.inventory('all')[0]['remain'],1)
        self.assertEqual(db.stats_overview()['profit'],0)
        report = ledger_import.preview('inventory',dict(mode='merge',csv=
            '道具,账户,区服,单价,数量,日期\n石头,A,梦江南,2,1,'+future))
        self.assertEqual(report['errors'][0]['line'],2)
        with db.transaction() as conn:
            conn.execute("INSERT INTO buys(item,price,qty,server,buy_date) VALUES('零',5,0,'梦江南',?)",(today,))
        for period in ('day','week','month','quarter'):
            r = insights.earnings(period)
            self.assertEqual((r['count'],r['bought'],r['buyQty']),(1,0,1))
