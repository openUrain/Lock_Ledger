"""离线图标库与正式版空账本。临时数据库由测试用例创建。"""
from base64 import b64decode
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import sqlite3

import db
import item_art
import ledger_import
import undo
from test_entries import LedgerCase
from test_imports import STOCK


class ArtTests(LedgerCase):
    def setUp(self):
        super().setUp()
        self.buy(self.a, 1)
        self.buy(self.b, 2)
        db.add_buy(self.c, "石头", 10, 3, "长安城", "2026-02-01")
        self.pick = dict(item="石头", account="A", server="梦江南", icon=8182, label="金发·璨月蝶心")

    def test_readonly_verified_package(self):
        with closing(item_art._catalog()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(DISTINCT name) FROM labels").fetchone()[0],20310)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM png").fetchone()[0],4147)
            self.assertFalse(conn.execute("SELECT 1 FROM labels LEFT JOIN png ON png.id=icon WHERE png.id IS NULL").fetchone())
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE unplanned(x TEXT)")
        with patch.object(item_art, "CATALOG", Path(db.BASE_DIR)/"missing.sqlite"):
            with self.assertRaises(ValueError):
                item_art.images([1])

    def test_batch_images(self):
        result = item_art.images([604, 998, 604, 8182, 999999])
        self.assertEqual(set(result), {604,998,8182})
        for data in result.values():
            self.assertTrue(b64decode(data, validate=True).startswith(b'\x89PNG\r\n\x1a\n'))
        for invalid in ["604", {}, None, [-1], [0], [1.23], [True], ["604"], [604]*129]:
            with self.assertRaises(ValueError):
                item_art.images(invalid)

    def test_scope_and_totals(self):
        before = db.stats_overview(), db.inventory('all')
        item_art.choose(self.pick)
        item_art.choose(dict(self.pick, server='长安城', label='飞天舞阙礼盒', icon=604))
        self.assertEqual(len(item_art.choices()),2)
        item_art.choose(dict(self.pick, account='B', label='飞天舞阙', icon=11957))
        self.assertEqual({(p["account"],p["server"]):p["icon"] for p in item_art.choices()},
                         {("A","梦江南"):8182,("B","梦江南"):11957,("A","长安城"):604})
        self.assertEqual(before,(db.stats_overview(),db.inventory('all')))
        self.sell(self.a, 1)
        groups=db.stats_group('b.item')
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["contexts"], sorted([["A","长安城"], ["B","梦江南"]]))
        self.assertEqual(len(item_art.choices()),3)
        self.assertNotIn("contexts",db.stats_group('b.server')[0])

    def test_detached_scope(self):
        db.add_buy(None, '石头', 15, 1, '梦江南', '')
        item_art.choose(dict(self.pick, account=''))
        self.assertEqual([p['account'] for p in item_art.choices()],[''])
        self.assertIn(['', '梦江南'], db.stats_group('b.item')[0]['contexts'])

    def test_refuse_unrelated_or_invalid(self):
        for changes in [dict(account='陌生账号'),dict(server='天鹅坪'),dict(item='名称被修改'),
                        dict(label='金发·璨月蝶心',icon=604),dict(icon=True),dict(icon=-1),
                        dict(icon=1.0),dict(label=''),dict(server=1),dict(account=[]),dict(icon=None)]:
            with self.assertRaises(ValueError), undo.request():
                item_art.choose({**self.pick,**changes})
        self.assertEqual(item_art.choices(),[])

    def test_latest_undo_of_reset_and_update(self):
        item_art.choose(self.pick)
        with undo.request() as receipt:
            item_art.choose(dict(self.pick, icon=604, label='飞天舞阙礼盒'))
        self.assertEqual(item_art.choices()[0]['icon'],604)
        db.undo_latest(receipt['token'])
        self.assertEqual(item_art.choices(),[self.pick])
        with undo.request() as receipt:
            item_art.choose(dict(self.pick,icon=None))
        self.assertEqual(item_art.choices(),[])
        db.undo_latest(receipt['token'])
        self.assertEqual(item_art.choices(),[self.pick])
        with undo.request() as second:
            self.buy(self.b)
        with self.assertRaises(ValueError):
            db.undo_latest(receipt['token'])
        db.undo_latest(second['token'])
        self.assertEqual(item_art.choices(),[self.pick])

    def test_import_includes_choice_in_backup_and_undo(self):
        item_art.choose(self.pick)
        payload = dict(csv=STOCK + '石头,A,梦江南,3,1,同名新批次\n',mode='replace')
        report = ledger_import.preview('inventory',payload)
        with undo.request() as receipt:
            result = ledger_import.commit('inventory',dict(payload,receipt=report['receipt']))
        with closing(sqlite3.connect(result["backup"])) as conn:
            self.assertEqual(conn.execute("SELECT icon FROM icon_choices").fetchone()[0],8182)
        self.assertEqual(item_art.choices(),[self.pick])
        db.undo_latest(receipt['token'])
        self.assertEqual(len(db.list_buys()),3)
        self.assertEqual(item_art.choices(),[self.pick])

    def test_existing_ledger_does_not_seed(self):
        before = db.stats_overview()
        db.init_db()
        self.assertEqual(db.stats_overview(),before)
        self.assertEqual(item_art.choices(),[])

