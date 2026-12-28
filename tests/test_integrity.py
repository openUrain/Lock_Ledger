"""模拟上游分页、时间，检查从采集到桌面显示的公开结果。"""
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory

from sources import PublicFeed, Unavailable, CHINA
from collector import Collector
from gateway import Gateway
from market import Market
from relay import Relay
from test_entries import LedgerCase
import db
import daily_market

KEY = 'bundle_91171'
NAME = '雪缕含星礼盒'
NOW = 1798430400


def quiet(*args):
    pass


class Coverage(TestCase):
    def test_root_loss_is_rejected_in_both_boards(self):
        def split(url, p, **kwargs):
            total = 100 if 'priceMax' in p else (0 if p['priceMin'] else 2100)
            rows = [dict(recordId=i+1, tradeStatus=p['tradeStatus'], wgName=NAME, priceNum=80)
                    for i in range(min(total,100))]
            return dict(current=1,total=total,pages=(total+99)//100,records=rows)
        feed = PublicFeed()
        with patch.object(feed,'read',side_effect=split):
            for pub in (True,False):
                with self.assertRaises(Unavailable):
                    feed.market(quiet,publicity=pub)

    def test_history_hole_overlap_and_unidentified_records(self):
        feed = PublicFeed()
        time = (datetime.now(CHINA)-timedelta(days=1)).isoformat()
        row = dict(tradeTime=time,goodsName=NAME,price=80,sourceType='W')
        first = [dict(row,recordId=i) for i in range(1,101)]
        def page(n,rows,total=201):
            return dict(current=n,records=rows,total=total,pages=(total+99)//100)
        for pages in ([page(1,first),page(2,[]),page(3,[row])],
                      [page(1,first),page(3,first)], [page(1,first,101),page(2,[],101)]):
            with patch.object(feed,'read',side_effect=pages), self.assertRaises(Unavailable):
                feed.reference(NAME)
        repeated = page(2,first,200)
        with patch.object(feed,'read',side_effect=[page(1,first,200),repeated,repeated]), self.assertRaises(Unavailable):
            feed.reference(NAME)
        more = [first[-1],dict(row,recordId=101),row,row,dict(row,sourceType='N')]
        with patch.object(feed,'read',side_effect=[page(1,first,105),page(2,more,105)]):
            self.assertEqual(feed.reference(NAME)['samples'],103)

    def test_collapse_needs_independent_evidence(self):
        feed = PublicFeed()
        products = [dict(name=n,referenceName=n) for n in (NAME,'念头通达礼盒')]
        def page(n):
            return dict(current=1,total=n,records=[dict(tradeStatus=5,priceNum=200)]*n)
        for count,expected in [(1,False),(0,True)]:
            with patch.object(feed,'read',side_effect=[page(1),page(1),page(0)]), patch.object(
                    feed,'listing',return_value=dict(count=count)):
                self.assertEqual(feed.confirm_collapse(False,dict(root=1),products),expected)

    def test_daily_reconciliation_finds_second_item(self):
        feed = PublicFeed()
        def product(n):
            return dict(key='hair_'+str(n),wbl_tradable=True,name=str(n),icon_id=604,aliases=[])
        with patch.object(feed,'read',side_effect=[dict(total=2,list=[product(3)],nextCursor=1),
                                                    dict(total=2,list=[product(2)])]):
            found = feed.exterior(quiet,{'hair_3','hair_1'},reconcile=True)
        self.assertIn('hair_2',found)

class Desktop(LedgerCase):
    def setUp(self):
        super().setUp()
        self.m = Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)

    def test_canonical_holdings_and_ambiguous_alias(self):
        m = self.m
        for name in ('凤舆龙驾·皇华','凤舆龙驾·皇华·衣','黄登基','凤舆龙驾皇华'):
            self.buy(self.a,name=name)
        import time
        m.apply_snapshot({'凤舆龙驾·皇华':dict(low=9000,count=2)},int(time.time()))
        view = m.view('holdings')
        self.assertEqual(view['totals']['low']['covered'],4)
        self.assertEqual([r['key'] for r in view['rows']],['part_7228'])
        self.assertEqual(m.resolve('红葵衣')['key'],'part_13777')
        self.assertNotEqual(m.resolve('蓝琵琶衣')['key'],m.resolve('红琵琶衣')['key'])
        self.assertNotEqual(m.resolve('故梦长萦·双魂·礼盒')['key'],m.resolve('故梦长萦·双魂礼盒')['key'])
        self.assertIsNone(m.resolve('故梦长萦双魂礼盒'))
        self.assertIsNone(m.resolve('归梦长'))
        self.assertIsNone(m.resolve('故梦长萦'))

    def test_promote_with_existing_rules_and_restart(self):
        m = self.m
        name = '迁移·新商品'
        m.apply_snapshot({name:dict(low=12000,count=8)},NOW)
        old = m.resolve(name)['key']
        new = 'bundle_999991'
        m.change(dict(action='favorite',key=old,enabled=True))
        m.change(dict(action='add',key=old,field='low',compare='lt',threshold=10))
        update = {new:dict(key=new,name=name,kind='bundle',icon=604,aliases=['新商品别称'])}
        with patch.object(m.feed,'exterior',return_value=update):
            m.sync(quiet)
            m.change(dict(action='add',key=new,field='average',compare='gt',threshold=20))
            m.sync(quiet)
        again = Market(db.BASE_DIR)
        self.addCleanup(again.conn.close)
        self.assertEqual(again.watch_keys(),[new])
        self.assertEqual(again.resolve('新商品别称')['key'],new)
        row = again.view('watch')['rows'][0]
        self.assertEqual((row['low'],len(row['rules'])),(12000,2))
        self.assertNotIn(old,again.products)

class Published(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = Collector(self.root)
        self.g = Gateway(self.c,workers=0)

    def test_published_only_replay_and_diagnostic_recovery(self):
        from collector import publish
        rows = self.c.boards['market']['rows'] | {NAME:dict(low=88800,count=125)}
        day = daily_market.beijing_day(NOW)
        def fail(path,data):
            if path.name=='market.json':
                raise OSError
            publish(path,data)
        with patch('collector.now',return_value=NOW), patch.object(self.c.feed,'market',return_value=rows):
            with patch('collector.publish',side_effect=fail):
                self.c.collect('market')
                self.assertEqual(self.c.archive.read([day],day),{})
            with patch.object(self.c.archive,'record',side_effect=OSError):
                self.c.collect('market')
            self.assertTrue(self.c.rounds['market'][-1]['accepted'])
            self.assertIn('待补',self.c.status['market'])
            restart = Collector(self.root)
            self.assertEqual(restart.archive.read([day],day)[str(day)]['rows'][NAME],[88800,125,NOW])
            self.assertEqual(restart.archive.versions(day),Collector(self.root).archive.versions(day))
            first = True
            def flaky(path,data):
                nonlocal first
                if first and path.name=='market.rounds.json':
                    first = False
                    raise OSError
                publish(path,data)
            waits = [False,False,KeyboardInterrupt]
            with patch('collector.publish',side_effect=flaky), patch.object(
                    self.c.wake['market'],'wait',side_effect=waits), self.assertRaises(KeyboardInterrupt):
                self.c.schedule('market')
            self.assertFalse(first)
            status = self.c.reply(dict(op='status'))
            self.assertTrue(status['diagnostics']['market.rounds.json']['recovered'])
            self.assertTrue(all(a['accepted'] for a in status['rounds']['market']))
            (self.root/'market.json').write_bytes(b'{')
            (self.root/'publicity.json').write_bytes(b'{}')
            (self.root/'catalog.json').write_bytes(b'[]')
            (self.root/'market.rounds.json').write_bytes(b'{')
            recovered = Collector(self.root)
            self.assertEqual(recovered.boards['market']['rows'][NAME],rows[NAME])
            self.assertIn('publicity.json',recovered.reply(dict(op='status'))['diagnostics'])
            self.assertTrue(recovered.products)

    def test_safe_publish_and_confirmed_change(self):
        for op in ('market','publicity'):
            previous = self.c.boards[op]
            item = dict(low=333,count=1) if op=='market' else 1
            with patch.object(self.c.feed,'market',return_value={'一卷明':item}), patch(
                    'collector.now',return_value=NOW):
                self.c.collect(op)
                self.assertEqual(self.c.boards[op],previous)
                with patch('collector.now',return_value=NOW+3600):
                    self.c.collect(op)
                    self.assertEqual(self.c.boards[op],previous)
                with patch('collector.now',return_value=NOW+7200), patch.object(
                        self.c.feed,'confirm_collapse',return_value=True):
                    self.c.collect(op)
                    self.assertTrue(self.c.rounds[op][-1]['confirmed'])
                    self.assertEqual(self.c.boards[op]['rows'],{'一卷明':item})

    def test_daily_and_other_client_use_newer_single(self):
        day = daily_market.beijing_day(NOW)
        self.c.archive.record(dict(started=NOW-60,rows={NAME:dict(low=77500,count=1)}),day)
        with patch('collector.now',return_value=NOW), patch.object(self.c.feed,'publicity_count',return_value=1), patch.object(
                self.c.feed,'listing',return_value=dict(low=79900,count=1,prices=[79900])):
            self.c.fetch(KEY,True,True)
            self.c.archive.record(dict(started=NOW,rows={NAME:dict(low=77500,count=1)}),day)
            for service in (self.c,Collector(self.root)):
                api = Gateway(service,workers=0)
                self.assertEqual(api.query({},'market')['singles'][KEY]['low'],79900)
                self.assertEqual(api.query({'days':[day]},'daily')[str(day)]['rows'][NAME],[79900,1,NOW])

    def test_newer_board_requires_fresh_details_within_hour(self):
        import time
        now = int(time.time())
        self.c.singles[KEY] = dict(quoted=now-1800,listingTime=now-1800,count=1,low=77500,prices=[77500])
        self.c.boards['market'] = dict(started=now-900,finished=now,rows={NAME:dict(low=79900,count=2)})
        for _ in range(2):
            row = self.g.query(dict(keys=[KEY]),'detail')[KEY]
            self.assertTrue(row['pending'])
            self.assertEqual(row['quote']['low'],77500)
            self.assertEqual(row['quote']['snapshot']['low'],79900)
            self.assertEqual(row['quote']['listingTime'],now-1800)
        self.assertEqual(self.g.tasks.qsize(),1)

    def test_returning_key_reuses_current_file_after_absent_restart(self):
        name = '临时上架·回归'
        rows = self.c.boards['market']['rows'] | {name:dict(low=2100,count=2)}
        self.c.boards['market']['rows'] = rows
        self.c.reindex()
        old = next(k for k,p in self.c.products.items() if p['name']==name)
        with patch.object(self.c.feed,'reference',return_value=dict(samples=0,average=None)):
            original = self.c.history(old,False)['quote']
        again = Collector(self.root)
        self.assertNotIn(old,again.products)
        again.boards['market']['rows'] = rows
        again.reindex()
        with patch.object(again.feed,'reference',side_effect=AssertionError) as upstream:
            self.assertEqual(again.history(old,False)['quote'],original)
            upstream.assert_not_called()
        self.assertEqual(Gateway(again,workers=0).query(dict(keys=[old]),'focus')[old]['state'],'empty')

    def test_promoted_reference_survives_restart_and_only_live_keys_count(self):
        c = self.c
        name, new = '初次挂牌·礼盒', 'bundle_999991'
        rows = c.boards['market']['rows']
        c.boards['market']['rows'] = rows | {name:dict(low=2100,count=2)}
        c.reindex()
        key = next(k for k,p in c.products.items() if p['name']==name)
        with patch.object(c.feed,'reference',return_value=dict(samples=1,average=2100,trend=[2100])):
            original = c.history(key,False)['quote']
        c.boards['market']['rows'] = rows
        c.reindex()
        self.assertNotIn(key,self.g.summary()['references'])
        self.assertEqual(self.g.summary()['coverage']['current'],0)
        c.boards['market']['rows'] = rows | {name:dict(low=2100,count=2)}
        c.reindex()
        item = dict(name=name,key=new,kind='bundle',icon=604,aliases=[])
        with patch.object(c.feed,'exterior',return_value={new:item}):
            c.collect('catalog')
        for service in (c,Collector(self.root)):
            api = Gateway(service,workers=0)
            self.assertNotIn(key,api.summary()['references'])
            for request in (key,new):
                res = api.query(dict(keys=[request]),'history')[request]
                self.assertEqual((res['canonical'],res['state'],res['quote']),(new,'complete',original))
            with patch.object(service.feed,'reference',side_effect=AssertionError) as upstream:
                self.assertEqual(service.history(new,False)['quote'],original)
                upstream.assert_not_called()

    def test_expired_key_isolated_and_queue_has_real_history_states(self):
        invalid = 'listed_'+'a'*24
        valid = list(self.c.products)[:40]
        rows = {}
        for i in range(0,len(valid),8):
            rows.update(self.g.query(dict(keys=valid[i:i+8]),'focus'))
        self.assertEqual(sum(r['state']=='queued' for r in rows.values()),32)
        self.assertEqual(sum(r['state']=='deferred' for r in rows.values()),8)
        results = self.g.query(dict(keys=[invalid,valid[0]]),'focus')
        self.assertEqual(results[invalid]['state'],'invalid')
        self.assertTrue(results[valid[0]]['pending'])

class Sync(LedgerCase):
    def setUp(self):
        super().setUp()
        self.m = Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)
        clock = patch('market.stamp',return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def test_collapse_and_confirmed_removal_drop_old_offers(self):
        m = self.m
        rows = {str(i):dict(low=300,count=1) for i in range(80)}
        m.apply_snapshot(rows|{NAME:dict(low=77500,count=2)},NOW-100)
        m.store({KEY:dict(quoted=NOW-90,listingTime=NOW-90,low=79900,count=2,prices=[79900,80000])})
        with self.assertRaises(Unavailable):
            m.apply_snapshot({'一卷明':dict(low=300,count=1)},NOW)
        self.assertEqual(m.quotes()[KEY]['low'],79900)
        m.apply_snapshot(rows,NOW)
        # N13 补充口径要求先由官方确认第三方全表的缺项。
        self.assertEqual(m.quotes()[KEY]['count'],2)
        m.store({KEY:dict(provider='万宝楼',quoted=NOW+1,count=0,low=None)})
        q = m.quotes()[KEY]
        self.assertEqual((q['count'],q['low'],q.get('prices',[])),(0,None,[]))
        self.assertEqual(q['listingTime'],NOW-90)

    def test_beijing_rollover_old_reference_never_alerts_or_values(self):
        self.buy(self.a,name=NAME)
        m = self.m
        m.change(dict(action='favorite',key=KEY,enabled=True))
        m.change(dict(action='add',key=KEY,field='average',compare='lt',threshold=200))
        midnight = daily_market.beijing_day(NOW)*86400-28800
        m.store({KEY:dict(average=12300,referenceTime=midnight-1,samples=1,
                          referenceDays=1,referencePages=1,referenceComplete=True)})
        self.assertEqual(m.status()['unread'],0)
        with patch('market.stamp',return_value=midnight+599):
            self.assertEqual(m.view('holdings')['totals']['average']['covered'],1)
        with patch('market.stamp',return_value=midnight+600):
            self.assertEqual(m.view('holdings')['totals']['average']['covered'],0)
            self.assertTrue(m.view('watch')['rows'][0]['staleReference'])

    def test_changed_day_retries_after_other_thirteen_and_market_failure(self):
        m = self.m
        m.relay = Relay()
        day = daily_market.beijing_day(NOW)
        archive = daily_market.Archive(Path(db.BASE_DIR),day)
        for i in range(14):
            archive.record(dict(started=NOW-i*86400,rows={NAME:dict(low=10000,count=1)}),day)
        calls = []
        def serve(body,timeout):
            req = json.loads(body)
            if req['op']=='market':
                raise OSError
            if req['op']=='publicity':
                return dict(status='已更新',board=dict(started=NOW,finished=NOW,rows={NAME:1}))
            if req['op']=='daily':
                calls.append(req['days'])
                if len(calls)==1:
                    archive.record(dict(started=NOW+1,rows={NAME:dict(low=10100,count=1)}),day)
                return archive.read(req['days'],day)
            return dict(dailyVersions=archive.versions(day),references={KEY:dict(referenceTime=NOW,samples=2,average=10000)})
        with patch.object(m.relay,'_post',side_effect=serve):
            info = m.remote_basic(quiet,False)
        self.assertEqual(m.status()['historyDays'],14)
        self.assertEqual([len(b) for b in calls],[7,7,1])
        self.assertEqual(calls[-1],[day])
        self.assertEqual(m.quotes()[KEY]['average'],10000)
        self.assertIn('在售',info['noticeError'])

    def test_newer_board_invalidates_recent_full_details(self):
        m = self.m
        m.relay = Relay()
        m.store({KEY:dict(quoted=NOW-1800,listingTime=NOW-1800,low=77500,count=1,prices=[77500],
                          referenceTime=NOW-1800,samples=1,average=75800,trend=[])})
        with m.conn as conn:
            conn.execute("INSERT INTO jobs(id,attempt,success,info) VALUES(?,?,?,?)",
                         ('detail:'+KEY,NOW-1800,NOW-1800,'{}'))
        with patch('market.threading.Thread') as worker:
            self.assertFalse(m.start_job('detail',KEY)['started'])
            m.apply_snapshot({NAME:dict(low=79900,count=2)},NOW-900)
            self.assertTrue(m.start_job('detail',KEY)['started'])
            self.assertFalse(m.start_job('detail',KEY)['started'])
            worker.return_value.start.assert_called_once()

    def test_slow_hot_item_and_cache_do_not_end_wait_early(self):
        m = self.m
        m.relay = Relay()
        class Clock:
            t = 0
            def monotonic(self):return self.t
            def sleep(self,n):
                self.t += n
                return False
        for old in (True,False):
            clock = Clock()
            def fetch(body,timeout):
                req = json.loads(body)
                if req['op']=='history':
                    return {KEY:dict(quote=dict(average=None,samples=0,referenceTime=NOW),failed=[])}
                if clock.t<33:
                    if not old:return None
                    return {KEY:dict(quote=dict(quoted=NOW-5000,count=1,low=1),failed=[],pending=True)}
                return {KEY:dict(quote=dict(quoted=NOW,listingTime=NOW,prices=[79900]*420,count=420,
                                         low=79900),failed=[],pending=False)}
            with patch('relay.time',clock),patch('market.time',clock),patch.object(
                    m.relay,'_post',side_effect=fetch),patch.object(m.relay.stopped,'wait',clock.sleep),patch.object(
                    m.stop,'wait',clock.sleep):
                info = m.remote_detail(KEY,quiet,True)
                self.assertNotIn('noticeError',info)
                self.assertLessEqual(33,clock.t)
                self.assertLess(clock.t,180)
                self.assertEqual(len(m.view('detail',KEY)['rows'][0]['prices']),420)

    def test_five_day_cache_with_failed_sources_does_not_advance_success(self):
        m = self.m
        m.relay = Relay()
        old = NOW-5*86400
        def serve(body,timeout):
            if json.loads(body)['op']=='history':
                return {KEY:dict(quote=dict(referenceTime=old,average=12300,samples=1),failed=['参考价'],state='failed')}
            return {KEY:dict(quote=dict(low=33300,count=1,quoted=old,noticeCount=2,noticeTime=old,
                             listingTime=old,prices=[33300]),failed=['公示','在售明细'],state='failed')}
        job = 'detail:'+KEY
        with m.conn:
            m.conn.execute("INSERT INTO jobs(id,attempt,success) VALUES(?,?,?)",(job,NOW,old))
        with patch.object(m.relay,'_post',side_effect=serve):
            m.run('detail',KEY,job,True)
        state = m.status(KEY)['jobs'][job]
        self.assertEqual(state['success'],old)
        self.assertIn('公示',state['error'])
        self.assertEqual(m.quotes()[KEY]['quoted'],old)

    def test_rotation_and_legacy_batch_rejection(self):
        m = self.m
        m.relay = Relay()
        keys = list(m.products)[:500]
        invalid = 'listed_'+'0'*24
        accepted = set()
        def serve(body,timeout):
            requested = json.loads(body)['keys']
            self.assertLessEqual(len(requested),8)
            if invalid in requested:raise Unavailable('HTTP 400')
            accepted.update(requested)
            return {k:dict(quote={},failed=[],state='failed' if k==keys[0] else 'queued') for k in requested}
        with patch.object(m.relay,'_post',side_effect=serve):
            m.request_missing([invalid]+keys[:24],False,quiet)
            self.assertEqual(accepted,set(keys[:24]))
            accepted.clear()
            for i in range(5):
                with patch('market.stamp',return_value=NOW+(i+1)*300):
                    m.request_missing(keys,False,quiet)
            self.assertEqual(accepted,set(keys))

    def test_timestamp_independence_both_directions_after_restart(self):
        m = self.m
        m.relay = Relay()
        def serve(body,timeout):
            op = json.loads(body)['op']
            if op==bad or op=='summary':
                raise OSError
            value = 4 if op=='publicity' else dict(low=14000,count=2)
            return dict(status='已更新',board=dict(started=NOW,finished=NOW+100,rows={NAME:value}))
        m.apply_snapshot({NAME:dict(low=12000,count=1)},NOW-500)
        m.apply_snapshot({NAME:2},NOW-600,publicity=True)
        for bad in ('market','publicity'):
            with patch.object(m.relay,'_post',side_effect=serve):
                result = m.remote_basic(quiet,False)
            self.assertIn('未更新',result['noticeError'])
            self.assertEqual(result['publicityTime'],NOW)
            self.assertEqual(result['marketTime'],NOW-500 if bad=='market' else NOW)
            m = Market(db.BASE_DIR)
            m.relay = Relay()
            self.addCleanup(m.conn.close)
        self.assertEqual((m.quotes()[KEY]['low'],m.quotes()[KEY]['noticeCount']),(14000,4))

    def test_single_overlay_and_price_change_with_fee(self):
        self.buy(self.a,1,750,name=NAME)
        m = self.m
        def profit():
            q = m.view('holdings')['totals']['low']
            return q['value']-q['cost']
        board = {NAME:dict(low=77500,count=420)}
        m.apply_snapshot(board,NOW-100)
        self.assertEqual(profit(),-1375)
        m.apply_snapshot(board,NOW-80,singles={KEY:dict(low=79900,count=398,quoted=NOW-10,provider='万宝楼')})
        m.apply_snapshot(board,NOW-10)
        self.assertEqual(profit(),905)
        self.assertEqual(m.view('detail',KEY)['rows'][0]['low'],79900)
        m.relay = Relay()
        day = daily_market.beijing_day(NOW)-1
        rows = {NAME:[79900,398,NOW-86400]}
        version = daily_market.encode_day(day,rows)[1]
        with patch.object(m.relay,'_post',return_value={str(day):dict(rows=rows,version=version)}):
            m.sync_days({str(day):version},quiet)
        self.assertEqual(m.view('holdings')['rows'][0]['dailyChange'],0)
        self.assertIsNone(m.view('holdings')['rows'][0]['weeklyChange'])
