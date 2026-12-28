"""通过库存接口和真实 CSV 响应验证，使用隔离临时账本。"""
import csv
import io
import json
from threading import Thread
from urllib.request import ProxyHandler, build_opener

import db
import server
import undo
from test_entries import LedgerCase


class ActiveStock(LedgerCase):
    def setUp(self):
        super().setUp()
        http = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        worker = Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(http.shutdown)
        self.base = f'http://127.0.0.1:{http.server_port}/api/'
        self.client = build_opener(ProxyHandler({}))

    def get(self, path):
        with self.client.open(self.base + path, timeout=4) as response:
            return response.read().decode('utf-8-sig')

    def exported(self):
        return list(csv.DictReader(io.StringIO(self.get('inventory/export'))))

    def test_sale_removes_stock_from_api_and_csv(self):
        self.buy(self.a, qty=2)
        self.sell(self.a, qty=2)
        self.assertEqual(self.exported(), [])
        self.assertEqual(self.get('inventory/export').splitlines(), ['道具名称,区服,账户,单价,总价,库存数量,备注'])
        self.assertEqual(json.loads(self.get('meta'))['item_names'], [])
        for group in ('all', 'account', 'server'):
            self.assertEqual(json.loads(self.get('inventory?group=' + group)), [])

    def test_csv_keeps_original_columns_and_only_reports_remaining_quantity(self):
        db.add_buy(self.a, '石头', 8, 5, '梦江南', '2026-01-01', '留给朋友, 两件')
        self.buy(self.b, qty=1, price=12)
        self.sell(self.a, 3)
        self.sell(self.b, 1)
        csv_rows = list(csv.reader(io.StringIO(self.get('inventory/export'))))
        self.assertEqual(csv_rows, [
            ['道具名称', '区服', '账户', '单价', '总价', '库存数量', '备注'],
            ['石头', '梦江南', 'A', '8.0', '16.0', '2', '留给朋友, 两件'],
        ])

    def test_sold_batch_does_not_supply_remark_or_price(self):
        db.add_buy(self.a, '石头', 65, 2, '梦江南', '2026-01-01', '旧批次')
        self.buy(self.a, qty=3, price=0)
        self.buy(self.b, qty=1, price=7)
        self.sell(self.a, qty=2)
        self.sell(self.b)
        records = self.exported()
        self.assertEqual(len(records), 1)
        row = records[0]
        self.assertEqual((row['账户'], row['库存数量'], float(row['单价']), row['备注']), ('A','3',0,''))
        self.assertEqual(db.inventory('server')[0]['buy_qty'], 3)
        self.assertEqual(len(json.loads(self.get('buys'))), 1)
        self.assertEqual(json.loads(self.get('meta'))['account_ids'], ['A'])
        self.assertEqual(len(db.list_sales()), 2)

    def test_closed_groups_excluded_but_totals_include_completed_sales(self):
        first = self.buy(self.a, qty=1, price=7)
        second = self.buy(self.a, qty=3, price=9)
        self.sell(self.a, qty=1, price=12)
        db.add_buy(self.c, '已清仓', 1, 1, '长安城', '2026-01-02')
        db.sell_fifo('已清仓', '长安城', 8, 1, '2026-01-03', account_id=self.c)
        self.assertEqual([r["id"] for r in db.list_buys()], [second])
        self.assertEqual(db.get_buy(first)['qty'],1)
        for dimension in ('server','item','account'):
            report = json.loads(self.get('stats?overview=1&group=' + dimension))
            row, = report['rows']
            self.assertEqual((row['buy_total'],row['profit'],row['remain_cost']), (34,5,27))
            self.assertEqual(report['overview']['profit'], 12)
            self.assertEqual(report['rows'], json.loads(self.get('stats?group=' + dimension)))
        self.assertEqual(json.loads(self.get('meta'))['servers'], ['梦江南'])
        self.sell(self.a, qty=3, price=10)
        for dimension in ('server','item','account'):
            report = json.loads(self.get('stats?overview=1&group=' + dimension))
            self.assertEqual(report['rows'], [])
            self.assertEqual(report['overview'], dict(buy_total=35, sold_amt=50, tax=0, profit=15, remain_cost=0))
        self.assertEqual(len(json.loads(self.get('sales'))), 3)

    def test_zero_quantity_is_never_written_and_legacy_zero_is_preserved(self):
        with self.assertRaises(ValueError):
            self.buy(self.a, qty=0)
        with db.transaction() as c:
            old = c.execute("INSERT INTO buys(item, qty, price, server) VALUES('旧记录',0,7,'旧区服')").lastrowid
        db.init_db()
        self.assertEqual(db.stats_overview()['buy_cnt'], 0)
        self.assertFalse(db.list_buys() or self.exported() or db.stats_group('b.item'))
        self.assertEqual(db.get_buy(old)['qty'], 0)
        self.assertFalse(json.loads(self.get('meta'))['item_names'])
        active = self.buy(self.a, 1, 0)
        with self.assertRaises(ValueError):
            db.update_buy(active, self.a, '石头', 0, 0, '梦江南', '2026-01-02')
        self.assertEqual(db.get_buy(active)['qty'], 1)
        self.assertEqual(self.exported()[0]['库存数量'], '1')

    def test_undo_restock_and_remove_sale_recompute_stock(self):
        self.buy(self.a, 2)
        with undo.request() as receipt:
            self.sell(self.a, 2)
        self.assertFalse(self.exported())
        db.undo_latest(receipt['token'])
        self.assertEqual(self.exported()[0]['库存数量'], '2')
        sale, = self.sell(self.a, 2)
        new = self.buy(self.a, 3)
        self.assertEqual([r['id'] for r in db.list_buys()], [new])
        self.assertEqual(self.exported()[0]['库存数量'], '3')
        db.delete_sale(sale)
        self.assertEqual(self.exported()[0]['库存数量'], '5')

    def test_csv_preserves_aggregated_cost_and_rejects_conflict(self):
        import ledger_import
        self.buy(self.a,199,100)
        self.buy(self.a,1,101)
        payload = dict(csv=self.get('inventory/export'),mode='replace')
        report = ledger_import.preview('inventory',payload)
        self.assertEqual(report['errors'],[])
        ledger_import.commit('inventory',dict(payload,receipt=report['receipt']))
        self.assertEqual(db.inventory('all')[0]['remain'],200)
        self.assertEqual(db.stats_overview()['remain_cost'],20001)
        db.sell_fifo('石头','梦江南',120,51,db.today(),account_id=self.a)
        stats = db.stats_overview()
        self.assertEqual(round((stats['sold_cost']+stats['remain_cost'])*100),2000100)
        payload['csv'] = '道具,账号,区服,单价,总价,数量\n石头,A,梦江南,100.00,20001,200\n'
        self.assertEqual(ledger_import.preview('inventory',payload)['errors'],[])
        payload['csv'] += '石头,A,梦江南,100,20100,200\n'
        bad = ledger_import.preview('inventory',payload)
        self.assertEqual(bad['errors'][0]['line'],3)
        self.assertNotIn('receipt',bad)
