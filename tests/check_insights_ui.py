"""使用隔离示例账本和固定行情验证周期、持仓和自选状态。"""
from pathlib import Path
from datetime import date, timedelta
import calendar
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
                   trend=curve,average=150000, high=165000, bottom=135000, samples=2,
                   provider='本地测试', quoted=now, listingTime=now, referenceTime=now)})
with m.conn as conn:
    conn.execute('INSERT INTO jobs(id,attempt,success) VALUES(?,?,?)', ('detail:' + key,now,now))
today = date.today()
days = calendar.monthrange(today.year,today.month)[1]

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
    expect(cells).to_have_count(days)
    initial = positions()
    for period, count in [('week',7),('day',1),('quarter',3),('month',days)]:
        p.click('[data-period='+period+']')
        expect(cells).to_have_count(count)
        expect(p.locator('#later')).to_be_disabled()
        assert positions() == initial
        expect(panel).to_be_hidden()
        box = p.locator('.trend').bounding_box()
        for i, fx, fy in [(0,.2,.1), (0,.7,.6), (count-1,.95,.96)]:
            cell = cells.nth(i)
            stamp, profit = cell.get_attribute('aria-label').split('　')
            assert len(stamp) == (7 if period == 'quarter' else 10)
            x = box['x'] + box['width'] * (i + fx) / count
            y = box['y'] + box['height'] * fy
            p.mouse.move(x,y)
            expect(panel).to_be_visible()
            expect(panel.locator('time')).to_have_text(stamp.replace('-', '/'))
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
            expect(panel.locator('time')).to_have_attribute('datetime', cells.nth(1).get_attribute('aria-label')[:10])
            p.keyboard.press('Escape')
            expect(panel).to_be_hidden()
        p.click('#earlier')
        expect(p.locator('#later')).to_be_enabled()
        assert positions() == initial
        p.click('#later')
        expect(p.locator('#later')).to_be_disabled()
        assert positions() == initial


with browser(False) as p:
    go(p,'earnings')
    snap(p,'period')
    check_earnings(p)
    go(p,'market')
    expect(p.locator('#market-table thead th')).to_have_text(
        ['外观','最低挂牌价','公示数量','在售数量','更新时间','自选'])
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
    expect(p.locator('#watch-table thead')).to_contain_text('爱剑三 30 日参考均价')
    snap(p,'watch')
    go(p,'events')
    expect(p.locator('#events-table tbody tr')).to_have_count(2)
    p.click('#mark-seen')
    expect(p.locator('.dot')).to_have_count(0)
    go(p,'holdings')
    expect(p.locator('#hold-totals')).to_contain_text('爱剑三 30 日参考均价估值')
    expect(p.locator('#panel-holdings')).to_contain_text('已核实成交均价暂缺')
    snap(p,'holdings')
    p.locator('#holdings-table .product').filter(has_text='念头通达礼盒').click()
    expect(p.locator('#market-body tbody tr')).to_have_count(3)
    snap(p,'batches')
    p.keyboard.press('Escape')
    go(p,'catalog')
    snap(p,'sync')
    p.set_viewport_size(dict(width=1000,height=640))
    p.evaluate("document.body.classList.toggle('light')")
    for tab in ['market','holdings','earnings','inventory','accounts','transactions','watch','catalog']:
        go(p,tab)
        if tab=='market':
            p.fill('#market-query','')
            assert p.locator('#market-table').evaluate('t => t.clientWidth <= t.parentElement.clientWidth')
        if tab=='earnings':
            check_earnings(p)
        snap(p,'small-'+tab)
        assert p.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth')
    print(OUT)
