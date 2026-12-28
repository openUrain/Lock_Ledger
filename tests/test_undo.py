from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch
from pathlib import Path
import sqlite3

import db
import ledger_import
import undo
from test_entries import LedgerCase
from test_imports import VALID, ACCOUNT


class UndoTests(LedgerCase):
    def capture(self, func, *args):
        with undo.request() as result:
            func(*args)
        return result["token"]

    def snapshot(self):
        with closing(db.get_conn()) as c:
            return [[tuple(row) for row in c.execute("SELECT * FROM " + t + " ORDER BY id")]
                    for t in ("accounts", "buys", "sales")]

    def test_latest_only_and_no_replay(self):
        first = self.capture(self.buy, self.a)
        before = self.snapshot()
        latest = self.capture(self.buy, self.b)
        for token in (None, first, ""):
            with self.assertRaises(ValueError):
                db.undo_latest(token)
        with self.assertRaises(ValueError), undo.request():
            self.sell(self.a, 3)
        with undo.request() as reply:
            db.sale_preview('石头', '梦江南', 1, 1, account_id=self.b,sale_date=db.today())
            self.assertFalse(reply)
        db.undo_latest(latest)
        self.assertEqual(before, self.snapshot())
        with self.assertRaises(ValueError):
            db.undo_latest(latest)
        with self.assertRaises(ValueError):
            db.undo_latest(first)

    def test_sell_split(self):
        self.buy(self.a)
        self.buy(self.a, 5)
        self.buy(self.b)
        before = self.snapshot()
        token = self.capture(self.sell, self.a, 2, .1, .05)
        self.assertEqual(len(db.list_sales()), 2)
        self.assertEqual(db.stats_overview()['tax'], .02)
        db.undo_latest(token)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(db.stats_overview()['tax'], 0)

    def test_updates_and_deletions(self):
        bid = self.buy(self.a, 3)
        second = self.buy(self.b)
        sid = self.sell(self.a)[0]
        for action, args in [
            (db.delete_sale, (sid,)), (db.delete_buy, (second,)), (db.delete_account, (self.a,)),
            (db.update_account, (self.a, "A", "电信区", "梦江南", "新角色")),
            (db.add_account, ('C','电信区','梦江南','新')),
            (db.update_buy, (bid, self.a, "石头", 50, 5, "梦江南", "2026-01-04")),
        ]:
            before = self.snapshot()
            db.undo_latest(self.capture(action, *args))
            self.assertEqual(self.snapshot(), before)

    def test_import_modes_and_backup_survive(self):
        self.buy(self.a, 2)
        self.buy(self.b, 4)
        self.buy(None, 2)
        self.sell(self.b)
        before = self.snapshot()
        for kind, csv in (("inventory",VALID),("accounts",ACCOUNT+"A,电信区,梦江南,新角色\nD,电信区,长安城,今\n")):
            for mode in ("merge", "replace"):
                payload = dict(csv=csv, mode=mode)
                payload['receipt'] = ledger_import.preview(kind, payload)['receipt']
                token = self.capture(ledger_import.commit, kind, payload)
                if kind == "inventory":
                    expected = 1 if mode == "merge" else 0
                    self.assertEqual(len(db.list_buys(account_id=None)), expected)
                    self.assertEqual(len(db.list_sales()), expected)
                db.undo_latest(token)
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(list((Path(db.BASE_DIR) / "backups").glob("*.db"))), 2)

    def test_stale_external_writer(self):
        token = self.capture(self.buy, self.a)
        with closing(sqlite3.connect(db.DB_PATH)) as c, c:
            c.execute("UPDATE accounts SET role='外部修改' WHERE id=?", (self.a,))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            db.undo_latest(token)
        self.assertEqual(self.snapshot(), before)

    def test_double_click_undo(self):
        token = self.capture(self.buy, self.a)
        def try_undo(_):
            try:
                db.undo_latest(token)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(sum(pool.map(try_undo, range(3))), 1)
        self.assertFalse(db.list_buys())

    def test_deadline(self):
        token = self.capture(self.buy, self.a)
        with patch.object(undo, "monotonic", return_value=undo.monotonic()+6):
            with self.assertRaises(ValueError):
                db.undo_latest(token)
        self.assertEqual(len(db.list_buys()), 1)

    def test_no_account_guess_from_role(self):
        data = "道具名称,角色,区服,单价,数量\n物品,甲,梦江南,20,1"
        for mode in ("merge", "replace"):
            self.assertTrue(ledger_import.preview("inventory", dict(csv=data,mode=mode))["errors"])

