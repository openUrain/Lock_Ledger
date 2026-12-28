"""在隔离账本里验证账号默认区服和买入表单。"""
from browser_lab import browser, db, go, expect, inventory, snap

db.init_db()
aid = db.add_account('青禾', '电信区', '梦江南', '青禾一')
db.add_account('青禾', '双线区', '天鹅坪', '青禾二')
db.add_account('月白', '电信区', '梦江南', '月白一')
db.add_account('照夜', '电信区', '唯我独尊', '照夜一')
db.add_buy(aid, '念头通达礼盒', 90, 3, '梦江南', '2026-01-01')


def star(page, role):
    return page.locator('#acc-table tbody tr').filter(has_text=role).get_by_role('button')


with browser(False) as p:
    go(p, 'accounts')
    expect(star(p, '月白一')).to_have_attribute('aria-pressed', 'true', timeout=1200)
    expect(star(p, '青禾一')).to_have_attribute('aria-pressed', 'false')
    star(p, '青禾一').click()
    expect(star(p, '青禾一')).to_have_attribute('aria-pressed', 'true')
    star(p, '青禾二').click()
    expect(star(p, '青禾一')).to_have_attribute('aria-pressed', 'false')
    expect(star(p, '青禾二')).to_have_attribute('aria-pressed', 'true')
    expect(star(p, '月白一')).to_have_attribute('aria-pressed', 'true')
    expect(p.locator('#acc-table tr.selected')).to_have_count(0)
    for width in (1000, 1280):
        p.set_viewport_size({'width':width, 'height':720})
        positions = p.locator('#acc-table tbody tr').evaluate_all('''rows => rows.map(row => {
            const button = row.querySelector('button').getBoundingClientRect();
            const tag = row.querySelector('[data-server-tag]').getBoundingClientRect();
            return [button.right, button.left - tag.right, tag.height];
        })''')
        assert len(set(x for x, gap, height in positions)) == 1, positions
        assert all(gap >= 16 and height <= 27 for x, gap, height in positions), positions
    snap(p, 'stars')

with browser(False) as p:
    go(p, 'accounts')
    expect(star(p, '青禾二')).to_have_attribute('aria-pressed', 'true')
    expect(star(p, '月白一')).to_have_attribute('aria-pressed', 'true')

    go(p, 'inventory')
    p.click('#btn-buy')
    p.select_option('#buy-account', '青禾')
    expect(p.locator('#buy-zone')).to_have_value('双线区', timeout=1400)
    expect(p.locator('#buy-server')).to_have_value('天鹅坪')
    p.select_option('#buy-zone', '电信区')
    expect(p.locator('#buy-server')).to_have_value('梦江南')
    p.select_option('#buy-account', '月白')
    expect(p.locator('#buy-zone')).to_have_value('电信区')
    expect(p.locator('#buy-server')).to_have_value('梦江南')
    p.select_option('#buy-account', '青禾')
    expect(p.locator('#buy-server')).to_have_value('天鹅坪')
    snap(p, 'fill')
    p.keyboard.press('Escape')
    inventory(p, '念头通达礼盒', '青禾', '梦江南').click()
    for action in ('#btn-buy', '#btn-inv-edit'):
        p.click(action)
        expect(p.locator('#buy-zone')).to_have_value('电信区')
        expect(p.locator('#buy-server')).to_have_value('梦江南')
        p.keyboard.press('Escape')
