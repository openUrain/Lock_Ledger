import json
import time
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from collector import Collector
from market import Market
from sources import price_history, Unavailable, PublicFeed
import db
from test_entries import LedgerCase


class TrendTests(TestCase):
    def test_actual_daily_mean_and_fill_do_not_reweight_statistics(self):
        end = date(2026,1,7)
        d = end - timedelta(days=30)
        result = price_history({d:[110,111], d+timedelta(days=3):[320],end:[900]},end)
        curve = result['trend']
        self.assertEqual((result['samples'],result['average'],result['high'],result['bottom']),(3,180,320,110))
        self.assertEqual(len(curve),30)
        self.assertEqual(curve[1]['price'],111)
        self.assertEqual(curve[2]['samples'],0)
        self.assertEqual(curve[2]['sourceDay'],d.isoformat())
        self.assertEqual(curve[-1]['price'],320)
        self.assertEqual(curve[-1]['day'],'2026-01-06')

    def test_no_future_fill_and_previous_window(self):
        end = date(2026,3,4)
        first=end-timedelta(days=30)
        data={first+timedelta(days=3):[6000]}
        self.assertIsNone(price_history(data,end)['trend'][2]['price'])
        prior=first-timedelta(days=6)
        result=price_history(data|{prior:[1000,1100],prior-timedelta(days=1):[1]},end)
        self.assertEqual(result['trend'][0]['price'],1050)
        self.assertEqual(result['trend'][0]['sourceDay'],prior.isoformat())
        self.assertEqual((result['average'],result['samples']),(6000,1))
        self.assertIsNone(price_history({},end)['average'])
        self.assertTrue(all(v['price'] is None for v in price_history({},end)['trend']))

    def test_real_preview_sample(self):
        path = Path(__file__).resolve().parents[1]/'catalog/trends.json'
        q = json.loads(path.read_text('utf8'))['bundle_91171']
        curve = q['trend']
        self.assertEqual((q['average'],q['samples']),(78663,281))
        self.assertEqual(len(curve),30)
        self.assertEqual(sum(p['samples'] for p in curve),281)
        gap = next(p for p in curve if p['day']=='2026-12-19')
        self.assertEqual((gap['price'],gap['sourceDay'],gap['samples']),(79550,'2026-12-18',0))

    def test_service_reuses_history_and_retains_it_on_failure(self):
        with TemporaryDirectory() as tmp:
            c=Collector(Path(tmp))
            key='bundle_91171'
            reply = price_history({date(2026,12,22):[200]},date(2026,12,26))
            with patch.object(c.feed,'reference',return_value=reply) as ref:
                for _ in range(2):
                    self.assertEqual(c.reply(dict(op='history',keys=[key]))[key]['quote']['average'],200)
                ref.assert_called_once_with('雪缕含星礼盒')
                with self.assertRaises(ValueError):
                    c.reply(dict(op='history',keys=['../../other']))
                self.assertEqual(ref.call_count,1)
            with patch('collector.now',return_value=9999999999), patch.object(c.feed,'reference',side_effect=Unavailable()):
                cached=c.history(key,False)
                self.assertEqual(cached['quote']['average'],200)
                self.assertEqual(cached['failed'],['参考价'])


class RemoteTests(LedgerCase):
    def setUp(self):
        super().setUp()
        self.m=Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)
        self.m.relay=Mock()
        self.key='bundle_91171'

    def test_separate_history_and_listing(self):
        q=price_history({date(2026,12,20):[22000]},date(2026,12,26))
        self.m.relay.call.side_effect=[{self.key:dict(quote=dict(q,referenceTime=999),failed=[])},
                                      {self.key:dict(quote=dict(count=1,noticeCount=9,noticeTime=int(time.time()),
                                                                prices=[33300],low=33300,quoted=99),failed=[])}]
        self.m.remote_detail(self.key,lambda m:None,False)
        current=self.m.view('detail',self.key)['rows'][0]
        self.assertEqual(current['trend'][-1]['price'],22000)
        self.assertEqual((current['noticeCount'],current['count']),(9,1))
        self.m.store({self.key:dict(average=3,trend=[],referenceTime=900)})
        self.assertEqual(self.m.quotes()[self.key]['trend'],q['trend'])
        self.assertNotIn('trend',next(r for r in self.m.view('market')['rows'] if r['key']==self.key))

    def test_no_local_account_or_custom_name_sent(self):
        self.buy(self.a,1,10,name='私人名称')
        self.buy(self.b,1,20,name='雪缕含星礼盒')
        self.m.relay.call.side_effect=[
            dict(status='已更新',board=dict(started=80,finished=100,rows={'雪缕含星礼盒':3})),
            dict(status='已更新',board=dict(started=80,finished=100,rows={'雪缕含星礼盒':dict(count=7,low=400)})),
            {self.key:dict(quote=dict(count=4,quoted=200),failed=[])}]
        self.m.remote_basic(lambda msg:None,False)
        self.assertEqual(self.m.relay.call.call_args_list[-1].kwargs['keys'],[self.key])
        self.assertNotIn('私人名称',str(self.m.relay.call.call_args_list))
        self.assertEqual(self.m.quotes()[self.key]['count'],4)
        self.assertEqual(self.m.quotes()[self.key]['noticeCount'],3)
