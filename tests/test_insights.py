from datetime import date, timedelta
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import db
import insights
from market import Market
from sources import PublicFeed, Unavailable, WBL
from test_entries import LedgerCase


class Analytics(LedgerCase):
    def test_calendar_and_zero_fill(self):
        r = insights.earnings('week','2025-01-01')
        self.assertEqual((r['start'],r['end']),('2024-12-30','2025-01-05'))
        self.assertEqual(len(r['points']),12)
        self.assertEqual(list(r['points'])[-2:], ['2024-12-23','2024-12-30'])
        self.assertEqual(set(r['points'].values()),{0})
        days = insights.earnings('day','2024-03-01')['points']
        self.assertEqual(len(days),30)
        self.assertEqual(list(days)[-2:],['2024-02-29','2024-03-01'])
        months = insights.earnings('month','2024-02-02')['points']
        self.assertEqual(len(months),12)
        self.assertEqual(list(months)[::11],['2023-03-01','2024-02-01'])
        quarters = insights.earnings('quarter','2024-12-02')['points']
        self.assertEqual(len(quarters),8)
        self.assertEqual(list(quarters)[-4:],['2024-01-01','2024-04-01','2024-07-01','2024-10-01'])
        self.assertIsNone(insights.earnings('day')['next'])
        with self.assertRaises(ValueError):
            insights.earnings('day',(date.today()+timedelta(days=1)).isoformat())

    def test_zoom_changes_only_visible_buckets(self):
        self.buy(self.a,2,8,'2024-02-01')
        db.sell_fifo('石头','梦江南',12,1,'2024-02-29',0,account_id=self.a)
        for unit in insights.WINDOW:
            short = insights.earnings(unit,'2024-02-29',4)
            long = insights.earnings(unit,'2024-02-29',120)
            self.assertEqual(len(long['points']),120)
            self.assertEqual(list(long.pop('points').items())[-4:],list(short.pop('points').items()))
            self.assertEqual(long,short)
            self.assertEqual(long['profit'],400)
        for n in (0,3,121,-1,True):
            with self.assertRaises(ValueError):
                insights.earnings('day',size=n)

    def test_period_uses_original_cents_and_sale_date(self):
        self.buy(self.a, 3, 1.005, '2024-01-03')
        self.buy(self.b, 4, 3, '2024-02-01')
        db.sell_fifo('石头','梦江南',4.1,1,'2024-01-31',.05,account_id=self.a)
        db.sell_fifo('石头','梦江南',2.3,2,'2024-02-01',account_id=self.a)
        db.sell_fifo('石头','梦江南',1,1,'2024-02-01',.05,account_id=self.b)
        feb = insights.earnings('month','2024-02-02')
        self.assertEqual((feb['buyQty'],feb['sellQty'],feb['count']), (4,3,3))
        self.assertEqual((feb['sold'],feb['fee'],feb['bought']), (560,5,1200))
        self.assertEqual(feb['profit'], feb['points']['2024-02-01'])
        q = insights.earnings('quarter','2024-01-01')
        self.assertEqual(q['profit']/100, db.stats_overview()['profit'])
        self.assertEqual(q['points']['2024-01-01'],q['profit'])
        self.assertEqual(feb['points']['2024-01-01'] + feb['profit'],q['profit'])
        self.assertEqual(insights.earnings('week','2024-02-02')['points']['2024-01-29'], q['profit'])
        jan = insights.earnings('month',feb['previous'])
        self.assertEqual(jan['profit'], feb['points']['2024-01-01'])
        self.assertEqual(jan['next'],'2024-02-01')
        self.assertEqual(list(jan['points'].values())[1:],list(feb['points'].values())[:-1])

    def test_week_and_quarter_boundary_keep_cost_and_summary_separate(self):
        self.buy(self.a,4,10,'2024-03-01')
        for day, price in [('2024-03-31',12),('2024-04-01',6),('2024-04-07',11),('2024-04-08',20)]:
            db.sell_fifo('石头','梦江南',price,1,day,0,account_id=self.a)
        week = insights.earnings('week','2024-04-07')
        self.assertEqual(list(week['points'].values())[-2:], [200,-300])
        self.assertEqual((week['profit'],week['sold'],week['sellQty'],week['count']), (-300,1700,2,2))
        self.assertEqual(week['buyQty'],0)
        quarter = insights.earnings('quarter','2024-04-07')
        self.assertEqual(list(quarter['points'].values())[-2:], [200,700])
        self.assertEqual(quarter['profit'],700)


class MarketTests(LedgerCase):
    def setUp(self):
        super().setUp()
        self.m = Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)
        self.key = self.m.resolve('狐金')['key']

    def change(self, action, **fields):
        self.m.change(dict(key=self.key,action=action,**fields))

    def test_daily_changes_use_server_after_long_absence_and_persist(self):
        from daily_market import beijing_day, encode_day
        from relay import Relay
        from json import loads
        self.change('favorite',enabled=True)
        self.buy(self.a,2,100,name='狐金')
        self.m.relay = Relay()
        today = beijing_day(int(time.time()))
        midnight = today * 86400 - 28800
        name = '金发·璨月蝶心'
        records = {}
        def price(age, low):
            day = today-age
            rows = {name:[low,1,midnight-age*86400]}
            records[str(day)] = dict(version=encode_day(day,rows)[1],rows=rows)
        for age in range(90):
            price(age,15000 if age==7 else 10000)
        price(0,12000)
        requests = []
        def serve(body,timeout):
            req = loads(body)
            if req['op']=='daily':
                self.assertEqual(set(req),{'op','days'})
                requests.append(req['days'])
                return {str(day):records[str(day)] for day in req['days']}
            sale = req['op']=='market'
            return dict(status='已更新',board=dict(started=int(time.time()),finished=int(time.time()),
                rows={name:dict(low=12000,count=2) if sale else 1}),
                dailyVersions={d:r['version'] for d,r in records.items()},
                references={self.key:dict(average=55500,referenceTime=midnight)})
        with patch.object(self.m.relay,'_post',side_effect=serve):
            self.m.remote_basic(lambda s:None,True)
            self.assertEqual(sum(map(len,requests)),90)
            self.assertTrue({today-1,today-7}.issubset(requests[0]))
            self.assertTrue(all(len(r)<=7 for r in requests))
            requests.clear()
            self.m.remote_basic(lambda s:None,False)
            self.assertEqual(requests,[])
            price(89,16000)
            self.m.remote_basic(lambda s:None,False)
            self.assertEqual(requests,[[today-89]])
        self.m.conn.close()
        self.m = Market(db.BASE_DIR)
        self.addCleanup(self.m.conn.close)
        for page in ('watch','holdings'):
            row = self.m.view(page)['rows'][0]
            self.assertEqual((row['dailyChange'],row['weeklyChange']),(2000,-3000))
        with patch('market.stamp', return_value=midnight+86400):
            self.assertIsNone(self.m.view('watch')['rows'][0]['dailyChange'])
            self.m.store({self.key:dict(quoted=midnight+86400,low=12000)})
            self.assertEqual(self.m.view('holdings')['rows'][0]['dailyChange'],0)

    def test_wbl_chart_uses_real_dates_and_keeps_gaps(self):
        from daily_market import Archive, beijing_day
        from unittest.mock import Mock
        now = int(time.time())
        day = beijing_day(now)
        archive = Archive(self.m.folder,day)
        for age,low in [(30,9999),(2,11000),(0,12000)]:
            archive.record(dict(started=now-age*86400,rows={'金发·璨月蝶心':dict(low=low,count=3)}),day)
        self.m.relay = Mock()
        self.m.relay.call.side_effect = lambda op,days:archive.read(days,day)
        self.m.sync_days(archive.versions(day),lambda msg:None)
        self.m.store({self.key:dict(quoted=now+1,low=13000,count=4,average=10000)})
        self.change('favorite',enabled=True)
        detail = self.m.view('detail',self.key)['rows'][0]
        series = detail['listingTrend']
        self.assertEqual(len(series),30)
        self.assertEqual([p['price'] for p in series if p['price']],[11000,13000])
        self.assertIsNone(series[-2]['price'])
        self.assertEqual(series[-1]['samples'],4)
        self.assertEqual(series[-1]['day'],(date(1970,1,1)+timedelta(days=day)).isoformat())
        self.assertNotIn('listingTrend',self.m.view('watch')['rows'][0])

    def test_interrupted_history_resumes_and_rejects_damaged_prices(self):
        from daily_market import beijing_day, encode_day
        from relay import Relay
        from json import loads
        self.change('favorite',enabled=True)
        self.m.relay = Relay()
        now = int(time.time())
        day = beijing_day(now)
        name = '金发·璨月蝶心'
        items = {}
        for age in range(14):
            rows = {name:[10000,1,now-age*86400]}
            items[str(day-age)] = dict(rows=rows,version=encode_day(day-age,rows)[1])
        calls = []
        def response(body,timeout):
            req = loads(body)
            if req['op']=='daily':
                calls.append(req['days'])
                if len(calls)==2:
                    raise OSError('离线')
                return {str(d):items[str(d)] for d in req['days']}
            return dict(status='已更新',board=dict(started=now,finished=now,
                rows={name:dict(low=12000,count=1) if req['op']=='market' else 3}),
                references={self.key:dict(average=11111,referenceTime=now)},
                dailyVersions={d:r['version'] for d,r in items.items()})
        with patch.object(self.m.relay,'_post',side_effect=response):
            run = lambda:self.m.remote_basic(lambda s:None,False)
            self.assertIn('历史行情',run()['noticeError'])
            self.assertEqual(self.m.view('watch')['rows'][0]['weeklyChange'],2000)
            self.assertEqual(run()['daysUpdated'],7)
            self.assertEqual(calls[1],calls[2])
            yesterday = items[str(day-1)]
            yesterday['version'] = 'f'*64
            yesterday['rows'][name][0] = 5000
            self.assertIn('历史行情',run()['noticeError'])
            self.assertEqual(self.m.view('watch')['rows'][0]['dailyChange'],2000)
            self.assertEqual(self.m.view('activity')['historyDays'],14)

    def test_valuation_fifo_across_accounts_missing_quotes(self):
        self.buy(self.a,2,100,name='狐金')
        self.buy(self.a,1,150,name='狐金')
        db.add_buy(self.c,'金发·璨月蝶心',200,1,'长安城','2025-12-21')
        self.buy(self.b,2,300,name='私人外观')
        db.sell_fifo('狐金','梦江南',130,1,'2026-01-04',.05,account_id=self.a)
        self.m.store({self.key:dict(low=18000,count=1,quoted=int(time.time()),provider='万宝楼',
                                   average=14500,referenceTime=int(time.time()))})
        r = self.m.view('holdings')
        self.assertEqual(r['totals']['cost'],105000)
        self.assertEqual(r['totals']['low'],dict(covered=3,cost=45000,value=51300))
        row = r['rows'][1]
        self.assertEqual((row['unitCost'],row['netLow'],row['reference']),(15000,17100,14500))
        self.assertEqual(row['low'] - row['cost'],6300)
        self.assertEqual(self.m.view('detail',self.key)['rows'][0]['low'],18000)
        self.assertEqual(sorted(b['cost'] for b in r['rows'][1]['batches']),[10000,15000,20000])
        self.assertIsNone(r['rows'][0]['low'])

    def test_tax_rounded_per_batch_not_per_unit(self):
        self.buy(self.a,3,5,name='狐金')
        self.buy(self.b,1,6,name='狐金')
        self.m.store({self.key:dict(low=1010,count=1,quoted=int(time.time()),provider='万宝楼',
                                   average=950,referenceTime=int(time.time()),samples=1,
                                   referenceComplete=True,referenceDays=1,referencePages=1)})
        data = self.m.view('holdings')
        row = data['rows'][0]
        self.assertEqual((row['unitCost'],row['netLow'],row['reference']),(525,959,950))
        self.assertEqual((row['low'],row['average']),(3837,3800))
        self.assertEqual(data['totals']['average'],dict(covered=4,cost=2100,value=3800))
        self.assertEqual(data['totals']['low']['value'],3837)

    def test_crossing_and_persistent_history(self):
        self.change('favorite',enabled=True)
        self.change('add',field='low',compare='lt',threshold=300)
        self.change('add',field='average',compare='gt',threshold=500)
        for i,price in enumerate([300,299,290,None,280,300,299]):
            self.m.store({self.key:dict(low=price*100 if price else None,count=int(bool(price)),provider='万宝楼',
                average=55500,samples=1,quoted=int(time.time())-6+i,referenceTime=int(time.time()),
                referenceComplete=True,referenceDays=1,referencePages=1)})
        # 均价一次，低价首次、售罄后重上架、再次越线各一次。
        self.assertEqual(self.m.status()['unread'],4)
        self.change('enable',id=1,enabled=False)
        for price in [40000,28000]:
            self.m.store({self.key:dict(low=price)})
        self.assertEqual(self.m.status()['unread'],4)
        self.change('favorite',enabled=False)
        self.assertEqual(self.m.view('watch')['rows'],[])
        self.assertEqual(self.m.conn.execute('SELECT count(*) FROM rules').fetchone()[0],0)
        m2 = Market(db.BASE_DIR)
        self.addCleanup(m2.conn.close)
        self.assertEqual(len(m2.view('events')),4)
        m2.change(dict(action='seen',id=m2.status()['latest']))
        self.assertEqual(m2.status()['unread'],0)

    def test_catalog_preserves_existing_names_icons_and_watch(self):
        self.change('favorite',enabled=True)
        original = dict(self.m.items[self.key])
        version = self.m.version
        data = {self.key: dict(original, name='改名示例', icon=999997)}
        with patch.object(self.m.feed,'exterior',return_value=data), patch.object(self.m.feed,'icon') as icon:
            counts = self.m.sync(lambda msg:None)
            icon.assert_not_called()
        self.assertEqual((counts['added'], counts['newIcons']), (0, 0))
        self.assertEqual(self.m.version, version)
        self.assertEqual(self.m.items[self.key], original)
        self.assertEqual(self.m.view('watch')['rows'][0]['name'], original['name'])

    def test_new_products_survive_partial_icon_failure_and_retry_only_missing(self):
        original = self.m.items[self.key]
        def entry(key, icon):
            return dict(original, key=key, name=key, icon=icon)
        data = {k:entry(k, i) for k,i in [('bundle_999991',999997), ('bundle_999992',999997),
                ('bundle_999993',604), ('bundle_999994',999998)]}
        with patch.object(self.m.feed,'exterior',return_value=data), patch.object(
                self.m.feed,'icon',side_effect=[b'one', Unavailable('中断')]):
            info = self.m.sync(lambda msg:None)
            self.assertEqual((info['added'],info['newIcons']),(4,1))
            self.assertIn('待重试',info['noticeError'])
            self.assertTrue(data.keys() <= self.m.items.keys())
        with patch.object(self.m.feed,'exterior',return_value=data), patch.object(
                self.m.feed,'icon',side_effect=[b'one',b'two']) as icon:
            counts = self.m.sync(lambda msg:None)
            self.assertEqual((counts['added'], counts['newIcons']), (0, 1))
            self.assertEqual([call.args[0] for call in icon.call_args_list], [999998])
        other = Market(db.BASE_DIR)
        self.addCleanup(other.conn.close)
        data['bundle_999995'] = entry('bundle_999995',999997)
        with patch.object(other.feed,'exterior',return_value=data), patch.object(other.feed,'icon') as icon:
            counts = other.sync(lambda msg:None)
            self.assertEqual((counts['added'], counts['newIcons']), (1, 0))
            self.assertEqual(other.sync(lambda msg:None)['added'], 0)
            icon.assert_not_called()

    def test_product_names_are_source_specific(self):
        for name in ('云旌望捷·衣', '云旌望捷', '策二衣服'):
            self.assertEqual(self.m.resolve(name)['key'],'part_10520')
        self.assertNotEqual(self.m.resolve('云旌望捷·披风')['key'],'part_10520')
        self.assertEqual(self.m.resolve('小饼·喵～')['name'], '小饼·喵~')
        self.m.apply_snapshot({'云旌望捷':dict(low=800,count=1)},10)
        self.assertEqual(self.m.quotes()['part_10520']['low'],800)
        with patch.object(self.m.feed,'publicity_count',return_value=4), patch.object(
                self.m.feed,'listing',return_value={'low':1000}) as listing, patch.object(
                self.m.feed,'reference',return_value={'average':1500}) as ref:
            self.m.detail('part_10520', lambda msg:None)
            listing.assert_called_once_with('云旌望捷·衣',details=True)
            ref.assert_called_once_with('云旌望捷')
        old = self.m.resolve('锦绣明辉(新)')
        with patch.object(self.m.feed,'listing',side_effect=[dict(count=0),dict(count=2,low=2000)]) as lookup:
            self.assertEqual(self.m.listing(old, False)['low'],2000)
            lookup.assert_called_with('锦绣明辉（新）',details=False)

    def test_snapshot_precedence_and_market_duplicates(self):
        self.m.store({self.key:dict(low=500, quoted=20, average=300)})
        self.m.apply_snapshot({'金发·璨月蝶心':dict(low=900,count=4),
                               '新挂牌':dict(low=300,count=1)},10)
        self.assertEqual(self.m.quotes()[self.key]['low'],500)
        self.assertEqual(self.m.quotes()[self.m.resolve('新挂牌')['key']]['low'],300)
        self.m.apply_snapshot({},30,{self.key})
        self.assertEqual(self.m.quotes()[self.key]['low'],500)
        rows = self.m.view('market')['rows']
        self.assertEqual(len(rows),len(set(row['name'] for row in rows)))

    def test_publicity_is_separate_and_older_results_cannot_replace_newer_counts(self):
        self.change('favorite',enabled=True)
        self.change('add',field='low',compare='lt',threshold=100)
        self.m.store({self.key:dict(low=10500, count=2, quoted=20)})
        self.m.apply_snapshot({'金发·璨月蝶心':7,'只有公示':2}, 10, publicity=True)
        first=self.m.quotes()[self.key]
        self.assertEqual((first['low'],first['count'],first['noticeCount']),(10500,2,7))
        self.assertEqual(self.m.status()['unread'],0)
        only=self.m.quotes()[self.m.resolve('只有公示')['key']]
        self.assertEqual(only['noticeCount'],2)
        self.assertIsNone(only.get('low'))
        self.m.apply_snapshot({'云旌望捷':3}, 30, publicity=True)
        self.m.apply_snapshot({'金发·璨月蝶心':1}, 15, publicity=True)
        self.m.apply_snapshot({'金发·璨月蝶心':dict(low=11000,count=6)},40)
        quotes=self.m.quotes()
        self.assertEqual(quotes[self.key]['noticeCount'],0)
        self.assertEqual(quotes[self.key]['noticeTime'],30)
        self.assertEqual(quotes[self.key]['count'],6)
        self.assertEqual(quotes['part_10520']['noticeCount'],3)

    def test_publicity_failure_keeps_prior_count_and_refreshes_listing(self):
        product=self.m.resolve('狐金')
        with patch.object(self.m.feed,'publicity_count',side_effect=Unavailable('离线')), patch.object(
                self.m.feed,'listing',return_value=dict(low=200,count=3,prices=[200,205,215])), patch.object(
                self.m.feed,'reference',return_value=dict(average=180)):
            self.assertFalse(self.m.update_publicity(self.key,product))
            self.assertNotIn('noticeCount',self.m.view('detail',self.key)['rows'][0])
            self.m.store({self.key:dict(noticeCount=11,noticeTime=50)})
            self.assertIn('noticeError',self.m.detail(self.key,lambda msg:None))
        q=self.m.quotes()[self.key]
        self.assertEqual((q['low'],q['count'],q['noticeCount'],q['noticeTime']),(200,3,11,50))

    def test_publicity_short_name_and_direct_precedence(self):
        item=self.m.resolve('云旌望捷·衣')
        with patch.object(self.m.feed,'publicity_count',side_effect=[0,4]) as count:
            self.assertTrue(self.m.update_publicity(item['key'],item))
            count.assert_called_with('云旌望捷')
        self.m.apply_snapshot({'云旌望捷':15},int(time.time()),{item['key']},publicity=True)
        actual=self.m.quotes()[item['key']]
        self.assertEqual(actual['noticeCount'],4)
        self.assertIn('万宝楼',actual['noticeSource'])

    def test_basic_refresh_keeps_two_independent_totals(self):
        self.change('favorite',enabled=True)
        name = '金发·璨月蝶心'
        sale = {name:dict(low=400,count=6),'飞天舞阙礼盒':dict(low=200,count=4)}
        notices = {name:10,'飞天舞阙礼盒':1}
        with patch.object(self.m.feed,'publicity_count',return_value=8), patch.object(
                self.m.feed,'listing',return_value=dict(low=230,count=5)), patch.object(
                self.m.feed,'market',side_effect=[notices,sale]) as snapshots:
            self.m.basics(lambda msg:None)
            self.assertTrue(snapshots.call_args_list[0].kwargs['publicity'])
            self.assertFalse(snapshots.call_args_list[1].kwargs.get('publicity',False))
        q=self.m.quotes()
        self.assertEqual((q[self.key]['noticeCount'],q[self.key]['count'],q[self.key]['low']),(8,5,230))
        other=q[self.m.resolve('飞天舞阙礼盒')['key']]
        self.assertEqual((other['noticeCount'],other['count'],other['low']),(1,4,200))

    def test_failed_publicity_snapshot_still_updates_sale_count(self):
        self.m.store({self.key:dict(noticeCount=4,noticeTime=10)})
        sale={'金发·璨月蝶心':dict(low=700,count=13)}
        with patch.object(self.m.feed,'market',side_effect=[Unavailable('离线'),sale]):
            result=self.m.basics(lambda msg:None)
        self.assertIn('noticeError',result)
        data=self.m.quotes()[self.key]
        self.assertEqual((data['count'],data['noticeCount'],data['noticeTime']),(13,4,10))

    def test_monitored_reference_interval(self):
        self.change('favorite',enabled=True)
        self.change('add',field='average',compare='gt',threshold=200)
        with patch.object(self.m,'start_job') as start:
            self.m.check_monitored()
            start.assert_called_once_with('reference', self.key)
            with self.m.conn as conn:
                conn.execute('INSERT INTO jobs(id,attempt) VALUES(?,?)',('reference:' + self.key,int(time.time())))
            self.m.check_monitored()
            start.assert_called_once()
            self.change('enable',id=1,enabled=False)
            with patch('market.stamp',return_value=int(time.time())+4000):
                self.m.check_monitored()
            start.assert_called_once()

    def test_single_flight_and_cache(self):
        release = Event()
        self.m.store({self.key:dict(low=600)})
        def pause(*args):
            release.wait(2)
            raise Unavailable('离线')
        with patch.object(self.m,'detail',side_effect=pause):
            self.assertTrue(self.m.start_job('detail',self.key)['started'])
            self.assertFalse(self.m.start_job('detail',self.key,manual=True)['started'])
            release.set()
            for _ in range(150):
                if not self.m.status()['busy']:
                    break
                time.sleep(.01)
            self.assertFalse(self.m.status()['busy'])
            self.assertFalse(self.m.start_job('detail',self.key)['started'])
            self.assertEqual(self.m.quotes()[self.key]['low'],600)


class Sources(LedgerCase):
    def test_concurrent_identical_page(self):
        service = PublicFeed()
        wait, started = Event(), Event()
        def fake(*args):
            started.set()
            wait.wait(2)
            return 123
        with patch.object(service,'_read',side_effect=fake) as read, ThreadPoolExecutor(2) as pool:
            first = pool.submit(service.read, WBL, {'page':1})
            self.assertTrue(started.wait(1))
            second = pool.submit(service.read, WBL, {'page':1})
            time.sleep(.05)
            wait.set()
            self.assertEqual(first.result(), second.result())
            self.assertEqual(read.call_count, 1)

    def test_publicity_totals_use_state_three_only(self):
        feed=PublicFeed()
        row=dict(state=3,info='礼盒',single_unit_size=1,remain_unit_count=1)
        with patch.object(feed,'read',return_value=dict(total_record=32,list=[row]*10)) as read:
            self.assertEqual(feed.publicity_count('礼盒'),32)
            self.assertEqual(read.call_args.args[1]['filter[state]'],1)
        with patch.object(feed,'read',return_value=dict(total_record=0,list=[])):
            self.assertEqual(feed.publicity_count('礼盒'),0)
        for value in (dict(row,state=5),dict(row,info='其他'),dict(row,state=4)):
            with patch.object(feed,'read',return_value=dict(total_record=1,list=[value])):
                with self.assertRaises(Unavailable):
                    feed.publicity_count('礼盒')

    def test_publicity_snapshot_counts_distinct_ids_and_rejects_sale_rows(self):
        feed=PublicFeed()
        def page(current,ids):
            return dict(pages=2,total=3,current=current,
                        records=[dict(wgName='礼盒',tradeStatus=3,recordId=i,priceNum=i) for i in ids])
        with patch.object(feed,'read',side_effect=[page(1,[1,2]),page(2,[2,3])]) as read:
            self.assertEqual(feed.market(lambda msg:None,publicity=True),{'礼盒':3})
            self.assertEqual(read.call_args.args[1]['tradeStatus'],3)
        mixed=page(1,[2,3])
        mixed['records'][0]['tradeStatus']=5
        with patch.object(feed,'read',return_value=mixed):
            with self.assertRaises(Unavailable):
                feed.market(lambda msg:None,publicity=True)

    def test_listing_pages_and_duplicate(self):
        service = PublicFeed()
        rows = [dict(state=5, info='A', single_unit_size=1, remain_unit_count=1,
                     single_unit_price=100+i, consignment_id=i) for i in range(11)]
        def pages():
            return [dict(list=x, total_record=11, total_page=2, current_page=1)
                    for x in (rows[:10],rows[10:])]
        with patch.object(service,'read',side_effect=pages()):
            self.assertEqual(service.listing('A', details=True)['prices'], list(range(100,111)))
        for uid in ('9',None,''):
            rows[-1] = dict(rows[9],consignment_id=uid)
            with patch.object(service,'read',side_effect=pages()), self.assertRaises(Unavailable):
                service.listing('A',details=True)
        rows[-1] = rows[0]
        with patch.object(service,'read',side_effect=pages()):
            with self.assertRaises(Unavailable):
                service.listing('A', details=True)

    def test_snapshot_deduplicates_records(self):
        service = PublicFeed()
        def page(current, ids):
            return dict(pages=2, total=3, current=current,
                        records=[dict(wgName='A',priceNum=i,recordId=i,tradeStatus=5) for i in ids])
        with patch.object(service,'read',side_effect=[page(1,[3,4]),page(2,[4,1])]):
            result = service.market(lambda msg:None)['A']
        self.assertEqual((result['low'],result['count']), (100,3))
