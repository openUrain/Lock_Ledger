"""使用隔离示例账本和固定行情验证周期、持仓和自选状态。"""
from pathlib import Path
from datetime import date, timedelta
import re
from unittest.mock import patch
from browser_lab import browser, db, go, snap, expect, OUT
from sources import price_history
import preview
import market

preview.sample(Path(db.DB_PATH))
m = market.current()
key = m.resolve('念头通达礼盒')['key']
now = market.stamp()
today = date.today()
curve = price_history({today - timedelta(days=i):[150000+i*100] for i in range(1,31) if i!=2},today)['trend']
m.store({key: dict(low=190000, count=2, prices=[190000,210000],
                   noticeCount=7, noticeTime=now, noticeSource='公示测试',
                   trend=curve,average=150000, high=165000, bottom=135000, samples=sum(row['samples'] for row in curve),
                   provider='本地测试', quoted=now, listingTime=now, referenceTime=now)})
with m.conn as conn:
    conn.execute('INSERT INTO jobs(id,attempt,success) VALUES(?,?,?)', ('detail:' + key,now,now))
today = date.today()

def check_earnings(p):
    controls = p.locator('#periods button, #earlier, #period-label, #later, #period-reset')
    def positions():
        assert p.locator('#period-label').evaluate('e => e.scrollWidth <= e.clientWidth')
        return controls.evaluate_all('''items => items.map(e => {
            const {x, y, width, height} = e.getBoundingClientRect();
            return [x, y, width, height];
        })''')

    cells = p.locator('.trend-cell')
    panel = p.locator('.earnings-popover')
    p.click('[data-period=day]')
    expect(cells).to_have_count(30)
    expect(p.locator('.curve-head')).not_to_contain_text('单位')
    p.click('[data-chart=bar]')
    initial = positions()
    for period, count in [('week',12),('day',30),('quarter',8),('month',12)]:
        p.click('[data-period='+period+']')
        expect(p.locator('[data-period='+period+']')).to_have_attribute('aria-pressed','true')
        expect(cells).to_have_count(count)
        ticks = cells.locator('small').all_text_contents()
        if period=='quarter':
            assert all(re.fullmatch(r'\d{4}年第[1-4]季度',v) for v in ticks)
        if period=='month':
            assert all(re.fullmatch(r'\d{4}年\d{2}月',v) for v in ticks)
        if period=='day':
            for i,v in enumerate(ticks):
                when = today-timedelta(days=count-1-i)
                assert v == when.strftime('%m月%d日' if when.year==today.year else '%Y年%m月%d日')
        p.wait_for_function("""() => {
          const labels=[...document.querySelectorAll('.trend small:not([hidden])')].map(t=>t.getBoundingClientRect());
          return labels.length>1 && labels.every((r,i)=>!i || r.left>=labels[i-1].right+8);
        }""", timeout=2200)
        before = p.locator('.income-summary').inner_text()
        p.click('[data-chart=line]')
        expect(p.locator('.earnings-line')).to_be_visible()
        expect(cells.first.locator('.trend-bar')).to_be_hidden()
        assert p.locator('.earnings-line polyline').evaluate('e=>e.points.length')==count
        assert before == p.locator('.income-summary').inner_text()
        p.locator('[data-chart=line]').press('ArrowLeft')
        expect(cells.first.locator('.trend-bar')).to_be_visible()
        expect(p.locator('#later')).to_be_disabled()
        assert positions() == initial
        expect(panel).to_be_hidden()
        box = p.locator('.trend').bounding_box()
        for i, fx, fy in [(0,.2,.1), (0,.7,.6), (count-1,.95,.96)]:
            cell = cells.nth(i)
            stamp, profit = cell.get_attribute('aria-label').split('　')
            assert stamp
            x = box['x'] + box['width'] * (i + fx) / count
            y = box['y'] + box['height'] * fy
            p.mouse.move(x,y)
            expect(panel).to_be_visible()
            expect(panel.locator('time')).to_have_text(stamp)
            expect(panel.locator('strong')).to_have_text(profit)
            assert panel.locator('strong').evaluate('e => getComputedStyle(e).color') == \
                cell.locator('.trend-bar').evaluate('e => getComputedStyle(e).color')
            rect = panel.bounding_box()
            assert box['x'] <= rect['x'] and rect['x'] + rect['width'] <= box['x'] + box['width'] + 1
            assert box['y'] <= rect['y'] and rect['y'] + rect['height'] <= box['y'] + box['height'] + 1
            if fx == .95:
                assert rect['x'] + rect['width'] < x
            else:
                assert rect['x'] > x
                if fx == .2:
                    first = rect
                else:
                    assert rect['x'] > first['x'] and rect['y'] > first['y']
        p.mouse.move(1,1)
        expect(panel).to_be_hidden()
        if period == 'week':
            cells.first.press('ArrowRight')
            expect(cells.nth(1)).to_be_focused()
            expect(panel.locator('time')).to_have_attribute('datetime', cells.nth(1).get_attribute('aria-label')[:10].replace('.', '-'))
            p.keyboard.press('Escape')
            expect(panel).to_be_hidden()
        p.click('#earlier')
        expect(p.locator('#later')).to_be_enabled()
        assert positions() == initial
        p.click('#later')
        expect(p.locator('#later')).to_be_disabled()
        assert positions() == initial

    p.click('[data-period=day]')
    expect(cells).to_have_count(30)
    track = p.locator('.curve .chart-switch').bounding_box()
    p.mouse.move(track['x']+27,track['y']+15)
    p.mouse.down()
    p.mouse.move(track['x']+115,track['y']+15,steps=5)
    p.mouse.up()
    expect(p.locator('[data-chart=line]')).to_have_attribute('aria-pressed','true')
    box=p.locator('.trend').bounding_box()
    x,y=box['x']+box['width']*.43,box['y']+box['height']*.43
    p.mouse.move(x,y)
    expect(panel).to_be_visible()
    previous=panel.locator('time').get_attribute('datetime')
    p.mouse.wheel(0,-100)
    expect(cells).to_have_count(24)
    assert cells.nth(int(24*.43)).get_attribute('aria-label').startswith(previous.replace('-','/'))
    expect(p.locator('[data-period=day]')).to_have_attribute('aria-pressed','true')
    expect(p.locator('.earnings-line')).to_be_visible()
    before=cells.last.get_attribute('aria-label')
    p.keyboard.down('Shift')
    p.mouse.wheel(0,-100)
    p.keyboard.up('Shift')
    expect(cells.last).not_to_have_attribute('aria-label',before)
    expect(cells).to_have_count(24)
    shifted = cells.last.get_attribute('aria-label')
    p.click('[data-period=quarter]')
    expect(cells).to_have_count(8)
    p.click('[data-period=day]')
    expect(cells).to_have_count(24)
    expect(cells.last).to_have_attribute('aria-label',shifted)
    p.mouse.move(x,y)
    p.mouse.wheel(100,0)
    expect(cells.last).to_have_attribute('aria-label',before)
    p.mouse.wheel(0,100)
    expect(cells).to_have_count(30)
    p.mouse.move(1,1)
    if p.locator('#period-reset').is_enabled():
        p.click('#period-reset')
    expect(p.locator('#later')).to_be_disabled()
    p.click('[data-chart=bar]')


with browser(False) as p:
    go(p,'earnings')
    snap(p,'period')
    check_earnings(p)
    go(p,'market')
    expect(p.locator('#market-table thead th')).to_have_text(
        ['外观','在售最低','公示数量','在售数量','更新时间','自选'])
    snap(p,'market')
    p.fill('#market-query','飞天舞阙礼盒')
    expect(p.locator('#market-table tbody tr').first.locator('td').nth(2)).to_have_text('—')
    p.fill('#market-query','念头通达礼盒')
    row=p.locator('#market-table [data-open=bundle_89629]')
    expect(row.locator('td').nth(2)).to_have_text('7')
    expect(row.locator('td').nth(3)).to_have_text('2')
    assert '公示测试' in row.locator('td').nth(2).get_attribute('title')
    row.locator('.star').click()
    expect(row.locator('.star')).to_have_attribute('aria-pressed','true')
    row.locator('.product').click()
    p.wait_for_selector('#market-dialog[open] #new-rule')
    dialog = p.get_by_role('dialog', name='念头通达礼盒')
    expect(dialog.locator('.quote-grid dt').nth(1)).to_have_text('公示数量')
    expect(dialog.locator('.quote-grid dd').nth(1)).to_have_text('7')
    expect(dialog.locator('.quote-grid dt').nth(2)).to_have_text('在售数量')
    expect(dialog.locator('.quote-grid dd').nth(2)).to_have_text('2')
    expect(dialog.get_by_role('heading', level=2, name='念头通达礼盒')).to_be_visible()
    expect(dialog.get_by_role('heading', level=3, name='价格预警')).to_be_visible()
    dialog.locator('.price-history').get_by_role('button',name='爱剑三').click()
    chart=dialog.locator('.history-plot')
    expect(chart).to_be_visible()
    expect(dialog.locator('.price-line.carried')).to_have_count(1)
    panel=dialog.locator('.price-popover')
    p.wait_for_timeout(210)
    box=chart.bounding_box()
    for i in (0,15,28,29):
        x=box['x']+box['width']*(93+(763-93)*i/29)/784
        p.mouse.move(x,box['y']+box['height']/2)
        expect(panel).to_be_visible()
        expect(panel.locator('time')).to_have_text(curve[i]['day'].replace('-','/'))
        expect(panel.locator('b')).to_have_text(f"{curve[i]['samples']} 条")
        rect=panel.bounding_box()
        assert rect['x']>=box['x'] and rect['x']+rect['width']<=box['x']+box['width']+1
        assert (rect['x']>x if i<20 else rect['x']+rect['width']<x)
        if i==28:
            expect(panel).to_contain_text('沿用')
    p.mouse.move(1,1)
    expect(panel).not_to_be_visible()
    chart.focus()
    chart.press('ArrowLeft')
    expect(panel).to_contain_text('沿用')
    chart.press('End')
    expect(panel.locator('b')).to_have_text('1 条')
    p.fill('[name=threshold]','3000')
    p.click('#new-rule .btn-primary')
    expect(p.locator('.rule')).to_have_count(1)
    p.select_option('[name=field]','average')
    p.fill('[name=threshold]','1800')
    p.click('#new-rule .btn-primary')
    expect(p.locator('.rule')).to_have_count(2)
    p.wait_for_timeout(2800)
    snap(p,'detail')
    p.locator('[data-enable]').first.uncheck()
    expect(p.locator('.rule').first).to_contain_text('已关闭')
    p.keyboard.press('Escape')
    go(p,'watch')
    expect(p.locator('#watch-table thead')).to_contain_text('参考均价')
    snap(p,'watch')
    go(p,'events')
    expect(p.locator('#events-table tbody tr')).to_have_count(2)
    p.click('#mark-seen')
    expect(p.locator('.dot')).to_have_count(0)
    go(p,'holdings')
    expect(p.locator('#hold-totals')).to_contain_text('总盈亏 · 万宝楼')
    guide = p.locator('#hold-guide')
    expect(guide).to_be_hidden()
    assert '手续费' not in p.inner_text('#panel-holdings')
    snap(p,'holdings')
    p.get_by_role('button', name='计算说明').click()
    expect(guide).to_be_visible()
    expect(guide).to_contain_text('扣除 5% 手续费')
    expect(guide).to_contain_text('成交真实性未独立验证')
    expect(guide).to_contain_text('最早报价')
    assert guide.bounding_box()['y'] >= p.locator('#hold-help').bounding_box()['y'] + 34
    snap(p,'valuation')
    p.keyboard.press('Escape')
    expect(guide).to_be_hidden()
    p.locator('#holdings-table .product').filter(has_text='念头通达礼盒').click()
    expect(p.locator('#market-body tbody tr')).to_have_count(3)
    snap(p,'batches')
    p.keyboard.press('Escape')
    expect(p.locator('[data-tab=catalog], #panel-catalog')).to_have_count(0)
    p.click('#btn-settings')
    p.get_by_role('button', name='道具图标', exact=True).click()
    expect(p.locator('#catalog-count')).to_have_text(f'{len(m.items):,} 件 · {m.icon_count:,} 个图标')
    expect(p.locator('#catalog-version')).to_have_text('V' + m.version)
    snap(p,'sync')
    # 本机接口照常处理请求，隔离实际同步任务，避免在回归测试中访问远端。
    def start(scope, key, manual):
        with m.lock:
            m.running[scope] = '正在连接'
        return {'started': True}
    with patch.object(m, 'start_job', side_effect=start) as job:
        with p.expect_response(lambda r: r.url.endswith('/api/market') and r.request.method == 'POST'):
            p.click('#catalog-refresh')
        expect(p.locator('#catalog-refresh')).to_be_disabled()
        expect(p.locator('#catalog-status')).to_have_text('正在检查更新…')
        job.assert_called_once_with('catalog', None, manual=True)
        with m.lock, m.conn as conn:
            m.running.pop('catalog')
            conn.execute("INSERT OR REPLACE INTO jobs(id,attempt,success,info) VALUES('catalog',?,?,?)",
                         (now, now, '{"added":2,"newIcons":1}'))
        expect(p.locator('#catalog-status')).to_have_text('已同步')
        expect(p.locator('#catalog-added')).to_have_text('2')
        expect(p.locator('#catalog-icons')).to_have_text('1')
        expect(p.locator('#catalog-refresh')).to_be_enabled()
    p.click('[data-pane=appearance]')
    expect(p.locator('#sync-state')).to_be_hidden()
    with m.lock, m.conn as conn:
        conn.execute("UPDATE jobs SET error='OVH 目录同步中，正在使用本地目录' WHERE id='catalog'")
    p.click('[data-pane=catalog]')
    expect(p.locator('#catalog-status')).to_contain_text('道具图标正在同步')
    expect(p.locator('#catalog-refresh')).to_be_enabled()
    p.click('#prefs-close')
    p.set_viewport_size(dict(width=1000,height=640))
    p.evaluate("document.body.classList.toggle('light')")
    for tab in ['market','holdings','earnings','inventory','accounts','transactions','watch']:
        go(p,tab)
        if tab=='market':
            p.fill('#market-query','')
            assert p.locator('#market-table').evaluate('t => t.clientWidth <= t.parentElement.clientWidth')
        if tab=='earnings':
            check_earnings(p)
        snap(p,'small-'+tab)
        assert p.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth')
    with m.lock, m.conn as conn:
        conn.execute("UPDATE jobs SET error='同步失败' WHERE id='catalog'")
    p.click('#btn-settings')
    p.click('[data-pane=catalog]')
    expect(p.locator('#catalog-status')).to_contain_text('仍可使用本地数据')
    expect(p.locator('#catalog-added')).to_have_text('2')
    expect(p.locator('#catalog-refresh')).to_be_enabled()
    assert p.locator('#catalog').evaluate('n => n.scrollWidth <= n.clientWidth')
    snap(p,'small-sync')
    p.keyboard.press('Escape')
    expect(p.locator('#modal-settings')).to_be_hidden()
    print(OUT)
