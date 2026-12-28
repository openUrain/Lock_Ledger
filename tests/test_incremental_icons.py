"""仅使用隔离目录与模拟魔盒分页。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from collector import Collector
from relay import Relay
from sources import PublicFeed, Unavailable


def page(total, keys, cursor=None):
    return dict(total=total, nextCursor=cursor, list=[
        dict(key=k, name=k, icon_id=100, aliases=[], wbl_tradable=True) for k in keys])


class IncrementalIcons(TestCase):
    def test_idle_only_reads_head_per_domain(self):
        feed = PublicFeed()
        known = {'hair_1','bundle_2','bundle_1','goods_7','listed_5'}
        replies = [page(2,['bundle_2'],1),page(1,['hair_1'])]
        with patch.object(feed,'read',side_effect=replies) as read:
            self.assertEqual(feed.exterior(lambda _: None, known), {})
        self.assertEqual([(c.args[1]['domain'], c.args[1]['limit']) for c in read.call_args_list],
                         [('bundle',1),('hair',1)])

    def test_paging_stops_at_known_item(self):
        feed = PublicFeed()
        requests = []
        pages = iter([page(4,['hair_4'],30),page(4,['hair_3'],20),page(4,['hair_2'],10)])
        def fetch(url, params):
            requests.append(params.copy())
            return next(pages)
        with patch.object(feed,'read',side_effect=fetch):
            rows = feed.exterior(lambda _:None, {'hair_2','hair_1'})
        self.assertEqual(list(rows),['hair_4','hair_3'])
        self.assertEqual([r.get('cursor') for r in requests],[None,30,20])

    def test_older_number_newly_listed_and_incomplete_page(self):
        feed = PublicFeed()
        with patch.object(feed,'read',side_effect=[page(3,['part_5'],44),page(3,['part_3','part_1'])]):
            rows = feed.exterior(lambda _:None, {'part_5','part_1'})
            self.assertEqual(list(rows), ['part_3'])
        for invalid in (page(3,['part_5']),page(3,['hair_1']),page(3,[])):
            with patch.object(feed,'read',return_value=invalid),self.assertRaises(Unavailable):
                feed.exterior(lambda _:None, {'part_5','part_1'})

    def test_daily_scan_rotates_domains_and_resumes_after_timeout(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            c = Collector(state)
            seen = []
            def load(url, params):
                domain = params['domain']
                if 'cursor' in params:
                    seen.append(domain)
                    if len(seen)==2:
                        raise TimeoutError
                    return page(2,[domain+'_1'])
                return page(2,[domain+'_3'],1)
            def run(service):
                service.catalog = {key:dict(key=key,name=key,icon=604,aliases=[],kind=key.split('_')[0])
                                   for key in ('hair_3','hair_1','part_3','part_1')}
                with patch.object(service.feed,'read',side_effect=load):
                    service.collect('catalog')
            run(c)
            self.assertEqual(seen,['hair'])
            old = c.boards['catalog']
            run(c)
            self.assertIn('失败',c.status['catalog'])
            self.assertEqual(c.boards['catalog'],old)
            c = Collector(state)
            run(c)
            run(c)
            self.assertEqual(seen,['hair','part','part'])
            self.assertGreater(c.boards['catalog']['reconciled'],0)

    def test_server_keeps_last_snapshot_and_only_sends_additions(self):
        with TemporaryDirectory() as tmp:
            service = Collector(Path(tmp))
            original = service.catalog['bundle_91171']
            key = 'bundle_999998'
            extra = dict(original, key=key, name='新礼盒', icon=999999)
            data = {original['key']:dict(original,icon=999996),key:extra,
                    'bundle_999997':dict(extra,key='bundle_999997',name='同图礼盒'),
                    'bundle_999996':dict(original,key='bundle_999996',name='旧图礼盒')}
            with patch.object(service.feed,'exterior',return_value=data),patch.object(service,'get_icon') as download:
                service.collect('catalog')
                service.collect('catalog')
                download.assert_called_once_with(999999)
            current = service.reply(dict(op='catalog'))['board']
            self.assertEqual(current['rows'][original['key']], original)
            self.assertEqual(current['rows'][key],extra)
            later = Collector(Path(tmp))
            more = {'hair_999994':dict(extra,key='hair_999994',icon=999994,kind='hair')}
            with patch.object(later.feed,'exterior',return_value=more),patch.object(
                    later,'get_icon',side_effect=Unavailable('中断')):
                later.collect('catalog')
            latest = later.reply(dict(op='catalog'))['board']
            self.assertEqual(latest['rows'],current['rows'] | more)
            self.assertEqual(latest['missingIcons'],[999994])
            client = Relay()
            with patch.object(client,'call',side_effect=lambda op,**params:later.reply(dict(op=op,**params))):
                result = client.exterior(lambda _:None)
                self.assertEqual(set(result), set(data) - {original['key']} | set(more))
                self.assertEqual(client.catalog_time, latest['finished'])
