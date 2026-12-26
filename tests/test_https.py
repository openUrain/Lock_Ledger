from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from market import Market
from relay import Relay, request_body
from sources import Unavailable


class HttpsTests(TestCase):
    def test_merge_cancel_and_timeout(self):
        r = Relay()
        started = threading.Event()
        ready = threading.Event()
        def read(body, timeout):
            started.set()
            ready.wait(2)
            raise TimeoutError()
        with patch.object(r,'_post',side_effect=read) as post, ThreadPoolExecutor(2) as pool:
            first = pool.submit(r.call,'market')
            self.assertTrue(started.wait(1))
            original = next(iter(r.pending.values()))
            waited = threading.Event()
            get = original.result
            def wait(timeout):
                waited.set()
                return get(timeout)
            with patch.object(original,'result',side_effect=wait):
                second = pool.submit(r.call,'market')
                self.assertTrue(waited.wait(1))
                ready.set()
                for job in (first,second):
                    with self.assertRaises(Unavailable):
                        job.result(timeout=2)
                self.assertEqual(post.call_count,1)
        r.close()
        with self.assertRaises(Unavailable):
            r.call('market')

    def test_outbound_allowlist(self):
        with self.assertRaises(ValueError):
            request_body('history',dict(keys=['未匹配商品']))
        with self.assertRaises(ValueError):
            request_body('market',dict(account='private'))
        with self.assertRaises(ValueError):
            request_body('icon',dict(number=True))
        self.assertEqual(json.loads(request_body('history',dict(keys=['bundle_91171']))),
                         dict(op='history',keys=['bundle_91171']))

    def test_offline_keeps_estimate_then_resumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            k='bundle_91171'
            m = Market(Path(tmp))
            m.store({k:dict(average=200, samples=2, referenceTime=100, trend=[{}])})
            m.conn.close()
            m = Market(Path(tmp))
            m.relay = Relay()
            try:
                with patch('insights.positions',return_value=[]), patch.object(m.relay,'_post',side_effect=OSError):
                    with self.assertRaises(Unavailable):
                        m.remote_basic(lambda s:None,False)
                self.assertEqual(m.quotes()[k]['average'],200)
                self.assertEqual(m.quotes()[k]['referenceTime'],100)
                def snapshot(body,timeout):
                    market = json.loads(body)['op']=='market'
                    return dict(status='已更新',board=dict(started=121,finished=130,
                        rows={'雪缕含星礼盒':dict(low=320,count=3) if market else 4}),
                        references={k:dict(referenceTime=120,average=300,samples=2)})
                with patch('insights.positions',return_value=[]), patch.object(m.relay,'_post',side_effect=snapshot):
                    m.remote_basic(lambda s:None,False)
                quote=m.quotes()[k]
                self.assertEqual((quote['average'],quote['noticeCount'],quote['count']),(300,4,3))
                self.assertNotIn('trend',quote)
            finally:
                m.conn.close()
