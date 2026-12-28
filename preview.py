"""独立预览入口。示例流水只在首次运行时创建，全部数据保存在程序旁。"""
from datetime import date, timedelta
from pathlib import Path
import json
import sys

import db
import window_host


def sample(path):
    directory = path.parent
    db.BASE_DIR = str(directory)
    db.DB_PATH = str(path)
    db.init_db()
    with db.transaction() as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS preview_meta(initialized INTEGER PRIMARY KEY)')
        if conn.execute('SELECT 1 FROM preview_meta').fetchone():
            return
        conn.execute('INSERT INTO preview_meta VALUES(1)')
        if conn.execute('SELECT 1 FROM accounts').fetchone():
            return
        from transactions import save_buy, plan_sale, record_sale
        accounts = [('青禾','梦江南'),('月白','长安城'),('照夜','蝶恋花')]
        ids = []
        for role, server in accounts:
            ids.append(db.save_account(conn, role, '电信区', server, role, ''))
            if role == '青禾':
                db.save_account(conn, role, '双线区', '天鹅坪', '青禾听雨', '')
            elif role == '月白':
                db.save_account(conn, role, '电信区', '唯我独尊', '月白如霜', '')
        for server, color in zip(accounts, ('sky','rose','jade')):
            conn.execute('INSERT INTO server_tags(server,color) VALUES(?,?)', (server[1], color))

        def day(offset):
            return (date.today() - timedelta(days=offset)).isoformat()

        def buy(index, name, price, qty, age):
            save_buy(conn, ids[index], name, price, qty, accounts[index][1], day(age), '预览示例')

        def sell(index, name, price, qty, age, fee=0):
            plan = plan_sale(conn, ids[index], name, accounts[index][1], price, qty, fee, day(age))
            record_sale(conn, plan, day(age), '预览示例')

        for age, price in [(84,370), (57,498), (34,445), (21,550), (15,479), (12,608),
                           (9,399), (7,529), (4,430), (3,535), (1,450), (0,579)]:
            buy(0, '飞天舞阙礼盒', 465, 1, age+4)
            sell(0, '飞天舞阙礼盒', price, 1, age, .05 if age % 2 else 0)
        buy(0,'念头通达礼盒',1320,2,28)
        buy(0,'念头通达礼盒',1599,2,17)
        buy(1,'念头通达礼盒',1860,1,6)
        sell(0,'念头通达礼盒',1650,1,5,.05)
        buy(2,'鹤影天青礼盒',835,3,10)
        buy(1,'狐金',19500,1,8)
        buy(0,'云旌望捷·衣',1290,2,2)
        buy(1,'飞天舞阙礼盒',490,3,0)


def initialize(path):
    sample(path)
    import market
    service = market.current()
    source = market.ROOT / 'preview.json'
    publicity = market.ROOT / 'publicity.json'
    existing = service.conn.execute("SELECT 1 FROM jobs WHERE id NOT IN ('notice-seed','trend-seed') LIMIT 1").fetchone()
    trends = market.ROOT / 'trends.json'
    if trends.is_file() and not service.conn.execute("SELECT 1 FROM jobs WHERE id='trend-seed'").fetchone():
        history = json.loads(trends.read_text('utf8'))
        service.store(history)
        with service.conn as conn:
            conn.execute("INSERT INTO jobs(id,attempt,success) VALUES('trend-seed',0,0)")
            for key, q in history.items():
                if 'listingTime' in q:
                    conn.execute("INSERT OR IGNORE INTO jobs(id,attempt,success,info) VALUES(?,?,?,'{}')",
                                 ('detail:'+key, q['listingTime'],q['referenceTime']))
    need_counts = publicity.is_file() and not service.conn.execute(
        "SELECT 1 FROM jobs WHERE id='notice-seed'").fetchone()
    if not source.is_file() or (existing and not need_counts):
        return
    snapshot = json.loads(source.read_text('utf8'))
    # 旧版预览账本仅补入新字段，不覆盖自选、交易、在售或更新的单件公示记录。
    if need_counts:
        notices = json.loads(publicity.read_text('utf8'))
        service.apply_snapshot(notices['counts'], notices['started'], publicity=True)
        if existing:
            service.store({key:{field:q[field] for field in ('noticeCount','noticeTime','noticeSource')}
                           for key,q in snapshot['details'].items() if 'noticeCount' in q})
        with service.conn as conn:
            conn.execute("INSERT INTO jobs(id,attempt,success) VALUES('notice-seed',?,?)",
                         (notices['started'],notices['finished']))
    if existing:
        return
    # 只在新建的预览库预置公开在售快照。重启时不覆盖手动刷新过的数据或预警。
    jobs = []
    if snapshot.get('rows'):
        summary = service.apply_snapshot(snapshot['rows'], snapshot['time'])
        jobs.append(('basic',snapshot['time'],snapshot['finished'],market.dump(summary)))
    details = snapshot['details']
    service.store(details)
    for key, data in details.items():
        jobs.append(('detail:' + key, data['listingTime'], data['referenceTime'], '{}'))
    with service.conn as conn:
        conn.executemany('INSERT INTO jobs(id,attempt,success,info) VALUES(?,?,?,?)', jobs)


if __name__ == '__main__':
    root = Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
    target = root / 'PreviewData' / 'preview.db'
    db.BASE_DIR, db.DB_PATH = str(target.parent), str(target)
    window_host.TITLE = 'Lock账本 · 功能预览'
    import desktop
    desktop.main(initialize=lambda: initialize(target))
