"""可选的 Edge 分页回归测试。仅使用新建临时目录和模拟数据。"""
from pathlib import Path
import os
import sys
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(directory):
    os.environ['APPDATA'] = directory
    import db
    import server

    assert Path(db.DB_PATH).is_relative_to(directory)
    db.init_db()
    with db.transaction() as c:
        c.executemany("INSERT INTO accounts(account_id,zone,server,role) VALUES(?,'电信区','梦江南','角色')",
                      [(f"甲{n:03d}",) for n in range(201)])
        c.executemany("""INSERT INTO buys(account_id,item,price,qty,server,buy_date)
                         VALUES(1,?,?,5,'梦江南','2026-01-01')""",
                      [(f"库存{n:03d}", n + 1) for n in range(201)] + [('库存000', 1)] * 200)
        c.executemany("""INSERT INTO sales(buy_id,price,qty,sale_date,sale_time)
                         VALUES(?,2,1,'2026-01-02','2026-01-02 10:00:00')""",
                      [(n + 1,) for n in range(201)])
    with server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                page = browser.new_page(viewport={'width': 1000, 'height': 640}, locale='zh-CN')
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.goto(f'http://127.0.0.1:{httpd.server_port}/')
                page.wait_for_selector('html[data-ready=true]')
                exercise(page)
                assert not errors, errors
                browser.close()
        finally:
            httpd.shutdown()
            thread.join()


def exercise(page):
    page.set_default_timeout(4000)
    find = page.locator

    def tab(name):
        page.click(f'[data-tab="{name}"]')
        page.wait_for_selector(f'#panel-{name}:not([inert])')

    def go(table, n, count):
        nav = find(f'#{table}-table-pages')
        nav.locator(f'button[data-page="{n}"][aria-label]').click()
        expect(nav.locator('button[aria-current]')).to_have_text(str(n))
        expect(find(f'#{table}-table tbody tr')).to_have_count(count)

    def reorder(table, source, target):
        headers = find(f'#{table}-table th')
        old = headers.nth(source).inner_text()
        headers.nth(source).drag_to(headers.nth(target))
        expect(headers.nth(target)).to_have_text(old)

    page.select_option('#stats-group', 'item')
    reorder('stats',1,0)
    go('stats', 3, 1)
    expect(find('#stats-table tbody td').first).to_have_text('1')
    page.select_option('#stats-group', 'server')
    expect(find('#stats-table-pages')).to_be_hidden()
    tab('inventory')
    expect(find('#inv-table tbody tr')).to_have_count(100)
    page.click('#inv-table tbody tr:first-child')
    expect(find('#btn-sell')).to_be_enabled()
    go('inv', 3, 1)
    expect(find('#btn-sell')).to_be_disabled()
    expect(find('#inv-table tbody')).to_contain_text('库存200')
    page.click('#inv-th-price button')
    expect(find('#inv-table-pages button[aria-current]')).to_have_text('1')
    page.click('#inv-th-price button')
    expect(find('#inv-table tbody tr').first).to_contain_text('库存200')
    page.fill('#inv-search', '库存000')
    expect(find('#inv-table-pages')).to_be_hidden()
    page.dblclick('#inv-table tbody tr')
    reorder('detail',3,1)
    go('detail', 3, 1)
    expect(find('#detail-table tbody td').first).to_have_text('1')
    page.keyboard.press('Escape')
    page.fill('#inv-search', '')
    page.click('#privacy-toggle')
    page.click('#btn-inv-import')
    with page.expect_file_chooser() as files:
        page.click('#inv-import-menu [data-mode=merge]')
    csv = "道具名称,账号,区服,单价,库存数量\n" + "".join(
        f"预览{n},甲000,梦江南,1,5\n" for n in range(1, 202))
    files.value.set_files(dict(name="分页.csv", mimeType="text/csv", buffer=csv.encode()))
    reorder('preview',1,0)
    go('preview', 3, 1)
    expect(find('#preview-table tbody td').first).to_have_text('预览201')
    expect(find('#preview-table tbody')).to_contain_text('预览201')
    expect(find('#preview-table tbody')).to_contain_text('*'*10)
    expect(find('#preview-table tbody')).not_to_contain_text('甲000')
    page.click('#import-cancel')
    page.click('#privacy-toggle')
    tab('transactions')
    profit=find('#tx-table th[data-order=profit]')
    profit.click()
    expect(find('#tx-table tbody tr').first).to_contain_text('库存000')
    profit.click()
    expect(find('#tx-table tbody tr').first).to_contain_text('库存200')
    profit.click()
    reorder('tx',5,0)
    go('tx', 3, 1)
    page.click('#tx-table tbody tr')
    expect(find('#panel-transactions .toolbar')).not_to_contain_text('回补')
    page.click('#btn-tx-del')
    expect(find('#confirm-message')).to_contain_text('将回补 1 件库存')
    page.click('#confirm-action')
    expect(find('#tx-table-pages button[aria-current]')).to_have_text('2')
    expect(find('#tx-table tbody tr')).to_have_count(100)
    page.click('#undo-action')
    go('tx', 3, 1)
    expect(find('#tx-table tbody')).to_contain_text('库存000')
    tab('accounts')
    reorder('acc',0,3)
    go('acc', 3, 1)
    page.click('#acc-table tbody tr')
    expect(find('#panel-accounts .toolbar')).not_to_contain_text('解除关联')
    page.click('#btn-acc-del')
    expect(find('#confirm-message')).to_contain_text('买入记录会保留，但不再关联此账号')
    page.click('#confirm-action')
    expect(find('#acc-table-pages button[aria-current]')).to_have_text('2')
    page.click('#undo-action')
    go('acc', 3, 1)
    expect(find('#acc-table tbody')).to_contain_text('甲200')
    for width in (390, 768, 1000, 1280):
        page.set_viewport_size({'width': width, 'height': 800})
        assert page.evaluate('document.documentElement.scrollWidth') <= width


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp)
    print('PASS stats / inventory / detail / preview / transactions / accounts')
