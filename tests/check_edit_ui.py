"""使用模拟剪贴板和测试数据，不接触 Windows 剪贴板。"""
from browser_lab import browser, expect, go, snap, OUT


def test(p):
    p.evaluate("""()=>{
      window.cb={reads:0,value:'狐金',writes:[],commands:[]};
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
        readText:async()=>{cb.reads++;return cb.value},
        writeText:async text=>{cb.writes.push(text)},
      }});
      const real=document.execCommand.bind(document);
      document.execCommand=(cmd,...rest)=>{
        cb.commands.push(cmd);
        if(!['copy','cut'].includes(cmd)) return real(cmd,...rest);
        const input=document.activeElement;
        cb.writes.push(input.value.slice(input.selectionStart,input.selectionEnd));
        if(cmd==='cut')return real('delete');
        return true;
      };
    }""")
    def item(name):
        return p.locator('#context-menu button').filter(has_text=name)
    def run(name):
        item(name).click()
        expect(p.locator('#context-menu')).to_have_count(0)
    def show(target):
        target.click(button='right',position=dict(x=11,y=14))
        expect(p.locator('#context-menu[data-kind=edit]')).to_be_visible()
        expect(target).to_be_focused()
        assert target.evaluate('el=>getComputedStyle(el).outlineStyle')=='none'
    go(p,'inventory')
    search=p.locator('#inv-search')
    show(search)
    assert p.evaluate('cb.reads')==0
    expect(item('复制')).to_be_disabled()
    expect(item('粘贴')).to_be_enabled()
    run('粘贴')
    expect(search).to_have_value('狐金')
    expect(p.locator('#inv-table tr[data-item]')).to_have_count(1)
    assert p.evaluate('cb.reads')==1
    show(search)
    run('撤销')
    expect(search).to_have_value('')
    show(search)
    run('重做')
    expect(search).to_have_value('狐金')
    show(search)
    run('全选')
    assert search.evaluate("e=>[e.selectionStart,e.selectionEnd]")==[0,2]
    show(search)
    run('复制')
    assert p.evaluate('cb.writes')==['狐金']
    show(search)
    run('剪切')
    expect(search).to_have_value('')
    show(search)
    p.keyboard.press('Escape')
    expect(p.locator('#context-menu')).to_have_count(0)
    p.click('#btn-buy')
    name=p.locator('#buy-item')
    price=p.locator('#buy-price')
    name.fill('飞天')
    expect(p.locator('#item-menu')).to_be_visible()
    name.select_text()
    show(name)
    expect(p.locator('#item-menu')).not_to_be_visible()
    item('粘贴').hover()
    snap(p,'输入菜单')
    run('粘贴')
    expect(name).to_have_value('狐金')
    expect(p.locator('#item-menu')).to_be_visible()
    show(name)
    p.keyboard.press('Escape')
    expect(p.locator('#modal-buy[open]')).to_be_visible()
    price.fill('')
    p.evaluate("cb.value='55.75'")
    show(price)
    run('粘贴')
    expect(price).to_have_value('55.75')
    date=p.locator('#buy-date')
    p.evaluate("cb.value='2026-02-28'")
    show(date)
    run('粘贴')
    expect(date).to_have_value('2026-02-28')
    p.evaluate("cb.value='2026-02-30'")
    show(date)
    run('粘贴')
    expect(date).to_have_value('2026-02-28')
    p.evaluate("cb.value='模拟备注'")
    remark=p.locator('#buy-remark')
    remark.focus()
    p.keyboard.press('Shift+F10')
    expect(p.locator('#context-menu')).to_be_visible()
    expect(item('撤销')).to_be_disabled()
    expect(p.locator('#context-menu .current')).to_have_text('粘贴Ctrl+V')
    p.keyboard.press('Enter')
    expect(remark).to_have_value('模拟备注')
    expect(price).to_have_value('55.75')
    remark.select_text()
    show(remark)
    run("删除")
    expect(remark).to_have_value('')
    p.keyboard.press('Escape')
    p.locator('#inv-table .item-art').first.click()
    field=p.locator('#art-search')
    show(field)
    p.keyboard.press('Escape')
    expect(p.locator('#modal-art[open]')).to_be_visible()
    p.keyboard.press('Escape')
    expect(p.locator('#undo-action')).not_to_be_visible()
    p.click('#btn-inv-import')
    expect(p.locator('#inv-import-menu')).to_be_visible()
    show(search)
    expect(p.locator('#inv-import-menu')).not_to_be_visible()
    p.click('#inv-th-account')
    expect(p.locator('#context-menu')).to_have_count(0)
    print('PASS 文本、选区、数字、日期、编辑撤销重做、键盘、模态框与菜单互斥，仅读模拟剪贴板',flush=True)


if __name__=='__main__':
    with browser() as p:
        test(p)
