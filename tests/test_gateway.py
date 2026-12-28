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
