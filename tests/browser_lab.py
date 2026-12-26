"""独立验收环境。只给测试进程分配一个新 APPDATA，页面只可访问当前本机端口。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from threading import Thread
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT
OUT = ROOT / "evidence" / ("web-" + uuid4().hex[:9])
OUT.mkdir(parents=True)
os.environ["APPDATA"] = str(OUT)
sys.path.insert(0, str(APP))
import db
import item_art
import server

assert Path(db.DB_PATH).parent == OUT / 'GameLedger'


def settle(p):
    p.wait_for_function("""() => [...document.querySelectorAll('img[data-art]')].every(e => e.complete && e.naturalWidth > 0)""")
    p.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")


def snap(p, name):
    settle(p)
    p.screenshot(path=str(OUT / (name + ".png")), animations="disabled")


def inventory(p, item, account, server):
    return p.locator(f'#inv-table tr[data-item="{item}"][data-account="{account}"][data-server="{server}"]')


def summary(p, item):
    return p.locator('#stats-table tbody tr').filter(has=p.get_by_text(item, exact=True)).locator('.item-art')


def choose(p, icon):
    p.locator(f'#art-list [data-icon="{icon}"]').first.click()
    expect(p.locator('#modal-art')).not_to_be_visible()
    settle(p)


def go(p, tab):
    p.click(f'[data-tab="{tab}"]')
    p.wait_for_selector(f'#panel-{tab}:not([inert]):not(.hidden)')
    settle(p)


@contextmanager
def browser(seed=True):
    print("QA", OUT.name, flush=True)
    if seed:
        # 只在测试目录按用例创建记录。正式程序无样例初始化入口。
        assert Path(db.DB_PATH).resolve().is_relative_to(OUT) and not Path(db.DB_PATH).exists()
        db.init_db()
        a = db.add_account('青禾', '电信区', '梦江南', '甲')
        b = db.add_account('照夜', '电信区', '梦江南', '乙')
        c = db.add_account('青禾', '电信区', '长安城', '丙')
        for account, item, price in [(a,'云旌望捷·衣',355), (a,'云旌望捷·衣',359),
                (b,'鹤影天青礼盒',480), (c,'狐金',380), (a,'飞天盒',399),
                (a,'短褐狂裘·左',200), (b,'短褐狂裘·左',220)]:
            db.add_buy(account, item, price, 4, '长安城' if account==c else '梦江南', '2026-01-01')
        db.sell_fifo('鹤影天青礼盒','梦江南',500,1,'2026-01-02',account_id=b)
        db.sell_fifo('狐金','长安城',400,1,'2026-01-02',account_id=c)
        for account, icon in [('青禾',13135),('照夜',13140)]:
            item_art.choose(dict(item='短褐狂裘·左', account=account, server='梦江南', label='短褐狂裘·左', icon=icon))
    with server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        host = f'http://127.0.0.1:{http.server_port}'
        errors, requests, remote = [], [], []
        def guard(route):
            if route.request.url.startswith((host + '/', 'data:')):
                route.continue_()
            else:
                remote.append(route.request.url)
                route.abort()
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch(channel='msedge', headless=True, args=['--disable-background-networking'])
                c = b.new_context(viewport=dict(width=1280, height=820), locale='zh-CN', service_workers='block')
                c.route('**/*', guard)
                p = c.new_page()
                p.set_default_timeout(5200)
                p.on('pageerror', lambda error: errors.append(str(error)))
                p.on('request', lambda r: requests.append((r.method, r.url[len(host):].split('?')[0])))
                p.on('response', lambda r: errors.append(str(r.status) + ' ' + r.url) if r.status >= 400 else None)
                try:
                    p.goto(host + '/')
                    p.wait_for_selector('html[data-ready=true]')
                    settle(p)
                    yield p
                    assert not errors, errors
                    assert not remote, remote
                    assert Path(db.DB_PATH).resolve().is_relative_to(OUT)
                    print('PASS 无外部请求，无页面异常，仅使用测试账本', flush=True)
                except Exception:
                    p.screenshot(path=str(OUT / 'failure.png'))
                    print('errors', errors, 'remote', remote)
                    print('toast', p.locator('#toast').text_content())
                    raise
                finally:
                    (OUT/'network.json').write_text(json.dumps(dict(requests=requests, remote=remote, errors=errors),
                        ensure_ascii=False, indent=2), 'utf8')
                    b.close()
        finally:
            http.shutdown()
            thread.join()


if __name__ == '__main__':
    with browser() as p:
        p.select_option('#stats-group', 'item')
        snap(p, "stats")
        summary(p, '短褐狂裘·左').click()
        snap(p, "contexts")
        p.locator('[data-context]').last.click()
        snap(p, "choose")
        p.keyboard.press('Escape')
        go(p, 'inventory')
        inventory(p, '云旌望捷·衣', '青禾', '梦江南').click()
        p.wait_for_selector('.batch-card')
        snap(p, "inventory")
        p.click('#btn-buy')
        p.fill('#buy-item', '狐金')
        snap(p, "buy")
        p.click('#item-keep')
        expect(p.locator('#buy-price')).to_be_focused()
        p.keyboard.press('Escape')
        go(p,'transactions')
        snap(p, "sales")
        p.click('#btn-settings')
        p.click('[data-theme=dark]')
        p.keyboard.press('Escape')
        go(p, 'inventory')
        snap(p, 'dark')
        inventory(p, '飞天盒', '青禾', '梦江南').locator('.item-art').click()
        snap(p, 'choose-dark')

