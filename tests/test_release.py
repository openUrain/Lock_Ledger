"""正式版验收。每个子进程使用隔离的 Windows 用户数据目录。"""
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Release(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.path = self.home / "GameLedger" / "game_ledger.db"
        self.env = dict(os.environ, APPDATA=str(self.home))

    def run_python(self, *args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=ROOT,
                              env=self.env, capture_output=True, encoding="utf-8")

    def test_clean_install_uses_original_location_and_starts_empty(self):
        result = self.run_python("-c", """
import db, item_art
db.init_db()
db.init_db()
assert not (db.list_accounts() or db.list_buys() or db.list_sales())
assert not db.server_tags() and not item_art.choices()
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.path.is_file(), "未使用 1.1.9 的账本目录")
        self.assertEqual(list(self.home.iterdir()), [self.path.parent])
        self.assertFalse((self.path.parent / "backups").exists())

    def prepare(self):
        return self.run_python("setup_guard.py")

    def test_prepare_accepts_fresh_install_but_never_replaces_orphaned_data(self):
        result = self.prepare()
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "NO_LEDGER"))
        self.assertFalse(self.path.parent.exists())
        self.path.parent.mkdir()
        Path(str(self.path) + "-wal").write_bytes(b"orphan")
        self.assertEqual(self.prepare().returncode, 22)
        self.assertNotEqual(self.run_python("-c", "import db; db.init_db()").returncode, 0)
        self.assertFalse(self.path.exists())

    def test_prepare_backups_stand_alone_before_any_upgrade(self):
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path)) as old:
            old.executescript("""
                CREATE TABLE accounts(id INTEGER PRIMARY KEY, account_id TEXT,zone TEXT,server TEXT,role TEXT,remark TEXT);
                CREATE TABLE buys(id INTEGER PRIMARY KEY,account_id INTEGER,item TEXT,price REAL,qty INTEGER,
                                  server TEXT,buy_date TEXT,remark TEXT);
                CREATE TABLE sales(id INTEGER PRIMARY KEY,buy_id INTEGER,price REAL,qty INTEGER,sale_date TEXT,remark TEXT);
                CREATE TABLE extra(data BLOB);
                PRAGMA journal_mode=WAL;
                PRAGMA wal_autocheckpoint=0;
                INSERT INTO accounts VALUES(3,'001','电信区','梦江南','甲','旧备注');
                INSERT INTO extra VALUES (X'00ADFF');
            """)
            self.assertGreater(Path(str(self.path) + "-wal").stat().st_size, 0)
            for count in (1, 2):
                result = self.prepare()
                self.assertEqual(result.returncode, 0, result.stderr)
                files = list((self.path.parent / "backups").glob("*.db"))
                self.assertEqual(len(files), count)
                saved = self.path.parent / "backups" / result.stdout.strip()
                self.assertIn(saved, files)
                self.assertIn("-before-install-1.3.10-", saved.name)
                with closing(sqlite3.connect(saved.as_uri() + "?mode=ro&immutable=1", uri=True)) as copy:
                    self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(copy.execute("SELECT * FROM extra").fetchall(), [(b"\x00\xad\xff",)])
                    self.assertEqual(copy.execute("SELECT account_id FROM accounts").fetchall(), [("001",)])
                    self.assertEqual(copy.execute("SELECT * FROM sqlite_master").fetchall(),
                                     old.execute("SELECT * FROM sqlite_master").fetchall())

    def test_prepare_refuses_writer_and_failed_backup(self):
        self.assertEqual(self.run_python("-c", "import db; db.init_db()").returncode, 0)
        before = self.path.read_bytes()
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.prepare().returncode, 21)
        (self.path.parent / "backups").write_bytes(b"reserved")
        result = self.prepare()
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertFalse(result.stdout)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual((self.path.parent / "backups").read_bytes(), b"reserved")

    def test_preflight_also_saves_watch_and_preferences(self):
        result = self.run_python('-c','import db;db.init_db()')
        self.assertEqual(result.returncode,0)
        with closing(sqlite3.connect(self.path.parent/'market.sqlite')) as m:
            m.executescript("CREATE TABLE favorites(key); INSERT INTO favorites VALUES('bundle_91171');")
        for key in ('account-defaults','table-preferences','window-preferences'):
            (self.path.parent/(key+'.json')).write_bytes(b'{}')
        result = self.prepare()
        self.assertEqual(result.returncode,0)
        folder = self.path.parent/'backups'/(Path(result.stdout.strip()).stem+'-settings')
        self.assertEqual(len(list(folder.glob('*.json'))),3)
        with closing(sqlite3.connect((folder/'market.sqlite').as_uri()+'?mode=ro',uri=True)) as m:
            self.assertEqual(m.execute('SELECT key FROM favorites').fetchone()[0],'bundle_91171')
