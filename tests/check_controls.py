"""独立账本与固定行情，核对图表、排序和账号遮罩。"""
from pathlib import Path
from unittest.mock import Mock, patch
from browser_lab import browser, db, go, snap, expect
from daily_market import Archive, beijing_day
from sources import price_history
from datetime import date, timedelta
import market

db.init_db()
m=market.current()
now=market.stamp()
day=beijing_day(now)
today=date(1970,1,1)+timedelta(days=day)
archive=Archive(Path(db.BASE_DIR),day)
samples=[('念头通达礼盒',12000,10000,15000,8000),('飞天舞阙礼盒',33000,30000,31000,37000)]
for age,idx in [(7,3),(1,2),(0,1)]:
    archive.record(dict(started=now-age*86400,rows={r[0]:dict(low=r[idx],count=7) for r in samples}),day)
m.relay=Mock()
m.relay.call.side_effect=lambda op,days:archive.read(days,today=day)
m.sync_days(archive.versions(day),lambda s:None)
m.relay=None
names=['Secret-907123','甲','Account-long-name-08']
for i,name in enumerate(names):
    aid=db.add_account(name,'电信区','梦江南','角色'+str(i))
    item=samples[i][0] if i<2 else '鹤影天青礼盒'
    key=m.resolve(item)['key']
    db.add_buy(aid,item,[90,320,10][i],3,'梦江南','2026-01-01')
    db.sell_fifo(item,'梦江南',[95,345,20][i],1,'2026-01-02',account_id=aid)
    m.change(dict(action='favorite',key=key,enabled=True))
    if i<2:
        trend=price_history({today-timedelta(days=1):[8800,9000]},today)['trend']
        m.store({key:dict(quoted=now,low=samples[i][1],count=7,average=samples[i][4],trend=trend,referenceTime=now)})

with patch.object(m,'start_job',return_value={'started':False}), browser(False) as p:
    go(p,'market')
    p.fill('#market-query','念头通达礼盒')
    p.locator('#market-table .product').first.click()
    history=p.locator('.price-history')
    expect(history.get_by_role('button',name='万宝楼')).to_have_attribute('aria-pressed','true',timeout=1800)
    expect(history.locator('.price-dot')).to_have_count(3)
    expect(history.locator('.price-line')).to_have_count(1)
    plot=history.locator('.history-plot')
    plot.press('End')
    expect(history.locator('output strong')).to_have_text('¥120.00')
    snap(p,'wbl')
    history.get_by_role('button',name='爱剑三').click()
    plot.press('End')
    expect(history.locator('output strong')).to_have_text('¥89.00')
    p.keyboard.press('Escape')

    def order(selector):
        return p.locator(selector+' tbody tr .product').all_text_contents()
    go(p,'holdings')
    hold='#holdings-table'
    a,b,c='念头通达礼盒','飞天舞阙礼盒','鹤影天青礼盒'
    original=order(hold)
    p.locator(hold).get_by_text('单日涨跌',exact=True).click()
    assert order(hold)==[b,a,c],order(hold)
    p.locator('#panel-holdings').get_by_role('button',name='幅度').click(timeout=1500)
    assert order(hold)==[a,b,c]
    expect(p.locator(hold+' tbody tr').first).to_contain_text('+20.00%')
    expect(p.locator(hold+' tbody tr').first).to_contain_text('-20.00%')
    p.locator(hold).get_by_text('单日涨跌',exact=True).click()
    assert order(hold)==[b,a,c]
    p.locator(hold).get_by_text('单日涨跌',exact=True).click()
    assert order(hold)==original
    p.locator(hold).get_by_text('总盈亏',exact=True).click()
    assert order(hold)==[a,b,c]
    p.locator('#profit-switch [data-source=average]').click()
    assert order(hold)==[b,a,c]
    snap(p,'sorted')
    go(p,'watch')
    p.locator('#watch-table').get_by_text('七日涨跌',exact=True).click()
    assert order('#watch-table')==[b,a,c]
    p.locator('#panel-watch').get_by_role('button',name='价格').click()
    expect(p.locator('#watch-table tbody tr').first).to_contain_text('+¥20.00')
    go(p,'holdings')
    assert order(hold)==[b,a,c]
    expect(p.locator(hold+' tbody tr').first).to_contain_text('+¥30.00')
    go(p,'transactions')
    p.locator('#tx-table').get_by_text('收益',exact=True).click()
    expect(p.locator('#tx-table tbody tr').first).to_contain_text('+25.00')
    go(p,'stats')
    p.select_option('#stats-group','item')
    p.locator('#stats-table').get_by_text('已实现盈亏',exact=True).click()
    expect(p.locator('#stats-table tbody tr').first).to_contain_text('+25.00')

    go(p,'accounts')
    eye=p.locator('#privacy-toggle')
    mask='*'*10
    expect(eye).to_have_attribute('aria-pressed','false',timeout=1500)
    def layout(selector):
        return p.locator(selector).evaluate_all('els=>els.map(e=>[e.offsetLeft,e.offsetTop,e.offsetWidth,e.offsetHeight])')
    before=layout('#acc-table th,#acc-table tr')
    eye.click()
    assert layout('#acc-table th,#acc-table tr')==before
    expect(p.locator('#acc-table tbody tr td:first-child')).to_have_text([mask]*3)
    p.locator('#acc-table tbody tr').first.click()
    p.click('#btn-acc-edit')
    expect(p.locator('#acc-id')).to_have_css('color','rgba(0, 0, 0, 0)')
    expect(p.locator('#acc-id + span')).to_be_visible()
    expect(p.locator('#acc-id + span')).to_have_text(mask)
    expect(p.locator('#acc-id')).to_have_value(names[0])
    p.click('#btn-acc-save')
    expect(p.locator('#modal-account')).not_to_be_visible()
    snap(p,'private')
    go(p,'holdings')
    p.locator('#holdings-table tbody tr .product').first.click()
    expect(p.locator('#hold-batches-table tbody')).to_contain_text(mask)
    p.locator('#hold-batches-table [data-order=profit]').click()
    expect(p.locator('#hold-batches-table [data-order=profit]')).to_have_attribute('aria-sort','descending')
    p.keyboard.press('Escape')
    go(p,'transactions')
    expect(p.locator('.tx-account')).to_have_text([mask]*3)
    p.fill('#tx-search',names[0])
    expect(p.locator('#tx-search')).to_have_css('color','rgba(0, 0, 0, 0)',timeout=900)
    expect(p.locator('#tx-search + span')).to_have_text(mask)
    expect(p.locator('.tx-account')).to_have_count(1)
    go(p,'stats')
    p.select_option('#stats-group','account')
    expect(p.locator('#stats-table tbody tr').first).to_contain_text(mask+' @梦江南')
    go(p,'inventory')
    p.select_option('#inv-account',names[0])
    expect(p.locator('#inv-account option:checked')).to_have_text(mask)
    expect(p.locator('#inv-table tbody tr')).to_have_count(1)
    p.locator('#inv-table tbody tr').first.click()
    expect(p.locator('#batch-account')).to_have_text(mask)
    p.click('#btn-inv-edit')
    expect(p.locator('#buy-account option:checked')).to_have_text(mask)
    expect(p.locator('#buy-account')).to_have_value(names[0])
    p.keyboard.press('Escape')
    p.click('#btn-sell')
    expect(p.locator('#sell-info')).to_contain_text(mask)
    p.keyboard.press('Escape')
    before=layout('#inv-table th,#inv-account,#batch-account')
    eye.click()
    expect(p.locator('#batch-account')).to_have_text(names[0])
    expect(p.locator('#inv-account option:checked')).to_have_text(names[0])
    assert before==layout('#inv-table th,#inv-account,#batch-account')
    go(p,'accounts')
    expect(p.locator('#acc-table tbody')).to_contain_text(names[0])

    go(p,'holdings')
    p.wait_for_timeout(260)
    th=p.locator('#holdings-table th')
    source=th.nth(5)
    other=th.nth(4)
    start=source.bounding_box()
    prev=other.bounding_box()
    x=start['x']+start['width']/2
    y=start['y']+start['height']/2
    dest=prev['x']+prev['width']/2
    p.mouse.move(x,y)
    p.mouse.down()
    p.mouse.move(dest,y,steps=10)
    p.wait_for_timeout(220)
    assert abs(source.bounding_box()['x']-start['x']-(dest-x))<2
    assert abs(other.bounding_box()['x']-prev['x']-start['width'])<2
    snap(p,'moving')
    p.mouse.up()
    expect(th.nth(4)).to_have_text('单日涨跌')
    expect(p.locator('#holdings-table [aria-sort]')).to_have_attribute('data-order','profit')
