"""N13–N18。隔离账本、真实样本和模拟外部时间。"""
from contextlib import closing
from pathlib import Path
import json, sqlite3, time
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from unittest import TestCase

import collector, daily_market, market, db
from gateway import Gateway
from quotes import merge, snapshot_quote, check_state
from sources import PublicFeed, Unavailable
from test_entries import LedgerCase

KEY = 'bundle_91171'
NAME = '雪缕含星礼盒'
PRODUCT = dict(name=NAME, referenceName=NAME)
def direct(t, price=79900, count=398):
    return dict(provider='万宝楼',quoted=t,low=price,count=count)
def snap(t, price=77500, upstream=None):
    rows = {NAME:dict(low=price,count=420)} if price else {}
    return snapshot_quote(PRODUCT,dict(started=t,finished=t+20,upstreamTime=upstream,rows=rows))

class Evidence(TestCase):
    def test_clocks_unknown_out_of_order_and_missing(self):
        now = int(time.time())
        d = direct(now)
        for t,up in [(now,None),(now+60,now-1),(now+65,now+9999),(now+70,None)]:
            for a,b in [(d,snap(t,upstream=up)),(snap(t,upstream=up),d)]:
                q = merge(a,b)
                self.assertEqual((q['low'],q['count'],q['quoted']),(79900,398,now))
                self.assertNotEqual(q['snapshot'].get('upstream'),now+9999)
        same = merge(d,snapshot_quote(PRODUCT,dict(started=now+120,rows={NAME:dict(low=79900,count=398)})))
        self.assertEqual(check_state(same,now+150),'已核验')
        self.assertEqual(check_state(same,now+3700),'核验过期')
        self.assertEqual(check_state(merge(d,snap(now+10)),now+15),'待核验')
        self.assertEqual(merge(d,snap(now+30,None))['count'],398)
        removed = merge(d,direct(now+40,None,0))
        self.assertIsNone(merge(removed,snap(now+50))['low'])
        self.assertEqual(merge(removed,snap(now+50))['count'],0)

    def test_official_first_page_validation(self):
        rows=[dict(state=5,info=NAME,single_unit_size=1,remain_unit_count=1,
                   single_unit_price=p,consignment_id=i) for i,p in enumerate((2000,1900))]
        feed=PublicFeed()
        for bad in (rows,[dict(rows[0],goods_type=1)], [dict(rows[0],state=3)]):
            with patch.object(feed,'read',return_value=dict(total_page=1,total_record=len(bad),list=bad)),self.assertRaises(Unavailable):
                feed.listing(NAME,details=False)

    def test_metadata_survives_restart_and_never_blanks_a_day(self):
        with TemporaryDirectory() as td:
            t=int(time.time())//86400*86400+3600
            day=daily_market.beijing_day(t)
            a=daily_market.Archive(Path(td),day)
            b=dict(started=t,rows={NAME:dict(low=79900,count=398)})
            a.record(b,day)
            old=a.read([day],day)[str(day)]
            a.record(b,day,single=True)
            a.record(dict(started=t+10,rows={NAME:dict(low=77500,count=420)}),day)
            new=daily_market.Archive(Path(td),day).read([day],day)[str(day)]
            self.assertEqual(old['version'],new['version'])
            self.assertNotEqual(old['sourceVersion'],new['sourceVersion'])
            self.assertEqual(new['sources'][NAME],'wbl')
            self.assertEqual(a.read([day+1],day+1),{})

class Trust(LedgerCase):
    def setUp(self):
        super().setUp()
        self.m=market.Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)
        self.t=int(time.time())-50
        self.m.change(dict(action='favorite',key=KEY,enabled=True))

    def rule(self,cmp='lt'):
        self.m.change(dict(action='add',key=KEY,field='low',compare=cmp,threshold=780))

    def test_verified_crossing_only(self):
        m,t=self.m,self.t
        self.rule()
        m.apply_snapshot({NAME:dict(low=77500,count=420)},t)
        self.assertEqual(m.status()['unread'],0)
        for delta,price,n in [(1,79900,0),(2,78000,0),(3,77500,1),(4,77500,1),(2,79900,1),(5,79900,1),(6,77500,2)]:
            m.store({KEY:direct(t+delta,price)})
            self.assertEqual(m.status()['unread'],n)
        with closing(market.Market(db.BASE_DIR).conn) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM events').fetchone()[0],2)
        self.rule('gt')
        m.change(dict(action='enable',key=KEY,id=2,enabled=False))
        m.store({KEY:direct(t+7,81000)})
        self.assertEqual(m.status()['unread'],2)
        m.change(dict(action='enable',key=KEY,id=2,enabled=True))
        self.assertEqual(m.status()['unread'],3)
        m.change(dict(action='remove',key=KEY,id=2))
        m.store({KEY:direct(t+8,82000)})
        self.assertEqual(m.status()['unread'],3)

    def test_metadata_only_sync_and_unknown_legacy(self):
        now = int(time.time())
        day = daily_market.beijing_day(now)
        a = daily_market.Archive(Path(db.BASE_DIR),day)
        b = dict(started=now,rows={NAME:dict(low=79900,count=398)})
        a.record(b,day)
        m = self.m
        m.relay = Mock()
        m.relay.call.side_effect = lambda op,days:a.read(days,day)
        for single,source in ((False,'aijx3'),(True,'wbl')):
            a.record(b,day,single=single)
            self.assertEqual(m.sync_days(a.versions(day),lambda s:None,sources=a.source_versions(day)),1)
            self.assertEqual(m.listing_trend(m.products[KEY],{})[-1]['origin'],source)
            self.assertEqual(m.sync_days(a.versions(day),lambda s:None,sources=a.source_versions(day)),0)
        with m.conn:
            m.conn.execute('DELETE FROM market_day_sources')
        self.assertEqual(m.listing_trend(m.products[KEY],{})[-1]['origin'],'unknown')

    def test_verification_does_not_send_private_fields_or_retain_old_rules(self):
        m,t=self.m,self.t
        m.relay = Mock()
        m.apply_snapshot({NAME:dict(low=77500,count=420)},t)
        self.rule()
        def serve(op,keys,timeout):
            self.assertEqual((op,keys),('verify',[KEY]))
            m.change(dict(action='remove',id=1,key=KEY))
            self.rule('gt')
            return {KEY:dict(quote=direct(t+5,77500),state='complete')}
        m.relay.call.side_effect = serve
        m.verify_batch()
        self.assertEqual(m.status()['unread'],0)
        m.apply_snapshot({NAME:dict(low=89000,count=420)},t+20)
        m.relay.call.side_effect = OSError('offline')
        m.verify_batch()
        self.assertIn(KEY,m.verify_queue)
        self.assertEqual(m.status()['unread'],0)
        m.relay.call.side_effect = lambda *a,**kw:{KEY:dict(quote=direct(t+10,81000),state='complete')}
        with patch('market.stamp',return_value=t+120):
            m.verify_batch()
        self.assertEqual(m.status()['unread'],0)
        m.store({KEY:direct(t+30,81000)})
        self.assertEqual(m.status()['unread'],1)

    def test_queue_limits_rotation_and_shared_key(self):
        from relay import request_body
        m=self.m
        c=collector.Collector(Path(db.BASE_DIR)/'queue')
        g=Gateway(c,workers=0)
        keys=list(c.products)[:500]
        for _ in range(10):
            self.assertEqual(g.query(dict(keys=[keys[0]]),'verify')[keys[0]]['state'],'queued')
        self.assertEqual(g.tasks.qsize(),1)
        states={}
        for i in range(0,500,8):
            states.update(g.query(dict(keys=keys[i:i+8]),'verify'))
        self.assertEqual(g.tasks.qsize(),32)
        self.assertEqual(sum(r['state']=='deferred' for r in states.values()),468)
        m.relay=Mock()
        for k in keys:m.queue_check(k,{})
        seen=set()
        def process(op,keys,timeout):
            self.assertLessEqual(len(keys),8)
            self.assertEqual(set(json.loads(request_body(op,dict(keys=keys)))),{'op','keys'})
            seen.update(keys)
            return {k:dict(state='deferred') for k in keys}
        m.relay.call.side_effect=process
        for n in range(64):m.verify_batch()
        self.assertEqual(len(seen),500)

    def test_w_sample_evidence_eligibility(self):
        m,t=self.m,self.t
        m.change(dict(action='add',key=KEY,field='average',compare='gt',threshold=10))
        for n,q in enumerate([dict(samples=0,average=None),dict(samples=2,average=2500,referenceLimited=True),
                              dict(samples=2,average=2500,referenceLimited=False)]):
            m.store({KEY:dict(q,referenceTime=t+n)})
            self.assertEqual(m.status()['unread'],int(n==2))
        self.assertEqual(m.quotes()[KEY]['average'],2500)

    def test_supplied_stagnant_snapshot_and_next_day(self):
        c=collector
        m=self.m
        rows=c.read(c.ROOT/'catalog/preview.json')['rows']
        detail=c.read(c.ROOT/'catalog/trends.json')[KEY]
        self.assertEqual((len(rows),sum(r['count'] for r in rows.values())),(3778,82846))
        t=detail['quoted']
        with patch('collector.now',return_value=t) as sc,patch('market.stamp',return_value=t) as cc:
            state=Path(db.BASE_DIR)/'service'
            server=c.Collector(state)
            c.publish(state/(KEY+'.json'),c.encode(detail))
            server.record_single(KEY,detail)
            m.store({KEY:detail})
            self.rule()
            sc.return_value=cc.return_value=t+3600
            with patch.object(server.feed,'market',return_value=rows):
                server.collect('market')
            for service in (server,c.Collector(state)):
                api=Gateway(service,workers=0)
                m.relay=Mock()
                m.relay.call.side_effect=lambda op,**kw:api.query(kw,op)
                m.remote_basic(lambda _:None,False)
                q=m.quotes()[KEY]
                self.assertEqual((q['low'],q['count'],len(q['prices']),m.status()['unread']),(79900,398,398,0))
                self.assertEqual(api.query(dict(keys=[KEY]),'focus')[KEY]['quote']['low'],79900)
                self.assertEqual(api.query({},'market')['board']['rows'][NAME]['low'],79900)
                day=service.market_day()
                self.assertEqual(service.archive.read([day],day)[str(day)]['rows'][NAME][0],79900)
            sc.return_value=cc.return_value=t+86400
            m.store({KEY:direct(t+86400)})
            self.assertEqual(m.view('watch')['rows'][0]['dailyChange'],0)
            m.store({KEY:direct(t+86401,77500)})
            self.assertEqual(m.status()['unread'],1)
