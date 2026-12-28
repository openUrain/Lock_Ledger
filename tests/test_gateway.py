from io import BytesIO
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from collector import Collector
from gateway import Gateway
from sources import Unavailable


class SharedApiTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = Collector(Path(tmp.name))
        self.api = Gateway(self.c, workers=0)
        self.key = 'bundle_91171'

    def query(self, req, path='/api/v1/query', method='POST'):
        body = json.dumps(req).encode()
        env = dict(REQUEST_METHOD=method, PATH_INFO=path, CONTENT_LENGTH=str(len(body)),
                   CONTENT_TYPE='application/json', REMOTE_ADDR='127.0.0.1')
        env['wsgi.input'] = BytesIO(body)
        status = []
        data, = self.api(env,lambda line,h:status.append(int(line.split()[0])))
        return status[0], json.loads(data)

    def test_public_boundary(self):
        self.assertEqual(self.query({},'/healthz','GET'), (200,{'ok':True}))
        for path in ('/api/accounts','/','/status'):
            self.assertEqual(self.query({},path,'GET')[0],404)
        for req in ({'op':'status'}, {'op':'market','memo':'test'}, {'op':'icon','number':True},
                    {'op':'icon','number':'file:///tmp'}, {'op':'detail','keys':['../../secret']},
                    {'op':'catalog','incremental':1}, {'op':'focus','keys':list(self.c.products)[:9]},
                    {'op':'history','keys':list(self.c.products)[:2]}, {'op':'focus','keys':[]},
                    {'op':'market','manual':'1'}, {'op':'buy'}, {'op':'a'*2100}):
            self.assertEqual(self.query(req),(400,{'ok':False}))
        self.assertIn(429,[self.query({},'/healthz','GET')[0] for _ in range(80)])

    def test_cache_does_not_wake_board_or_duplicate_a_request(self):
        for _ in range(2):
            self.assertEqual(self.query(dict(op='history',keys=[self.key]))[0],503)
            self.assertEqual(self.query(dict(op='market',manual=True))[0],200)
        self.assertEqual(self.api.tasks.qsize(),1)
        self.assertFalse(self.c.wake['market'].is_set())
        self.assertEqual(self.query(dict(op='catalog',incremental=True))[0],503)

    def test_focus_is_available_before_detail_and_day_rolls_during_first_scan(self):
        self.c.boards['market'] = dict(started=100,finished=123,rows={'雪缕含星礼盒':dict(low=321,count=6)})
        self.c.boards['publicity'] = dict(started=110,finished=125,rows={'雪缕含星礼盒':9})
        quote = self.query(dict(op='focus',keys=[self.key]))[1]['data'][self.key]['quote']
        self.assertEqual((quote['count'],quote['low'],quote['noticeCount']),(6,321,9))
        with patch.object(self.c,'reference_day',side_effect=[1,2]):
            self.assertIsNone(self.c.collect_history())

    def test_daily_resume_partial_failure_and_shared_estimate(self):
        self.c.products = {k:self.c.products[k] for k in ('bundle_91171','bundle_89629')}
        def reference(name):
            if name == '念头通达礼盒':
                raise Unavailable()
            return dict(average=1200, samples=1, high=1200, bottom=1200, trend=[])
        with patch.object(self.c.feed,'reference',side_effect=reference) as fetch:
            self.assertEqual(self.c.collect_history(),1)
            self.assertEqual(self.c.collect_history(),1)
            self.assertEqual(fetch.call_count,3)
            copy = Collector(self.c.state)
            self.assertTrue(copy.current_history(copy.references[self.key]))
            data = self.query(dict(op='market'))[1]['data']['references']
            self.assertEqual(data[self.key]['average'],1200)
            self.assertNotIn('trend',data[self.key])
            self.assertNotIn('bundle_89629',data)
            self.assertEqual(self.query(dict(op='history',keys=[self.key]))[0],200)
        with patch('collector.now',return_value=86400*4-8*3600+599):
            self.assertTrue(self.c.current_history({'referenceTime':86400*3}))
        with patch('collector.now',return_value=86400*4-8*3600+600):
            self.assertFalse(self.c.current_history({'referenceTime':86400*3}))

    def test_market_daily_archive_survives_restart_and_expires(self):
        day = 25000
        self.c.boards['market']['rows'] = {}  # 此用例从空档案开始，缩量保护另测
        def collect(offset, rows):
            with patch('collector.now',return_value=day*86400-28800+offset), patch.object(
                    self.c.feed,'market',return_value=rows):
                self.c.collect('market')
        collect(-90*86400,{'过期':dict(low=100,count=1)})
        collect(-89*86400,{'保留':dict(low=200,count=2)})
        collect(-1,{'甲':dict(low=1300,count=3),'乙':dict(low=800,count=2)})
        collect(0,{'甲':dict(low=1400,count=4),'乙':dict(low=900,count=1)})
        collect(1800,{'甲':dict(low=1650,count=5)})
        collect(900,{'甲':dict(low=500,count=9)})
        with patch('collector.now',return_value=day*86400):
            self.api = Gateway(Collector(self.c.state),workers=0)
            meta = self.query(dict(op='market'))[1]['data']['dailyVersions']
            self.assertEqual(set(meta), {str(day-89),str(day-1),str(day)})
            status, reply = self.query(dict(op='daily',days=[day,day-1]))
            self.assertEqual(status,200)
            today = reply['data'][str(day)]
            self.assertEqual(today['version'],meta[str(day)])
            self.assertEqual(today['rows']['甲'],[1650,5,day*86400-28800+1800])
            self.assertEqual(today['rows']['乙'],[900,1,day*86400-28800])
            self.assertEqual(reply['data'][str(day-1)]['rows']['乙'][0],800)
            for days in ([],[True],[day]*2,list(range(10)),[day+1],[day-90]):
                self.assertEqual(self.query(dict(op='daily',days=days))[0],400)
            self.assertEqual(self.query(dict(op='daily',days=[day],account='x'))[0],400)
            self.assertEqual(self.api.tasks.qsize(),0)

    def test_expired_key_returns_one_failure_and_blocks_paths(self):
        expired = 'listed_'+'b'*24
        status,data = self.query(dict(op='focus',keys=[expired,self.key]))
        self.assertEqual(status,200)
        self.assertEqual(data['data'][expired]['state'],'invalid')
        self.assertEqual(data['data'][self.key]['state'],'queued')
        for key in ['../bad','商品名称','listed_zzzz',5,True]:
            self.assertEqual(self.query(dict(op='focus',keys=[key]))[0],400)
        self.assertEqual(self.query(dict(op='summary',keys=[self.key]))[0],400)
        self.assertEqual(self.query(dict(op='summary'))[0],200)

    def test_worker_failure_and_fallback_summary_remain_distinct(self):
        import time
        from collector import encode,publish
        old = int(time.time())-5*86400
        q = dict(low=77500,count=1,prices=[77500],quoted=old,listingTime=old,noticeTime=old,noticeCount=3)
        publish(self.c.state/(self.key+'.json'),encode(q))
        self.api = Gateway(self.c,workers=1)
        req = dict(op='detail',keys=[self.key],manual=True)
        with patch.object(self.c.feed,'publicity_count',side_effect=Unavailable()),patch.object(
                self.c.feed,'listing',side_effect=[Unavailable(),dict(low=79900,count=2)]):
            first = self.query(req)[1]['data'][self.key]
            self.assertTrue(first['pending'])
            self.api.tasks.join()
            row = self.query(req)[1]['data'][self.key]
            self.assertEqual(row['failed'],['公示','在售明细'])
            self.assertEqual(row['quote']['low'],79900)
            self.assertEqual(row['quote']['listingTime'],old)
            self.assertNotIn('prices',row['quote'])
            self.assertEqual(row['quote']['noticeTime'],old)
            self.assertFalse(row['pending'])
            self.assertEqual(self.query(dict(op='summary'))[1]['data']['singles'][self.key]['low'],79900)
