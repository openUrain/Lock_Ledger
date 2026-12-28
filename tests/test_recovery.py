"""只使用临时目录和模拟上游，覆盖已发布观测的恢复链路。"""
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import collector
import db
from daily_market import beijing_day
from gateway import Gateway
from market import Market
from test_entries import LedgerCase
from test_trust import KEY, NAME, direct

NOW = 1798430400


class Published(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.clock = self.enterContext(patch('time.time',return_value=NOW))
        self.c = collector.Collector(self.state)
        self.g = Gateway(self.c,workers=0)
        self.path = self.state/(KEY+'.json')

    def test_failed_single_archive_recovers_original_day_without_restart(self):
        c = self.c
        day = beijing_day(NOW)
        c.record_single(KEY,direct(NOW-120))
        def cached_price():
            body = b'{"op":"market"}'
            env = dict(PATH_INFO='/api/v1/query',REQUEST_METHOD='POST',CONTENT_TYPE='application/json',
                       CONTENT_LENGTH=len(body))
            env['wsgi.input'] = BytesIO(body)
            return json.loads(self.g(env,lambda *a:None)[0])['data']['singles'][KEY]['low']
        self.assertEqual(cached_price(),79900)
        with patch.object(c.feed,'listing',return_value=dict(low=77500,count=2)), \
             patch.object(c.feed,'publicity_count',return_value=0), \
             patch.object(c.archive,'record',side_effect=OSError) as fail:
            c.fetch(KEY,False,True)
        fail.assert_called_once()
        self.assertEqual(len(c.pending_archive),1)
        self.assertEqual(self.g.summary()['singles'][KEY]['low'],77500)
        self.assertEqual(cached_price(),77500)
        self.assertEqual(collector.read(self.path)['low'],77500)
        self.clock.return_value += 86400
        c.record_single(KEY,direct(NOW+86400,75000,1))
        c.maintenance()
        self.assertFalse(c.pending_archive)
        days = c.archive.read([day,day+1],day+1)
        self.assertEqual(days[str(day)]['rows'][NAME],[77500,2,NOW])
        self.assertEqual(days[str(day)]['sources'][NAME],'wbl')
        self.assertEqual(days[str(day+1)]['rows'][NAME],[75000,1,NOW+86400])
        self.assertEqual(self.g.query({},'market')['singles'][KEY]['low'],75000)
        c.retry_archive()
        self.assertEqual(days,c.archive.read([day,day+1],day+1))

    def test_unpublished_result_is_not_archived(self):
        c = self.c
        with patch.object(c.feed,'listing',return_value=dict(low=77500,count=2)), \
             patch.object(c.feed,'publicity_count',return_value=0), \
             patch('collector.publish',side_effect=OSError), self.assertRaises(OSError):
            c.fetch(KEY,False,True)
        self.assertNotIn(KEY,c.singles)
        self.assertFalse(c.pending_archive)
        self.assertFalse(c.archive.versions(beijing_day(NOW)))

    def test_corrupt_single_and_history_do_not_break_replay(self):
        self.path.with_suffix('.bak').write_bytes(collector.encode(direct(NOW-90)))
        history = self.path.with_suffix('.history.json')
        history.write_bytes(collector.encode(dict(referenceTime=NOW,samples=1,average=200,trend=42)))
        for raw in [b'{',collector.encode(dict(direct(NOW),provider=12)),
                    collector.encode(dict(direct(NOW),prices=4)),collector.encode(direct(str(NOW)))]:
            self.path.write_bytes(raw)
            c = collector.Collector(self.state)
            self.assertTrue(c.singles[KEY]['low'])
            self.assertNotIn(KEY,c.references)
            self.assertEqual(c.cached(self.path)['low'],c.singles[KEY]['low'])
        diagnostic = list(self.state.glob('*.bad-*'))
        self.assertTrue(diagnostic)
        collector.Collector(self.state)
        self.assertCountEqual(diagnostic,self.state.glob('*.bad-*'))

    def test_future_file_cannot_stop_official_refresh(self):
        self.path.write_bytes(collector.encode(direct(NOW+172800)))
        c = collector.Collector(self.state)
        with patch.object(c.feed,'listing',return_value=dict(low=77500,count=2)) as read, \
             patch.object(c.feed,'publicity_count',return_value=0):
            self.assertEqual(c.fetch(KEY,False,True)['quote']['low'],77500)
        read.assert_called_once()


class Desktop(LedgerCase):
    def setUp(self):
        super().setUp()
        self.clock = self.enterContext(patch('time.time',return_value=NOW))
        self.m = Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)

    def test_late_catalog_without_watch_or_repeat_writes(self):
        m = self.m
        key,name = 'bundle_99887766','迟到目录样例'
        m.relay = Mock()
        ref = dict(referenceTime=NOW,referencePages=1,referenceComplete=True,referenceDays=3,average=63000,samples=5)
        def call(op,**kw):
            if op!='market':
                raise OSError()
            return dict(board=dict(started=NOW-60,rows={name:dict(low=72000,count=4)}),
                        status='已更新',references={key:ref},singles={key:direct(NOW,71000,4)})
        m.relay.call.side_effect = call
        m.remote_basic(str,False)
        m.relay.exterior.return_value = {key:dict(key=key,name=name,kind='bundle',icon=None,aliases=[])}
        m.sync(str)
        m.remote_basic(str,False)
        row = m.view('detail',key)['rows'][0]
        self.assertEqual((row['average'],row['currentLow']),(63000,71000))
        before = m.conn.total_changes
        m.remote_basic(str,False)
        self.assertEqual(before,m.conn.total_changes)

    def test_independent_expiry_and_delayed_direct(self):
        m = self.m
        m.store({KEY:direct(NOW+172800)})
        m.store({KEY:dict(direct(NOW-3500,77500,2),noticeTime=NOW-7000,noticeCount=55)})
        m.apply_snapshot({NAME:dict(low=77500,count=2)},NOW-1200)
        def view():
            return m.view('detail',KEY)['rows'][0]
        self.assertEqual(view()['checkState'],'已核验')
        rev = m.status()['expiryRevision']
        self.clock.return_value += 250
        self.assertGreater(m.status()['expiryRevision'],rev)
        m.store({KEY:direct(NOW-8000)})
        row = view()
        self.assertEqual((row['checkState'],row['currentLow'],row['verifiedTime']),('参考快照',77500,NOW-3500))
        self.assertEqual((row['noticeCount'],row['lastNoticeCount']),(None,55))
        self.clock.return_value += 7200
        self.assertIsNone(view()['currentLow'])

    def test_conflict_and_relisting(self):
        m = self.m
        self.buy(self.a,10,750,name=NAME)
        m.change(dict(action='favorite',key=KEY,enabled=True))
        m.change(dict(action='add',key=KEY,field='low',compare='lt',threshold=780))
        m.store({KEY:direct(NOW-1200,79900,1)})
        m.apply_snapshot({NAME:dict(low=75000,count=2)},NOW-600)
        self.assertIsNone(m.view('holdings')['totals']['low']['value'])
        self.assertIsNone(m.view('watch')['rows'][0]['currentLow'])
        self.assertEqual(m.status()['unread'],0)
        for offset,price,count,events in [(-500,77500,1,1),(-400,None,0,1),(-300,75000,2,2)]:
            m.store({KEY:direct(NOW+offset,price,count)})
            self.assertEqual(m.status()['unread'],events)
        again = Market(db.BASE_DIR)
        self.addCleanup(again.conn.close)
        again.store({KEY:direct(NOW-300,75000,2)})
        self.assertEqual(again.status()['unread'],2)
