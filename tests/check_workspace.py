"""F 版库存工作区。只在临时 APPDATA 建库，使用本机 Edge 检查真实控件和读写。"""
from pathlib import Path
import os
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ITEM = "月影天香礼盒"
ZONE = "电信区"
SERVER = "梦江南"


def seed(db):
    db.init_db()
    a = db.add_account("青禾", ZONE, SERVER, "甲")
    b = db.add_account("照夜", ZONE, SERVER, "乙")
    c = db.add_account("青禾", ZONE, "长安城", "丙")
    db.add_buy(a, ITEM, 999, 1, SERVER, "2026-10-20")
    db.add_buy(a, ITEM, 1200, 2, SERVER, "2026-11-16")
    db.add_buy(a, ITEM, 1275, 2, SERVER, "2026-12-02")
    db.add_buy(b, ITEM, 300, 7, SERVER, "2026-11-01")
    db.add_buy(c, ITEM, 100, 1, "长安城", "2026-12-01")
    db.add_buy(None, ITEM, 700, 3, SERVER, "2026-12-02")
    long_id = db.add_account("长账号1234567890@example.invalid", ZONE, SERVER, "长账号")
    db.add_buy(long_id, "长名称道具（白）·测试款", 989578.25, 521, SERVER, "2026-12-02")
    db.sell_fifo(ITEM, SERVER, 1400, 2, "2026-12-03", account_id=a)
    db.sell_fifo(ITEM, "长安城", 150, 1, "2026-12-03", account_id=c)
    with db.transaction() as conn:
        conn.executemany("""INSERT INTO buys(item,account_id,price,qty,server,buy_date)
                            VALUES(?,?,?,?,?,'2026-01-01')""",
                         [("同日批次", a, i + .005, 1, SERVER) for i in range(201)] +
                         [(f"蓝色礼盒{i:03d}", a, i + .01, 1, SERVER) for i in range(146)])
    return a


def run(folder):
    os.environ["APPDATA"] = folder
    import db
    import server

    assert Path(db.DB_PATH).is_relative_to(folder)
    account = seed(db)
    blocked = threading.Event()
    slow = threading.Event()
    release = threading.Event()

    class Handler(server.Handler):
        def do_GET(self):
            url = urlparse(self.path)
            if (url.path == "/api/buys" and slow.is_set() and
                    parse_qs(url.query).get("account_id") == [str(account)]):
                blocked.set()
                release.wait(timeout=3)
            try:
                super().do_GET()
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

    with server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                p = browser.new_page(viewport=dict(width=1280, height=820), locale="zh-CN")
                errors = []
                network = []
                p.set_default_timeout(4500)
                p.on("pageerror", lambda e: errors.append(str(e)))
                p.on("request", lambda request: network.append(urlparse(request.url).path))
                p.goto(f"http://127.0.0.1:{http.server_port}/")
                p.wait_for_selector("html[data-ready=true]")
                assert not any(x in network for x in ["/api/buys", "/api/inventory", "/api/meta"])
                check_pickers(p)
                check_details(p, network, slow, blocked, release)
                assert not errors, errors
                browser.close()
        finally:
            release.set()
            http.shutdown()
            thread.join()


def test_menu(p, selector):
    control = p.locator(selector)
    control.click()
    assert control.evaluate("""e=>{
      const menu=getComputedStyle(e,'::picker(select)');
      return e.matches(':open') && getComputedStyle(e).outlineStyle==='none'
        && menu.borderRadius==='10px' && menu.paddingTop==='6px'
        && menu.backgroundColor===getComputedStyle(document.body).getPropertyValue('--panel2').trim()
          .replace(/#(..)(..)(..)/,(_,r,g,b)=>'rgb('+[r,g,b].map(x=>parseInt(x,16)).join(', ')+')');
    }"""), selector
    p.keyboard.press("Escape")
    assert not control.evaluate("e=>e.matches(':open')")


def check_pickers(p):
    find = p.locator
    expect(find("select")).to_have_count(10)
    expect(find("#new-rule select")).to_have_count(2)
    test_menu(p, "#stats-group")
    p.click("#btn-settings")
    p.click('[data-theme="light"]')
    p.keyboard.press("Escape")
    p.click("[data-tab=accounts]")
    p.click("#btn-acc-add")
    test_menu(p, "#acc-zone")
    p.select_option("#acc-zone", ZONE)
    test_menu(p, "#acc-server")
    p.keyboard.press("Escape")
    p.click("#btn-acc-import")
    expect(find("#acc-import-menu")).to_be_visible()
    p.keyboard.press("ArrowDown")
    expect(find("#acc-import-menu .menu-item").first).to_be_focused()
    p.keyboard.press("Escape")
    expect(find("#acc-import-menu")).to_be_hidden()
    expect(find("#btn-acc-import")).to_be_focused()
    p.click("[data-tab=inventory]")
    p.wait_for_selector("#panel-inventory:not([inert])")
    test_menu(p, "#inv-account")
    test_menu(p, "#inv-server")
    p.click("#inv-search")
    assert find("#inv-search").evaluate("""e=>e.matches(':focus') &&
        getComputedStyle(e).outlineStyle==='none' && getComputedStyle(e).boxShadow==='none'""")
    p.keyboard.press("Tab")
    expect(find("#inv-account")).to_be_focused()
    assert find("#inv-account").evaluate("e=>getComputedStyle(e).outlineStyle==='solid'")
    p.click("#btn-buy")
    assert find("#buy-item").evaluate("e=>getComputedStyle(e).outlineStyle==='none'")
    test_menu(p, "#buy-account")
    p.select_option("#buy-account", "青禾")
    expect(find("#buy-account selectedcontent")).to_have_text("青禾")
    test_menu(p, "#buy-zone")
    test_menu(p, "#buy-server")
    p.fill("#buy-item", "蓝色")
    expect(find("#item-list [role=option]")).to_have_count(60)
    p.keyboard.press("ArrowDown")
    p.keyboard.press("Enter")
    expect(find("#buy-item")).to_have_value("蓝色礼盒000")
    expect(find("#item-menu")).to_be_hidden()
    p.fill("#buy-item", "礼盒14")
    find("#item-list [role=option]").last.click()
    expect(find("#buy-item")).to_have_value("蓝色礼盒145")
    p.fill("#buy-item", "蓝色")
    p.keyboard.press("Escape")
    expect(find("#modal-buy")).to_be_visible()
    expect(find("#item-menu")).to_be_hidden()
    p.fill("#buy-item", "全新道具")
    expect(find("#item-menu")).to_be_hidden()
    p.keyboard.press("Escape")
    for width in (390, 768, 1000, 1280, 1440):
        p.set_viewport_size(dict(width=width, height=700))
        p.click("#btn-inv-import")
        box = find("#inv-import-menu").bounding_box()
        assert 0 <= box["x"] <= width - box["width"] and 0 <= box["y"] <= 700 - box["height"]
        assert p.evaluate("""()=>{const q=s=>document.querySelector(s).getBoundingClientRect();
          return q('#btn-inv-import').bottom<=q('#inv-search').top && q('#inv-search').bottom<=q('#inv-table').top &&
                 document.documentElement.scrollWidth<=innerWidth}"""), width
        p.keyboard.press("Escape")
    print("PASS selectors, menu keys, text and focus, candidates, viewport changes")


def check_details(p, network, slow, blocked, release):
    find = p.locator
    cards = find(".batch-card")
    a = find('tr[data-account="青禾"][data-server="梦江南"]')
    b = find('tr[data-account="照夜"]')
    c = find('tr[data-account="青禾"][data-server="长安城"]')
    unassigned = find('tr[data-account=""]')
    toggle = find("#batch-toggle")
    expect(find("#batch-message")).to_contain_text("选择一行")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    assert "/api/buys" not in network
    p.fill("#inv-search", ITEM)
    expect(find("#inv-table tbody tr")).to_have_count(3)
    slow.set()
    a.click()
    assert blocked.wait(timeout=2)
    b.click()
    expect(cards).to_have_count(1)
    release.set()
    slow.clear()
    p.wait_for_timeout(100)
    expect(find("#batch-account")).to_have_text("照夜")
    expect(cards.first).to_contain_text("300.00")
    b.dblclick()
    expect(find("#detail-table tbody tr")).to_have_count(1)
    expect(find("#modal-detail")).to_be_visible()
    p.keyboard.press("Escape")
    expect(c).to_have_count(0)
    unassigned.click()
    expect(find("#batch-account")).to_have_text("未关联账号")
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("700.00")
    a.click()
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("2026-11-16")
    expect(cards.first).to_contain_text("1,200.00")
    expect(cards.last).to_contain_text("1,275.00")
    expect(find("#batch-cost")).to_have_text("3,750.00")
    expect(find("#batch-qty")).to_have_text("3 件")
    expect(find("#batch-price")).to_have_text("1,250.00")
    for width in (1000, 1280, 1440):
        p.set_viewport_size(dict(width=width, height=750))
        assert find("#batch-server").bounding_box()["x"] == find("#batch-price").bounding_box()["x"]
        assert find("#inv-table").evaluate("e=>e.parentElement.scrollWidth<=e.parentElement.clientWidth")
    a.dblclick()
    expect(find("#detail-table tbody tr")).to_have_count(2)
    expect(find("#detail-title")).to_contain_text("青禾")
    p.keyboard.press("Escape")
    cards.first.click()
    expect(find("#buy-account")).to_be_disabled()
    expect(find("#buy-account selectedcontent")).to_have_text("青禾")
    expect(find("#buy-date")).to_have_value("2026-11-16")
    p.keyboard.press("Escape")
    cards.last.click()
    expect(find("#buy-account")).to_be_enabled()
    p.fill("#buy-price", "1300")
    p.click("#btn-buy-save")
    expect(find("#batch-cost")).to_have_text("3,800.00")
    expect(cards.last).to_contain_text("1,300.00")
    p.click("#undo-action")
    expect(find("#batch-cost")).to_have_text("3,750.00")
    expect(cards.last).to_contain_text("1,275.00")
    p.click("#btn-sell")
    tax = find("#sell-tax")
    before = tax.is_checked()
    tax.click()
    assert before != tax.is_checked() and tax.evaluate("e=>getComputedStyle(e).outlineStyle==='none'")
    p.keyboard.press("Escape")
    p.fill("#inv-search", "同日批次")
    expect(find("#batch-summary")).to_be_hidden()
    p.click("#inv-table tbody tr")
    expect(cards).to_have_count(100)
    expect(cards.first).to_contain_text("0.005")
    p.click('#batch-list-pages [aria-label="第 3 页"]')
    expect(cards).to_have_count(1)
    expect(cards.first).to_contain_text("200.005")
    p.fill("#inv-search", "长名称道具")
    p.click("#inv-table tbody tr")
    expect(find("#batch-price")).to_have_text("989,578.25")
    assert find("#batch-price").bounding_box()["height"] <= 22
    assert find("#batch-server").bounding_box()["x"] == find("#batch-price").bounding_box()["x"]
    toggle.click()
    expect(find("#batch-info")).to_be_hidden()
    p.reload()
    p.wait_for_selector("html[data-ready=true]")
    p.click("[data-tab=inventory]")
    p.wait_for_selector("#panel-inventory:not([inert])")
    p.fill("#inv-search", ITEM)
    expect(find("#inv-table tbody tr")).to_have_count(3)
    before = network.count("/api/buys")
    a.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    assert network.count("/api/buys") == before
    toggle.click()
    expect(cards).to_have_count(2)
    expect(find("#batch-cost")).to_have_text("3,750.00")
    p.click("[data-tab=accounts]")
    p.wait_for_selector("#panel-accounts:not([inert])")
    p.click("[data-tab=inventory]")
    p.wait_for_selector("#panel-inventory:not([inert])")
    expect(find("#batch-message")).to_contain_text("选择一行")
    print("PASS account isolation, slow responses, history, edit/undo, 201 batches, collapse and reload")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(folder)

