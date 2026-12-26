import base64
import io
from contextlib import closing
import sqlite3
from pathlib import Path
from unittest.mock import patch
import openpyxl

import db
from test_entries import LedgerCase
import ledger_import as imp

ACCOUNT = "账号,大区,区服,角色,备注\n"
STOCK = "道具名称,账号,区服,单价,库存数量,备注\n"
VALID = STOCK + "玉石,A,长安城,10,2,备注一\n衣服,A,梦江南,120,4,备注二\n"


class ImportTests(LedgerCase):
    def setUp(self):
        super().setUp()
        self.first = self.buy(self.a, 6)
        self.sell(self.a, 2)
        self.other = self.buy(self.b, 3)

    def rows(self, file=None):
        with closing(sqlite3.connect(file or db.DB_PATH)) as c:
            return [c.execute("SELECT * FROM " + table + " ORDER BY id").fetchall()
                    for table in ("accounts","buys","sales")]

    def apply(self, kind, payload):
        preview = imp.preview(kind, payload)
        self.assertEqual(preview['errors'], [])
        return imp.commit(kind, dict(payload, receipt=preview["receipt"]))

    def test_invalid_never_writes(self):
        orig = self.rows()
        for kind, bad in [
            ("inventory", VALID+"行,,梦江南,100,2"),
            ("inventory", "道具名称,大区,账号,区服,数量,单价\n物品,双线区,A,梦江南,1,30"),
            ("inventory", STOCK), ("inventory",""),
            ("inventory",VALID+"错行,A,长安城,0,2.8\n"),
            ("inventory",VALID+"零件数,A,长安城,12,0\n"),
            ("inventory",VALID+"错行,A,不存在,100,3\n"),
            ("inventory",VALID+"错行,B,长安城,100,3\n"),
            ("inventory",VALID+"错行,不存在,梦江南,100,3\n"),
            ("inventory",VALID+"错行,A,长安城,NaN,3\n"),
            ("accounts",ACCOUNT+"D,电信区,梦江南,好\nZ,双线区,长安城,错"),
            ("accounts",ACCOUNT+"D,电信区,梦江南,好\nD,电信区,梦江南,重复"),
        ]:
            for mode in ('merge','replace'):
                req = dict(mode=mode,csv=bad)
                self.assertTrue(imp.preview(kind, req)["errors"])
                with self.assertRaises(ValueError):
                    imp.commit(kind, dict(req,receipt="forged"))
                self.assertEqual(self.rows(), orig)
        self.assertFalse((Path(db.BASE_DIR)/'backups').exists())

    def test_replacement_snapshot_is_exact(self):
        orig = self.rows()
        info = self.apply("inventory",dict(mode="replace",csv=VALID))
        self.assertEqual(self.rows(info["backup"]), orig)
        self.assertFalse(self.rows()[2])
        self.assertEqual(len(db.list_buys()), 2)
        self.assertEqual(db.list_buys('玉石')[0]['account_id'], self.c)
        self.assertEqual(db.list_buys('玉石')[0]['remark'], '备注一')
        changed = self.rows()
        info2 = self.apply("inventory",dict(mode="replace",csv=VALID))
        self.assertNotEqual(info["backup"], info2["backup"])
        self.assertEqual(self.rows(info2["backup"]), changed)
        self.assertEqual(self.rows(info["backup"]), orig)

    def test_replacement_relinks_by_account_and_server(self):
        bid = db.add_buy(self.c, '玉石', 10, 3, '长安城', db.today())
        self.apply("accounts",dict(mode="replace",csv=ACCOUNT+"A,电信区,梦江南,新甲\nA,电信区,长安城,新丙\n"))
        self.assertEqual(db.get_account(db.get_buy(self.first)['account_id'])['role'], "新甲")
        self.assertEqual(db.get_account(db.get_buy(bid)['account_id'])['role'], "新丙")
        self.assertIsNone(db.get_buy(self.other)['account_id'])
        self.assertEqual(len(db.list_sales()),1)

    def test_backup_failure(self):
        old = self.rows()
        with patch.object(imp, "backup", side_effect=OSError("full")), self.assertRaises(OSError):
            self.apply("inventory",dict(mode="replace",csv=VALID))
        self.assertEqual(self.rows(), old)

    def test_rollback_after_clear(self):
        with db.transaction() as conn:
            conn.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON buys WHEN NEW.item='衣服'
                         BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END""")
        old = self.rows()
        for mode in ("merge","replace"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.apply("inventory",dict(mode=mode,csv=VALID))
            self.assertEqual(self.rows(), old)

    def test_stale_or_altered_preview(self):
        payload = dict(mode="replace",csv=VALID)
        receipt = imp.preview("inventory",payload)["receipt"]
        with self.assertRaises(ValueError):
            imp.commit("inventory",dict(mode="merge",csv=VALID,receipt=receipt))
        with self.assertRaises(ValueError):
            imp.commit("inventory",dict(mode="replace",csv=VALID.replace("玉石","新"),receipt=receipt))
        self.buy(self.b,2)
        old=self.rows()
        with self.assertRaises(ValueError):
            imp.commit("inventory",dict(payload,receipt=receipt))
        self.assertEqual(self.rows(),old)

    def test_merge_does_not_deduplicate(self):
        two = STOCK + "道具,A,梦江南,1,2,相同\n道具,A,梦江南,1,2,相同\n"
        self.apply('inventory', dict(mode='merge', csv=two))
        self.assertEqual([r['qty'] for r in db.list_buys('道具')], [2, 2])
        self.assertEqual(db.sold_qty_of(self.first), 2)

    def test_xlsx(self):
        f=io.BytesIO()
        book=openpyxl.Workbook()
        book.active.append(["道具名称","区服","账户","单价","总价","库存数量","备注"])
        book.active.append(["玉石","梦江南","A",3,12,4,"测试"])
        book.save(f)
        self.apply("inventory",dict(mode='merge',xlsx_b64=base64.b64encode(f.getvalue()).decode()))
        self.assertEqual(db.list_buys("玉石")[0]["qty"],4)
        self.assertEqual(len(db.list_sales()),1)

