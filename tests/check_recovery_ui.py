"""隔离页面联调。仅模拟客户端边界，数据库、作业、应用页面使用真实实现。"""
import json
import threading
from unittest.mock import patch
from browser_lab import browser, db, expect, go, snap, inventory
import market
from relay import Relay

db.init_db()
acct = db.add_account('测试','电信区','梦江南','甲')
name, key = '雪缕含星礼盒','bundle_91171'
db.add_buy(acct,name,750,1,'梦江南','2026-11-01')
m = market.current()
m.relay = Relay()
now = market.stamp()
old = now-86400
m.apply_snapshot({name:dict(low=77500,count=420)},old)
ready = threading.Event()


def serve(body,timeout):
    op = json.loads(body)['op']
    if op=='publicity':
        return dict(board=dict(started=now,finished=now,rows={name:1}),status='已更新')
    if op=='market':
        raise OSError('模拟在售中断')
    if op=='summary':
        return dict(dailyVersions={},references={key:dict(average=78800,samples=1,referenceTime=now)})
    if op=='history':
        return {key:dict(quote=dict(average=78800,samples=1,referenceTime=now,referenceDays=1),failed=[])}
    if op=='detail':
        assert ready.wait(18)
        return {key:dict(quote=dict(count=420,low=79900,prices=[79900]*420,listingTime=now,quoted=now),failed=[])}
    raise AssertionError(op)


with patch.object(m.relay,'_post',side_effect=serve):
    with m.conn:
        m.conn.execute("INSERT INTO jobs(id,attempt) VALUES('basic',?)",(now,))
    m.run('basic',None,'basic',False)
    with browser(False) as p:
        go(p,'market')
        label = p.locator('#panel-market .progress-note')
        expect(label).to_contain_text('在售未更新')
        def ui_time(t):
            return p.evaluate("t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false})",t)
        expect(label).to_contain_text('在售 '+ui_time(old))
        expect(label).to_contain_text('公示 '+ui_time(now))
        p.fill('#market-query',name)
        snap(p,'source-times')
        expect(p.locator('#market-table [data-open=bundle_91171]')).to_contain_text('快照过期')
        p.locator('#market-table [data-open=bundle_91171] .product').click()
        expect(p.locator('#market-body')).to_contain_text('775.00')
        expect(p.locator('#market-body')).to_contain_text('采集完整明细')
        ready.set()
        expect(p.locator('#market-body .prices li')).to_have_count(420,timeout=12000)
        expect(p.locator('#market-body')).to_contain_text('799.00')
        expect(p.locator('#market-body')).to_contain_text('爱剑三 W 类参考均价')
        expect(p.locator('#market-body')).to_contain_text('最近核验')
        expect(p.locator('#market-body')).to_contain_text('上游快照时间 未知')
        snap(p,'detail-complete')
        p.keyboard.press('Escape')
        go(p,'holdings')
        expect(p.locator('#hold-totals')).to_contain_text('+9.05')
        expect(p.locator('#hold-totals')).to_contain_text('已核验 1 件')
        expect(p.locator('#holdings-table')).to_contain_text('已核验')
        m.apply_snapshot({name:dict(low=77500,count=420)},now+1)
        go(p,'market')
        expect(p.locator('#market-table [data-open=bundle_91171]')).to_contain_text('待核验')
        expect(p.locator('#market-table [data-open=bundle_91171]')).to_contain_text('799.00')
        snap(p,'verification-pending')
        go(p,'holdings')
        expect(p.locator('#holdings-table')).to_contain_text('待核验')
        expect(p.locator('#hold-totals')).to_contain_text('已核验 0 件')
        snap(p,'holdings-pending')
        go(p,'inventory')
        inventory(p,name,'测试','梦江南').click()
        p.click('#btn-sell')
        p.fill('#sell-price','799')
        with p.expect_request(lambda r:r.url.endswith('/api/sales/preview') and
                               r.post_data_json.get('sale_date')=='2026-11-28'):
            p.fill('#sell-date','2026-11-28')
        expect(p.locator('#sell-total')).to_contain_text('799.00')
        p.click('#btn-sell-save')
        expect(p.locator('#modal-sell')).to_be_hidden()
        go(p,'transactions')
        p.fill('#tx-search','2026-11-28')
        cell = p.locator('#tx-table tr[data-id] td').first
        expect(cell).to_have_text('2026-11-28')
        assert '录入时间' in cell.get_attribute('title')
        snap(p,'sale-day')
        p.fill('#tx-search',db.today())
        expect(p.locator('#tx-table tr[data-id]')).to_have_count(0)
        print('已核对在售失败、公示成功、同页自动展示 420 条明细、税后持仓与补录日期')
