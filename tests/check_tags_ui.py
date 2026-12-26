"""隔离的区服标记、右键和明细时序验收。"""
from browser_lab import OUT, browser, db, expect, go, inventory, settle, snap
import json


def choose(p, target, tone):
    target.click(button="right")
    expect(p.locator('#context-menu')).to_be_visible()
    expect(p.locator('#context-menu [role=menuitemradio]')).to_have_count(20)
    if tone:
        p.click('#context-menu button[data-tone="'+tone+'"]')
    else:
        p.click('#context-menu button:last-child')
    expect(p.locator('#context-menu')).to_have_count(0)
    if tone:
        expect(target).to_have_attribute('data-tone',tone)
    else:
        expect(target).not_to_have_attribute('data-tone','sky')


def labels(p):
    go(p,'inventory')
    costume=inventory(p,'云旌望捷·衣','青禾','梦江南')
    a=costume.locator('.server-tag')
    b=inventory(p,'鹤影天青礼盒','照夜','梦江南').locator('.server-tag')
    c=inventory(p,'狐金','青禾','长安城').locator('.server-tag')
    expect(p.locator('.server-tag[data-tone]')).to_have_count(0)
    a.click()
    expect(p.locator('#inv-table tr.selected')).to_have_attribute('data-item','云旌望捷·衣')
    expect(p.locator('#batch-list .batch-card')).to_have_count(2)
    a.click(button='right')
    expect(p.locator('#context-menu button:last-child')).to_be_disabled()
    p.keyboard.press('Escape')
    choose(p,b,'sky')
    expect(a).to_have_attribute('data-tone','sky')
    expect(p.locator('#inv-table tr.selected')).to_have_attribute('data-item','云旌望捷·衣')
    expect(p.locator('#batch-server')).to_have_text('梦江南')
    expect(p.locator('#batch-info .server-tag')).to_have_count(0)
    assert not c.get_attribute('data-tone')
    expect(p.locator('#undo-label')).to_have_text('修改成功')
    choose(p,c,'rose')
    p.click('#undo-action')
    expect(p.locator('#undo-label')).to_have_text('已撤销')
    expect(c).not_to_have_attribute('data-tone','rose')
    expect(a).to_have_attribute('data-tone','sky')
    choose(p,c,'rose')
    p.locator('#inv-table tbody').focus()
    p.keyboard.press('Shift+F10')
    expect(p.locator('#context-menu button[aria-checked=true]')).to_have_attribute('data-tone','sky')
    p.keyboard.press('ArrowDown')
    p.keyboard.press('Enter')
    expect(a).to_have_attribute('data-tone','pink')
    p.click('#undo-action')
    expect(a).to_have_attribute('data-tone','sky')
    expect(p.locator('#inv-table tr.selected')).to_have_attribute('data-item','云旌望捷·衣')
    a.click(button='right')
    p.hover('#context-menu [data-tone=mint]')
    snap(p,'标签菜单')
    p.keyboard.press('Escape')
    snap(p,'区服标签')
    a.dblclick()
    expect(p.locator('#modal-detail[open]')).to_be_visible()
    expect(p.locator('dialog .server-tag')).to_have_count(0)
    p.keyboard.press('Escape')
    data=[]
    for mode in ['light','dark']:
        if mode=='dark':
            p.click('#btn-settings')
            p.click('[data-theme="dark"]')
            p.keyboard.press('Escape')
        for tone in db.TAG_COLORS:
            if a.get_attribute('data-tone')!=tone: choose(p,a,tone)
            measure=a.evaluate(r"""e=>{
              const lum=v=>{
                const x=v.match(/[\d.]+/g).map(n=>+n/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
                return .2126*x[0]+.7152*x[1]+.0722*x[2];
              };
              const s=getComputedStyle(e), f=lum(s.color),b=lum(s.backgroundColor);
              return {contrast:(.05+Math.max(f,b))/(.05+Math.min(f,b)),tag:e.offsetWidth,cell:e.parentNode.offsetWidth,
                top:parseFloat(s.paddingTop),left:parseFloat(s.paddingLeft),height:e.closest('tr').offsetHeight};
            }""")
            assert measure['contrast']>=4.5 and measure['left']>=8 and measure['top']>=3,measure
            assert measure['tag']<measure['cell'] and measure['height']<=48,measure
            data.append(dict(mode=mode,tone=tone,**measure))
        if mode=='dark':
            p.set_viewport_size(dict(width=1000,height=640))
            a.click(button='right')
            box=p.locator('#context-menu').bounding_box()
            assert box['y']>=8 and box['height']+box['y']<=632
            snap(p,'深色标签')
            p.keyboard.press('Escape')
            p.set_viewport_size(dict(width=1280,height=820))
    (OUT/'colors.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
    print("PASS 20 色 × 2 主题，文字最小对比度",round(min(r['contrast'] for r in data),2),flush=True)
    choose(p,b,'sky')
    for tab,table,tone in [('transactions','tx','mint'),('accounts','acc','orange'),('stats','stats','violet')]:
        go(p,tab)
        if tab=='stats':
            for g in ['account','item','server']:
                p.select_option('#stats-group',g)
                if g!='server':
                    expect(p.locator('#stats-table .server-tag')).to_have_count(0)
        target=p.locator(f'#{table}-table .server-tag[data-server-tag="梦江南"]').first
        expect(target).to_be_visible()
        target.click()
        expect(p.locator('#'+table+'-table tr.selected')).to_have_count(1)
        choose(p,target,tone)
        expect(a).to_have_attribute('data-tone',tone)
        assert db.server_tags()=={'梦江南':tone,'长安城':'rose'}
        assert not p.locator('.server-tag:not(td > .server-tag), td[data-tone], tr[data-tone],select [data-tone]').count()
        snap(p,tab+'-标签')
    p.reload()
    p.wait_for_selector("html[data-ready=true]")
    go(p,'inventory')
    expect(a).to_have_attribute('data-tone','violet')
    choose(p,a,'sky')
    choose(p,a,None)
    expect(b).not_to_have_attribute('data-tone','sky')
    p.click('#undo-action')
    expect(a).to_have_attribute('data-tone','sky')
    expect(b).to_have_attribute('data-tone','sky')
    print("PASS 四处区服列右键、跨账号、不同服隔离、选中、撤销、清除、刷新与键盘",flush=True)


def batch(p):
    go(p,'inventory')
    a=inventory(p,'云旌望捷·衣','青禾','梦江南')
    b=inventory(p,'鹤影天青礼盒','照夜','梦江南')
    c=inventory(p,'狐金','青禾','长安城')
    p.evaluate("""()=>{
        window.flashes=[];
        const msg=document.querySelector('#batch-message'), list=document.querySelector('#batch-list');
        new MutationObserver(changes=>{
          for (const m of changes) {
            for(const node of m.addedNodes) if(node.textContent.includes('正在读取批次')) flashes.push('text');
            if(m.target===list && list.classList.contains('waiting')) flashes.push(performance.now()-window.begun);
          }
        }).observe(document.querySelector('#batch-info'),{attributes:true,subtree:true,childList:true});
        const real=window.fetch;
        window.fetch=async function(path,opts){
          if(!String(path).startsWith('/api/buys?')||!window.slow)return real(path,opts);
          window.begun=performance.now();
          const ms=window.slow;
          const resp=await real(path,{...opts,signal:undefined});
          await new Promise(r=>setTimeout(r,ms));
          return resp;
        };
    }""")
    for row in (b,c,a,b,c,a):
        row.click()
        p.wait_for_selector('#batch-list:not([aria-busy]) .batch-card')
    assert p.evaluate('flashes')==[]
    p.evaluate("window.slow=660")
    b.click()
    p.wait_for_timeout(95)
    assert not p.locator('#batch-list.waiting, #batch-list .batch-card, #batch-message:visible').count()
    p.wait_for_selector('#batch-list.waiting')
    value=p.evaluate('flashes[0]')
    assert value>=249,value
    assert not p.locator('#batch-list .batch-card, #batch-message:visible').count()
    snap(p,'慢读取')
    p.evaluate("window.slow=0")
    c.click()
    expect(p.locator('#batch-server')).to_have_text('长安城')
    expect(p.locator('#batch-list')).to_contain_text('380')
    p.wait_for_timeout(750)
    expect(p.locator('#batch-list')).to_contain_text('380')
    expect(p.locator('#batch-list.waiting')).to_have_count(0)
    assert 'text' not in p.evaluate("flashes")
    p.evaluate("window.slow=460")
    b.click()
    p.click('#batch-toggle')
    a.click()
    p.wait_for_timeout(500)
    p.evaluate("window.slow=0")
    p.click('#batch-toggle')
    expect(p.locator('#batch-list .batch-card')).to_have_count(2)
    expect(p.locator('#batch-list')).to_contain_text('355')
    print("PASS 快速 6 次无占位，慢切首次占位", round(value,1),"ms，乱序及收起展开未串批次",flush=True)


if __name__=="__main__":
    with browser() as page:
        before=db.stats_overview()
        labels(page)
        batch(page)
        assert before==db.stats_overview()
