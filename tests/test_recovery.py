"""只使用临时目录和模拟上游，覆盖已发布观测的恢复链路。"""
import json
from io import BytesIO
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import collector
import db
from daily_market import beijing_day
from gateway import Gateway
from market import Market
from sources import Unavailable, price_history
from test_entries import LedgerCase
from test_trust import KEY, NAME, direct

NOW = 1798430400


class Readiness(TestCase):
    def test_upgrade_and_slow_first_publication(self):
        from ops.readiness import baseline, observe
        with TemporaryDirectory() as folder:
            self.assertEqual(baseline(Path(folder),False),set())
            with self.assertRaises(RuntimeError):
                baseline(Path(folder),True)
        times = []
        def clock():
            return times[-1] if times else 0
        def sleep(seconds):
            times.append(clock()+seconds)
        def check():
            return dict(available=True,progress=clock(),published=clock()>=110,days={'1'} if clock()>=110 else set())
        self.assertTrue(observe(set(),check,clock,sleep))
        self.assertGreaterEqual(clock(),110)
        self.assertTrue(observe({'1'},check,clock,sleep))
        self.assertFalse(observe({'1','2'},check,clock,sleep))
        self.assertFalse(observe(set(),lambda:None,clock,sleep))
        stuck = dict(available=True,progress=1,published=False,days=set())
        self.assertFalse(observe(set(),lambda:stuck,clock,sleep))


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
        self.assertEqual(self.g.query(dict(keys=[KEY]),'verify')[KEY]['quote']['low'],77500)
        desktop = Market(self.state/'desktop')
        self.addCleanup(desktop.conn.close)
        desktop.relay = Mock()
        desktop.relay.call.side_effect = lambda op,**kw:self.g.query(kw,op)
        with patch('insights.positions',return_value=[]):
            desktop.remote_basic(str,False)
        self.assertEqual(desktop.view('detail',KEY)['rows'][0]['currentLow'],77500)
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

    def test_history_proof_and_failure_survive_restart(self):
        end = date(1970,1,1)+timedelta(days=beijing_day(NOW))
        q = price_history({end-timedelta(days=1):[72000]*2},end)
        q.update(referenceTime=NOW,referencePages=1,referenceTotal=2,referenceEvidence=[
            dict(raw=2,identified=2,added=2,samples=2,retries=0)])
        path = self.path.with_suffix('.history.json')
        path.write_bytes(collector.encode(q))
        c = collector.Collector(self.state)
        self.assertTrue(c.references[KEY]['referenceComplete'])
        q['referenceEvidence'][0]['added'] = 1
        path.write_bytes(collector.encode(q))
        c = collector.Collector(self.state)
        self.assertFalse(c.references[KEY]['referenceComplete'])
        other = 'bundle_89629'
        with patch.object(c.feed,'reference',side_effect=Unavailable):
            self.assertTrue(c.history(other,False)['failed'])
        summary = Gateway(collector.Collector(self.state),workers=0).summary()
        self.assertIn(other,summary['failedReferences'])
        coverage = summary['coverage']
        self.assertEqual(sum(coverage['categories'].values()),coverage['total'])
        self.assertEqual(coverage['eligible'],0)

    def test_idle_workers_refill_conflicts_without_crowding_out_rotation(self):
        c,g = self.c,self.g
        keys = list(c.products)[:34]
        offers = {}
        for i,k in enumerate(keys):
            if i<27:
                c.record_single(k,direct(NOW-7200,79900 if i<19 else 77500,1))
            elif i<33:
                c.record_single(k,direct(NOW-7200,None,0))
                continue
            offers[c.products[k]['referenceName']] = dict(low=77500,count=2)
        c.boards['market'] = dict(started=NOW-600,finished=NOW-300,rows=offers)
        g.sample_quotes(NOW-600)
        self.assertLessEqual(g.tasks.qsize(),4)
        class Done(BaseException):
            pass
        get = g.tasks.get
        def once():
            if g.tasks.empty():
                raise Done
            return get()
        failed = c.products[keys[0]]['name']
        def listing(name,details):
            self.assertFalse(details)
            if name==failed:
                raise Unavailable()
            return dict(low=77500,count=2)
        with patch.object(c.feed,'listing',side_effect=listing), \
             patch.object(c.feed,'publicity_count',side_effect=AssertionError) as notice, \
             patch.object(g.tasks,'get',side_effect=once), self.assertRaises(Done):
            g.work()
        notice.assert_not_called()
        self.assertEqual(g.counts['verifyFailed'],1)
        self.assertEqual(g.counts['verifyDone'],27)
        self.assertEqual(g.stats()['conflicts'],1)
        self.assertEqual(g.stats()['oldestConflict'],300)
        self.assertTrue(all(c.singles[k]['quoted']==NOW for k in keys[1:27]+keys[-1:]))
        self.assertTrue(all(c.singles[k]['count']==0 for k in keys[27:33]))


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
            m.store({KEY:dict(noticeTime=NOW+offset,noticeCount=10)})
            self.assertEqual(m.status()['unread'],events)
        again = Market(db.BASE_DIR)
        self.addCleanup(again.conn.close)
        again.store({KEY:direct(NOW-300,75000,2)})
        self.assertEqual(again.status()['unread'],2)

    def test_legacy_average_has_no_value_or_alert_until_rechecked(self):
        m = self.m
        self.buy(self.a,10,750,name=NAME)
        old = dict(referenceTime=NOW-50,samples=300,average=72000,referenceDays=4)
        m.store({KEY:old})
        m.change(dict(action='favorite',key=KEY,enabled=True))
        m.change(dict(action='add',key=KEY,field='average',compare='lt',threshold=730))
        self.assertIsNone(m.view('holdings')['totals']['average']['value'])
        self.assertEqual(m.status()['unread'],0)
        fresh = dict(old,referenceTime=NOW,referenceComplete=True,referencePages=3)
        for _ in range(2):
            m.store({KEY:fresh})
        self.assertEqual(m.view('holdings')['totals']['average']['value'],720000)
        self.assertEqual(m.status()['unread'],1)
