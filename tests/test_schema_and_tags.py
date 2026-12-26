"""只操作测试目录中的数据库。覆盖配置写入、旧库备份及失败保护。"""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import db
import ledger_import
import ledger_schema
import undo
from test_entries import LedgerCase
from test_imports import STOCK


class Labels(LedgerCase):
    def test_edit_clear_latest_only(self):
        self.buy(self.a)
        self.buy(self.b)
        before = db.stats_overview(), [dict(b) for b in db.list_buys()]
        for color in db.TAG_COLORS:
            db.set_server_tag("梦江南", color)
            self.assertEqual(db.server_tags(), {"梦江南":color})
        with undo.request() as first:
            db.set_server_tag("梦江南", "mint")
        with undo.request() as second:
            db.set_server_tag("长安城", "sky")
        self.assertEqual(db.server_tags(), {"梦江南":"mint","长安城":"sky"})
        with self.assertRaises(ValueError):
            db.undo_latest(first['token'])
        db.undo_latest(second['token'])
        with undo.request() as receipt:
            db.set_server_tag("梦江南", "teal")
        db.undo_latest(receipt['token'])
        self.assertEqual(db.server_tags(), {"梦江南":"mint"})
        with undo.request() as receipt:
            db.set_server_tag("梦江南", None)
        self.assertEqual(db.server_tags(), {})
        db.undo_latest(receipt['token'])
        self.assertEqual(db.server_tags(), {"梦江南":"mint"})
        self.assertEqual((db.stats_overview(), [dict(b) for b in db.list_buys()]),before)

    def test_bad_requests_and_legacy_server(self):
        for server, color in [("", "sky"),("陌生区服", "sky"), ("梦江南", "#348812"),
                              ("梦江南", False), ("梦江南", []), (True,"sky"), (None,"sky")]:
            with self.assertRaises(ValueError):
                db.set_server_tag(server, color)
        self.assertEqual(len(db.TAG_COLORS),20)
        self.assertFalse(db.server_tags())
        self.buy(None)
        with db.transaction() as c:
            c.execute("UPDATE buys SET server='旧区服<&>'")
        db.set_server_tag("旧区服<&>", "violet")
        self.assertEqual(db.server_tags(), {"旧区服<&>":"violet"})
        self.assertEqual(db.stats_group("b.server")[0]["server"], "旧区服<&>")

    def test_replace_backup_retain_tag(self):
        self.buy(self.a)
        db.set_server_tag("梦江南", "sky")
        data = dict(csv=STOCK + "石头,A,梦江南,3,1,新批次\n",mode="replace")
        report=ledger_import.preview("inventory",data)
        result=ledger_import.commit("inventory",dict(data,receipt=report["receipt"]))
        with closing(sqlite3.connect(result["backup"])) as c:
            self.assertEqual(c.execute("SELECT server,color FROM server_tags").fetchall(), [("梦江南","sky")])
        self.assertEqual(db.server_tags(),{"梦江南":"sky"})


class Upgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/"game_ledger.db"
        patcher=patch.multiple(db, BASE_DIR=tmp.name,DB_PATH=str(self.path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def old(self, empty=False):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE accounts(id INTEGER PRIMARY KEY,name TEXT NOT NULL,zone TEXT,server TEXT,role TEXT,remark TEXT);
                CREATE TABLE buys(id INTEGER PRIMARY KEY,account_id INTEGER,item TEXT,price REAL,qty INTEGER,
                                  server TEXT,buy_date TEXT,remark TEXT);
                CREATE TABLE sales(id INTEGER PRIMARY KEY,buy_id INTEGER,price REAL,qty INTEGER,
                                   sale_date TEXT,remark TEXT,extra BLOB);
                CREATE TABLE preserved(content BLOB);
                INSERT INTO preserved VALUES(X'0041f9');
            """)
            if not empty:
                conn.executescript("""
                    INSERT INTO accounts VALUES(6,'0009','电信区','梦江南','旧角色','');
                    INSERT INTO buys VALUES(9,6,'旧道具',0.005,14,'梦江南','2018-01-01',NULL);
                    INSERT INTO sales VALUES(18,9,100.119,2,'2018-02-01','备注',X'00Fe');
                """)

    def backups(self):
        return list((self.folder/"backups").glob("*.db"))

    def test_upgrade_once_and_retain_record(self):
        self.old()
        db.init_db()
        upgraded=self.path.read_bytes()
        db.init_db()
        db.init_db()
        self.assertEqual(self.path.read_bytes(), upgraded)
        self.assertEqual(len(self.backups()),1)
        with closing(sqlite3.connect(self.backups()[0])) as old, closing(db.get_conn()) as new:
            self.assertEqual(old.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertIsNone(old.execute("SELECT 1 FROM sqlite_master WHERE name='server_tags'").fetchone())
            for table in ("accounts", "buys", "sales", "preserved"):
                columns=",".join(c[1] for c in old.execute(f"PRAGMA table_info({table})"))
                self.assertEqual(old.execute("SELECT * FROM "+table).fetchall(),
                                 [tuple(r) for r in new.execute(f"SELECT {columns} FROM {table}")])
            self.assertEqual(new.execute("SELECT account_id FROM accounts").fetchone()[0],"0009")
            self.assertEqual(new.execute("SELECT sale_time FROM sales").fetchone()[0],"2018-02-01 00:00:00")
        db.add_account("0002","电信区","梦江南","新角色")
        self.assertEqual(len(db.list_accounts()),2)

    def test_existing_empty_not_seeded(self):
        self.old(empty=True)
        db.init_db()
        self.assertFalse(db.list_accounts() or db.list_buys() or db.list_sales())
        self.assertEqual(len(self.backups()),1)

    def test_backup_failure_preserves_old_bytes(self):
        self.old()
        before=self.path.read_bytes()
        with patch.object(ledger_schema, "backup", side_effect=OSError("full")), self.assertRaises(OSError):
            db.init_db()
        self.assertEqual(before,self.path.read_bytes())
        self.assertFalse(self.backups())

    def test_rollback_even_after_ddl_and_updates(self):
        self.old()
        before=self.path.read_bytes()
        verify=ledger_schema._verify_original
        def change(conn, path, cols):
            conn.execute("UPDATE buys SET price=5")
            verify(conn,path,cols)
        with patch.object(ledger_schema, "_verify_original", side_effect=change), self.assertRaises(ledger_schema.IncompatibleLedger):
            db.init_db()
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(len(self.backups()),1)
        db.init_db()
        self.assertEqual(len(self.backups()),2)
        self.assertEqual(db.get_buy(9)["price"],.005)

    def test_unrelated_and_incomplete_files(self):
        for ddl in ["CREATE TABLE other(x)", "CREATE TABLE accounts(id INTEGER PRIMARY KEY)"]:
            with closing(sqlite3.connect(self.path)) as conn:
                conn.execute(ddl)
            before=self.path.read_bytes()
            with self.assertRaises(ledger_schema.IncompatibleLedger):
                db.init_db()
            self.assertEqual(before,self.path.read_bytes())
            self.assertFalse(self.backups())

    def test_malformed_database(self):
        for i,data in enumerate([b"", b"invalid database"*500]):
            path=self.folder/f"broken-{i}.db"
            path.write_bytes(data)
            with patch.object(db,"DB_PATH",str(path)), self.assertRaises((ledger_schema.IncompatibleLedger,sqlite3.DatabaseError)):
                db.init_db()
            self.assertEqual(data,path.read_bytes())

    def test_backup_wal_includes_recent_rows(self):
        self.old(empty=True)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            conn.execute("INSERT INTO accounts VALUES(2,'0003','电信区','梦江南','角色','')")
            conn.commit()
            db.init_db()
            with closing(sqlite3.connect(self.backups()[0].as_uri()+'?mode=ro&immutable=1', uri=True)) as old:
                self.assertEqual(old.execute("SELECT name FROM accounts").fetchone()[0],"0003")
                self.assertEqual(old.execute("PRAGMA integrity_check").fetchone()[0],"ok")
        self.assertEqual(db.list_accounts()[0]["account_id"],"0003")
