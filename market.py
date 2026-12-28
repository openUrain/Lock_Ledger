"""行情独立存储。网络在后台线程运行，提交缓存和触发预警共用事务。"""
from collections import defaultdict, Counter, OrderedDict
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from public_catalog import build_index, normalize

import db
import daily_market
from daily_market import beijing_day
import insights
from quotes import (merge, snapshot_quote, reference_day, collapsed, check_state, verified, conflict,
                    reference_info, reference_state, current_quote, trusted_time, consistent, valid_sale)
import item_art
from sources import PublicFeed, Unavailable, cents

ROOT = Path(__file__).resolve().parent / 'catalog'
SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots(source TEXT PRIMARY KEY, observed INTEGER, size INTEGER);
CREATE TABLE IF NOT EXISTS items(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS images(id INTEGER PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS quotes(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, attempt INTEGER, success INTEGER, error TEXT, info TEXT);
CREATE TABLE IF NOT EXISTS favorites(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS rules(
 id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL REFERENCES favorites ON DELETE CASCADE,
 field TEXT NOT NULL, compare TEXT NOT NULL, threshold INTEGER NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, stamp INTEGER, name TEXT, field TEXT, compare TEXT,
 threshold INTEGER, price INTEGER, seen INTEGER DEFAULT 0);
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def stamp():
    return int(time.time())


class Market:
    def __init__(self, folder):
        self.lock = threading.RLock()
        self.running = {}
        self.summary_supported = None
        self.focus_after = {}
        self.verify_supported = None
        self.verify_queue = {}
        self.verify_after = {}
        self.verify_since = {}
        self.verify_counts = Counter()
        self.day_cache = OrderedDict()
        self.board_versions = {}
        self.recheck = {'market':set(),'publicity':set()}
        self.last_refs = {}
        self.last_singles = {}
        self.art_revision = 0
        self.expiries = set()
        self.expiry_revision = 0
        self.focus_cursor = None
        self.stop = threading.Event()
        self.feed = PublicFeed()
        self.relay = None
        self.rev = 0
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.conn = conn = sqlite3.connect(self.folder / 'market.sqlite', check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.executescript(SCHEMA + daily_market.SCHEMA)
        self.seed = {x['key']: x for x in json.loads((ROOT / 'seed.json').read_text('utf8'))}
        items = self.seed.copy()
        items.update({k: json.loads(payload) for k, payload in conn.execute('SELECT * FROM items')})
        self.previous_names = defaultdict(set)
        conn.execute('CREATE TABLE IF NOT EXISTS former_names(key TEXT, name TEXT, PRIMARY KEY(key,name))')
        for key, name in conn.execute('SELECT * FROM former_names'):
            self.previous_names[key].add(name)
        with conn:
            self.index(items)

    def index(self, items):
        exact, products, names, aliases = build_index(items, self.previous_names)
        redirects = {key:exact[item['name']]['key'] for key,item in items.items() if key not in products}
        # 同一 SQLite 事务内先建目标自选，再转移所有规则，最后撤销旧关联。
        conn = self.conn
        used = {r[0] for r in conn.execute('SELECT key FROM favorites UNION SELECT key FROM quotes')}
        for old in sorted(used & redirects.keys()):
            new = redirects[old]
            conn.execute('INSERT OR IGNORE INTO favorites SELECT ? FROM favorites WHERE key=?',(new,old))
            conn.execute('UPDATE rules SET key=? WHERE key=?',(new,old))
            conn.execute('DELETE FROM favorites WHERE key=?',(old,))
            rows = {k:json.loads(v) for k,v in conn.execute('SELECT * FROM quotes WHERE key IN (?,?)',(old,new))}
            if old in rows:
                merged = merge(rows[old],rows.get(new,{}),stamp())
                conn.execute('INSERT OR REPLACE INTO quotes VALUES(?,?)',(new,dump(merged)))
                conn.execute('DELETE FROM quotes WHERE key=?',(old,))
        if hasattr(self,'products'):
            # 目录和行情并行到达时，只重新对齐新增、转正或名称映射改变的商品。
            affected = {k for k,p in products.items() if p!=self.products.get(k)}
            for pending in self.recheck.values():
                pending.intersection_update(products)
                pending.update(affected)
            for k in affected | (self.products.keys()-products.keys()):
                self.last_singles.pop(k,None)
                self.last_refs.pop(k,None)
        self.redirects = redirects
        self.exact, self.products = exact, products
        self.icon_count = len({v['icon'] for v in items.values() if v.get('icon')})
        self.names, self.aliases, self.items = names, aliases, items
        self.version = hashlib.sha256(dump(sorted(items.values(), key=lambda r:r['key'])).encode()).hexdigest()[:8]

    def resolve(self, name):
        if name in self.exact:
            return self.exact[name]
        key = normalize(name)
        hits = self.names.get(key) or self.aliases.get(key)
        if not hits or len({r['name'] for r in hits}) != 1:
            return None
        return self.exact[hits[0]['name']]

    def art(self):
        with self.lock:
            return [[i['name'], i['icon'], i['aliases'] + sorted(self.previous_names.get(i['key'], ()))]
                    for i in self.items.values() if i['icon']]

    def status(self, key=None):
        with self.lock:
            jobs = {}
            key = self.redirects.get(key,key)
            for job in ['catalog','basic'] + (['detail:' + key] if key else []):
                row = self.conn.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
                jobs[job] = dict(dict(row) if row else {}, progress=self.running.get(job))
            unread = self.conn.execute('SELECT COUNT(*),MAX(id) FROM events WHERE seen=0').fetchone()
            now = stamp()
            today = beijing_day(now)
            if self.expiries and min(self.expiries)<=now:
                self.expiries = {t for t in self.expiries if t>now}
                self.expiry_revision += 1
            return dict(verifyWaiting=len(self.verify_since),verifyOldest=min(self.verify_since.values(),default=None),
                        expiryRevision=self.expiry_revision,artRevision=self.art_revision,jobs=jobs, referenceDay=reference_day(stamp()), version=self.version, count=len(self.items), iconCount=self.icon_count,
                        revision=self.rev, marketDay=today, historyDays=len(daily_market.versions(self.conn,today)),
                        unread=unread[0], latest=unread[1], busy=bool(self.running))

    def watch_keys(self):
        return [row[0] for row in self.conn.execute('SELECT key FROM favorites ORDER BY rowid DESC')]

    def quotes(self,keys=None):
        if keys is None:
            return {k:json.loads(v) for k,v in self.conn.execute('SELECT * FROM quotes')}
        keys = list(dict.fromkeys(k for k in keys if k))
        result = {}
        for start in range(0,len(keys),800):
            batch = keys[start:start+800]
            marks = ','.join('?'*len(batch))
            result.update((k,json.loads(v)) for k,v in self.conn.execute(
                f'SELECT key,payload FROM quotes WHERE key IN ({marks})',batch))
        return result

    def days(self,first,last):
        versions = self.conn.execute('SELECT m.day,m.version,s.version FROM market_days m LEFT JOIN '
            'market_day_sources s USING(day) WHERE m.day BETWEEN ? AND ?',(first,last))
        for day,v,sv in versions:
            cached = self.day_cache.get(day)
            if not cached or cached[:2]!=(v,sv):
                raw,src = self.conn.execute('SELECT m.payload,s.payload FROM market_days m LEFT JOIN '
                    'market_day_sources s USING(day) WHERE m.day=?',(day,)).fetchone()
                cached = self.day_cache[day] = (v,sv,json.loads(raw),json.loads(src) if src else {})
                if len(self.day_cache)>30:
                    self.day_cache.popitem(last=False)
            self.day_cache.move_to_end(day)
            yield day,cached[2],cached[3]

    def add_changes(self, rows, quotes):
        today = beijing_day(stamp())
        if not rows:
            return
        history = {d:prices for age in (1,7) for d,prices,_ in self.days(today-age,today-age)}
        for row in rows:
            key = row['key']
            quote = quotes.get(key, {})
            current = quote.get('currentLow') if beijing_day(quote.get('quoted') or 0) == today else None
            product = self.products.get(key)
            for field,days in (('dailyChange',1),('weeklyChange',7)):
                values = history.get(today-days,{})
                entry = product and max((values[n] for n in (product['referenceName'],product['name'])
                                        if n in values),key=lambda v:v[2],default=None)
                # 两页均按万宝楼税前在售单价计算价差，单位为分。
                row[field] = current - entry[0] if current is not None and entry else None
                row[field+'Base'] = entry[0] if entry else None

    def listing_trend(self, product, quote):
        """仅详情读取本地在售日报，沿用在售快照的名称优先级。"""
        today = beijing_day(stamp())
        ref, name = product.get('referenceName',product['name']), product['name']
        records = {}
        origins = {}
        for day,prices,meta in self.days(today-29,today):
            for label in (name,ref):
                entry = prices.get(label)
                if entry and (day not in records or entry[2]>=records[day][2]):
                    records[day] = entry
                    origins[day] = meta.get(label,'unknown')
        ts = quote.get('quoted') or 0
        if quote.get('currentLow') and beijing_day(ts)==today and ts >= records.get(today,(0,0,0))[2]:
            records[today] = (quote['low'],quote.get('count'),ts)
            origins[today] = 'wbl' if verified(quote) else 'aijx3' if quote.get('snapshot') else 'unknown'
        points = []
        for day in range(today-29,today+1):
            price,count,_ = records.get(day,(None,None,None))
            origin = origins.get(day,'unknown')
            points.append(dict(day=(date(1970,1,1)+timedelta(days=day)).isoformat(),
                               price=price,samples=count,origin=origin))
        return points

    def sync_days(self, manifest, progress, *, retry=True, sources=None):
        """按服务器目录增量补齐全市场缓存，每批独立提交，失败后从缺口续传。"""
        today = beijing_day(stamp())
        if not isinstance(manifest,dict) or len(manifest)>daily_market.WINDOW:
            raise ValueError('无效历史目录')
        with self.lock, self.conn as conn:
            daily_market.save(conn,[],today)
            cache = daily_market.versions(conn,today)
            known_sources = daily_market.source_versions(conn,today)
        sources = sources or {}
        missing = [int(day) for day,v in manifest.items() if (cache.get(day)!=v or
                   (day in sources and sources[day]!=known_sources.get(day)))
                   and today-daily_market.WINDOW < int(day) <= today]
        missing.sort(key=lambda day:(today-day not in (1,7),-day))
        changed = []
        failed = []
        saved = 0
        for offset in range(0,len(missing),daily_market.PAGE):
            batch = missing[offset:offset+daily_market.PAGE]
            progress(f'同步万宝楼历史行情 {offset+1} / {len(missing)} 天')
            try:
                data = self.relay.call('daily',days=batch)
            except (OSError,Unavailable):
                failed.extend(batch)
                continue
            records, metadata = [], {}
            for day in batch:
                try:
                    item = data[str(day)]
                    record = daily_market.encode_day(day,item['rows'])
                    if record[1]!=item['version']:
                        raise ValueError('历史行情校验失败')
                    if record[1]!=manifest[str(day)]:
                        changed.append(day)
                        continue
                    if item.get('sourceVersion') or str(day) in sources:
                        meta = daily_market.encode_sources(day,item['sources'],item['rows'])
                        if meta[1]!=item['sourceVersion']:
                            raise ValueError('日报来源校验失败')
                        if sources.get(str(day),meta[1])!=meta[1]:
                            changed.append(day)
                            continue
                        metadata[day] = meta
                    records.append(record)
                except (KeyError,ValueError,TypeError):
                    failed.append(day)
            with self.lock, self.conn as conn:
                # 并发任务已提交了另一版本时交给下一轮重新核实。
                live = daily_market.versions(conn,today)
                current_sources = daily_market.source_versions(conn,today)
                valid = [r for r in records if live.get(str(r[0]))==cache.get(str(r[0]))
                         and current_sources.get(str(r[0]))==known_sources.get(str(r[0]))]
                daily_market.save(conn,valid,today,[metadata[r[0]] for r in valid if r[0] in metadata])
                saved += len(valid)
                if valid:
                    self.rev += 1
        if changed and retry:
            index = self.summary()
            if not index.get('dailyVersions'):
                index = self.relay.call('market',manual=False)
            fresh = index.get('dailyVersions',{})
            saved += self.sync_days({str(d):fresh[str(d)] for d in changed},progress,retry=False,
                                    sources=index.get('dailySources'))
        elif changed:
            failed.extend(changed)
        if failed:
            raise Unavailable('部分日报未通过校验或暂不可用')
        return saved

    def summary(self):
        if self.summary_supported is False:
            return {}
        try:
            result = self.relay.call('summary',timeout=10)
            self.summary_supported = True
            return result
        except Unavailable as exc:
            if '400' in str(exc):
                self.summary_supported = False
            return {}
        except OSError:
            return {}

    def view(self, page, key=None):
        with self.lock:
            key = self.redirects.get(key,key)
            if page == 'activity':
                return self.status(key)
            if page == 'art':
                return self.art()
            if page == 'events':
                return [dict(r) for r in self.conn.execute('SELECT * FROM events ORDER BY id DESC')]
            if page=='holdings':
                groups = insights.positions(self.resolve)
                keys = [g['key'] for g in groups]
            elif page=='market':
                keys = self.products
            elif page=='watch':
                keys = self.watch_keys()
                if not keys:
                    return dict(rows=[],status=self.status())
            elif page=='detail' and key in self.items:
                keys = [key]
            else:
                raise ValueError('未找到外观')
            quotes = self.quotes(None if page=='market' else keys)
            now = stamp()
            for q in quotes.values():
                reference_info(q)
                current_quote(q,now,self.expiries)
                q['referenceState'] = reference_state(q,now)
                if q['referenceState']=='expired':
                    q['staleReference'] = True
            if page=='holdings':
                self.add_changes(groups,quotes)
                return insights.valuations(groups,quotes)
            watches = keys if page=='watch' else self.watch_keys()
            rules = defaultdict(list)
            for rule in self.conn.execute('SELECT * FROM rules ORDER BY id'):
                rules[rule['key']].append(dict(rule))
            rows = []
            watched = set(watches)
            for k in keys:
                q = quotes.get(k, {}).copy()
                if page != 'detail':
                    q.pop('prices', None)
                    q.pop('trend', None)
                item = self.products.get(k, self.items[k])
                if page == 'detail':
                    q['listingTrend'] = self.listing_trend(item,q)
                rows.append(dict(item, **q, watched=k in watched, rules=rules[k]))
            if page == 'watch':
                self.add_changes(rows, quotes)
            return dict(rows=rows, status=self.status(key))

    def change(self, data):
        action = data['action']
        key = self.redirects.get(data.get('key'),data.get('key'))
        if action == 'refresh':
            if data.get('scope') not in ('catalog','basic','detail'):
                raise ValueError('无法刷新该项目')
            return self.start_job(data['scope'], key, manual=bool(data.get('manual',True)))
        with self.lock, self.conn as conn:
            if action == 'seen':
                conn.execute('UPDATE events SET seen=1 WHERE id<=?', (int(data['id']),))
            elif key not in self.items:
                raise ValueError('未找到外观')
            elif action == 'favorite':
                if data['enabled']:
                    conn.execute('INSERT OR IGNORE INTO favorites VALUES(?)', (key,))
                else:
                    conn.execute('DELETE FROM favorites WHERE key=?', (key,))
            elif action == 'add':
                if key not in self.watch_keys():
                    raise ValueError('请先加入自选')
                if data['field'] not in ('low','average') or data['compare'] not in ('lt','gt'):
                    raise ValueError('条件无效')
                try:
                    threshold = cents(data['threshold'])
                except (ArithmeticError, Unavailable):
                    raise ValueError('请输入大于零、最多两位小数的价格') from None
                conn.execute('INSERT INTO rules(key,field,compare,threshold) VALUES(?,?,?,?)',
                             (key,data['field'],data['compare'],threshold))
            elif action == 'enable':
                conn.execute('UPDATE rules SET enabled=? WHERE id=? AND key=?',
                             (int(bool(data['enabled'])),data['id'],key))
            elif action == 'remove':
                conn.execute('DELETE FROM rules WHERE id=? AND key=?',(data['id'],key))
            else:
                raise ValueError('操作无效')
            if action in ('enable','add') and data.get('enabled',True):
                quote = self.quotes([key]).get(key, {})
                self.evaluate(key, quote)
                if check_state(quote,stamp())!='已核验' and data.get('field','low')=='low':
                    self.queue_check(key,quote)
            self.rev += 1
        return {'ok': True}

    def evaluate(self, key, quote):
        for rule in self.conn.execute('SELECT * FROM rules WHERE key=? AND enabled=1', (key,)).fetchall():
            ts = stamp()
            if rule['field']=='low':
                if 'low' not in quote or check_state(quote,ts)!='已核验':
                    continue
                if quote.get('count')==0 and quote['low'] is None:
                    if rule['active']:
                        self.conn.execute('UPDATE rules SET active=0 WHERE id=?',(rule['id'],))
                    continue
            if rule['field']=='average' and (quote.get('referenceFailed') or reference_state(quote,ts)!='priced'):
                continue
            price = quote.get(rule['field'])
            if price is None:
                continue
            active = price < rule['threshold'] if rule['compare']=='lt' else price > rule['threshold']
            if active == rule['active']:
                continue
            self.conn.execute('UPDATE rules SET active=? WHERE id=?', (int(active),rule['id']))
            if active:
                self.conn.execute("""
                    INSERT INTO events(stamp,name,field,compare,threshold,price) VALUES(?,?,?,?,?,?)
                """, (stamp(),self.items[key]['name'],rule['field'],rule['compare'],rule['threshold'],price))

    def queue_check(self,key,quote):
        # 条件只影响本机顺序，外发请求只有公开商品键。
        if self.verify_supported is False or key not in self.products:
            return
        low = (quote.get('snapshot') or {}).get('low')
        urgent = False
        for rule in self.conn.execute("SELECT * FROM rules WHERE key=? AND enabled=1 AND field='low'",(key,)):
            urgent |= bool(rule['active'] or low is None or
                           (low<rule['threshold'] if rule['compare']=='lt' else low>rule['threshold']))
        self.verify_since.setdefault(key,stamp())
        self.verify_queue[key] = max(int(urgent),self.verify_queue.get(key,0))

    def verify_batch(self):
        # 每次最多八个。暂缓项回到队尾，避免头部失败饿死其他键。
        now = stamp()
        with self.lock:
            ready = [k for k in self.verify_queue if self.verify_after.get(k,0)<=now]
            batch = sorted(ready,key=lambda k:-self.verify_queue[k])[:8]
            if not batch or not self.relay or self.verify_supported is False:
                return {}
            waiting = [k for k in ready if not self.verify_queue[k] and now-self.verify_since.get(k,now)>=60]
            if waiting and not any(k in waiting for k in batch):
                batch[-1] = min(waiting,key=lambda k:self.verify_since[k])
            priority = {k:self.verify_queue.pop(k) for k in batch}
            self.verify_counts['attempted'] += len(batch)
        try:
            rows = self.relay.call('verify',keys=batch,timeout=10)
        except (OSError,Unavailable) as exc:
            if '400' in str(exc):
                self.verify_supported = False
                with self.lock:
                    self.verify_queue.clear()
                    self.verify_since.clear()
                return {}
            rows = {}
        with self.lock:
            for key in batch:
                row = rows.get(key,{})
                state = row.get('state','failed')
                q = row.get('quote',{})
                if state in ('queued','running','complete','empty'):
                    self.verify_counts['accepted'] += 1
                if verified(q):
                    self.store({key:q})
                if (state in ('complete','empty') or row.get('failed')==['公示']) and check_state(q,now)=='已核验':
                    self.verify_counts['completed'] += 1
                    self.verify_since.pop(key,None)
                    self.verify_queue.pop(key,None)
                    self.verify_after.pop(key,None)
                elif state!='invalid':
                    self.verify_queue[key] = max(priority[key],self.verify_queue.get(key,0))
                    self.verify_counts[state] += 1
                    self.verify_since.setdefault(key,now)
                    self.verify_after[key] = now + (15 if state in ('running','queued') else 60)
                else:
                    self.verify_since.pop(key,None)
        return dict(checked=len(batch),counts=dict(self.verify_counts))

    def store(self, changes, *, alerts=True, snapshot=None):
        with self.lock, self.conn as conn:
            if not changes and not snapshot:
                return set()
            watched = set(self.watch_keys())
            before = conn.total_changes
            if snapshot:
                conn.execute('INSERT INTO snapshots VALUES(?,?,?) ON CONFLICT(source) DO UPDATE SET '
                    'observed=excluded.observed,size=excluded.size WHERE observed!=excluded.observed OR size!=excluded.size',snapshot)
            prior = self.quotes(self.redirects.get(k,k) for k in changes)
            writes = {}
            applied = set()
            now = stamp()
            for key,fields in changes.items():
                key = self.redirects.get(key,key)
                if 'referenceEvidence' in fields:
                    fields = reference_info(fields.copy())
                old = prior.get(key,{})
                quote = merge(old,fields,now)
                if all(quote.get(f)==v for f,v in fields.items()):
                    applied.add(key)
                if quote!=old:
                    prior[key] = writes[key] = quote
                # 即便内容相同，仍用当前启用的规则检查这一观测。active 与通知同事务持久化。
                if key in watched and (alerts or verified(fields)):
                    if fields.get('snapshot') and check_state(quote,stamp())!='已核验':
                        self.queue_check(key,quote)
                    observed = quote.copy()
                    if (not verified(fields) or verified(fields)!=verified(quote)
                            or not consistent(fields,quote)):
                        observed.pop('low',None)
                    if not alerts or not fields.get('referenceTime') or fields['referenceTime']!=quote.get('referenceTime'):
                        observed.pop('average',None)
                    self.evaluate(key,observed)
            if writes:
                conn.executemany('INSERT OR REPLACE INTO quotes VALUES(?,?)',[(k,dump(q)) for k,q in writes.items()])
            if conn.total_changes!=before:
                self.rev += 1
            return applied

    def sync(self, progress, manual=False):
        source = self.relay or self.feed
        updates = source.exterior(progress, manual) if self.relay else source.exterior(progress, self.items)
        # 兼容旧服务返回的完整目录。已收录编号的名称、图标和自选关联均不覆盖。
        with self.lock:
            new = {key: row for key, row in updates.items() if key not in self.items}
        images, failures = {}, []
        with self.lock, self.conn as conn:
            if new:
                conn.executemany('INSERT OR IGNORE INTO items VALUES(?,?)', [(k,dump(v)) for k,v in new.items()])
                self.index(self.items | new)
                self.rev += 1
            icons = {row['icon'] for k,row in self.items.items() if k not in self.seed and row.get('icon')}
        if icons:
            with closing(item_art._catalog()) as library, self.lock:
                missing = [icon for icon in sorted(icons)
                           if not (ROOT / 'icons' / f'{icon}.png').is_file()
                           and not library.execute('SELECT 1 FROM png WHERE id=?', (icon,)).fetchone()
                           and not self.conn.execute('SELECT 1 FROM images WHERE id=?', (icon,)).fetchone()]
            for n, icon in enumerate(missing[:32], 1):
                progress(f'下载新图标 {n} / {len(missing)}')
                try:
                    images[icon] = source.icon(icon)
                except (Unavailable, OSError, ValueError, KeyError):
                    failures.append(icon)
            failures.extend(missing[32:])
            with self.lock, self.conn as conn:
                conn.executemany('INSERT OR IGNORE INTO images VALUES(?,?)', images.items())
                if images:
                    self.art_revision += 1
        info = dict(added=len(new), newIcons=len(images), catalogTime=getattr(source,'catalog_time',None),
                    catalogStatus=getattr(source,'catalog_status',None))
        if failures:
            info['noticeError'] = f'{len(failures)} 张图标待重试'
        return info

    def listing(self, product, details):
        name = product['name']
        listing = self.feed.listing(name, details=details)
        alternate = product.get('referenceName', name)
        # 早期成衣挂牌使用短名，只有目录同时确认了同图号成衣和部件时才回查。
        if listing.get('count') == 0 and name != alternate:
            listing = self.feed.listing(alternate, details=details)
            name = alternate
        listing['provider'] = '万宝楼' if name == product['name'] else f'万宝楼「{name}」'
        return listing

    def update_publicity(self, key, product):
        name = product['name']
        alternate = product.get('referenceName', name)
        try:
            count = self.feed.publicity_count(name)
            if not count and name != alternate:
                count = self.feed.publicity_count(alternate)
                name = alternate
        except (Unavailable, OSError, ValueError, KeyError, TypeError):
            # 公示查询和在售查询分开提交，单项失败保留原有缓存。
            return False
        source = '万宝楼' if name == product['name'] else f'万宝楼「{name}」'
        self.store({key:dict(noticeCount=count, noticeTime=stamp(), noticeSource=source)})
        return True

    def detail(self, key, progress):
        product = self.products.get(key, self.items[key])
        name = product['name']
        progress('核对万宝楼公示数量')
        notice_ok = self.update_publicity(key, product)
        progress('读取万宝楼在售明细')
        listing = self.listing(product, details=True)
        now = stamp()
        self.store({key:dict(**listing, quoted=now, listingTime=now)})
        progress('核对近 30 日记录')
        result = self.feed.reference(product.get('referenceName',name))
        self.store({key:dict(**result, referenceTime=stamp())})
        return {} if notice_ok else {'noticeError':'公示数量未更新'}

    def basics(self, progress):
        with self.lock:
            focus = self.watch_keys() + [g['key'] for g in insights.positions(self.resolve) if g['key']]
        started = stamp()
        direct, notices = set(), set()
        for key in dict.fromkeys(focus):
            product = self.products.get(key, self.items[key])
            progress('更新重点外观 · ' + product['name'])
            if self.update_publicity(key, product):
                notices.add(key)
            try:
                listing = self.listing(product, details=False)
            except (Unavailable, OSError, ValueError, KeyError):
                continue
            direct.add(key)
            self.store({key: dict(low=listing['low'], count=listing['count'], quoted=stamp(), provider=listing['provider'])})
        # 公示轮次更短，先提交公示，随后更新在售。任何一侧失败都不清空另一侧。
        info = {}
        try:
            counts = self.feed.market(progress, publicity=True)
            self.apply_snapshot(counts, started, notices, publicity=True)
            info['noticeCovered'] = len(counts)
        except (Unavailable, OSError, ValueError, KeyError, TypeError, ArithmeticError):
            info['noticeError'] = '公示快照未更新'
        progress('更新在售快照')
        quotes = self.feed.market(progress)
        return self.apply_snapshot(quotes, started, direct) | info

    def apply_snapshot(self, quotes, started, direct=(), *, publicity=False, confirmed=False,
                       singles=None, alerts=True, finished=None, upstream=None):
        source = 'publicity' if publicity else 'market'
        field = 'noticeCount' if publicity else 'count'
        with self.lock:
            if not trusted_time(started,stamp()):
                raise Unavailable('快照时间异常')
            saved = self.conn.execute('SELECT observed,size FROM snapshots WHERE source=?',(source,)).fetchone()
            if saved and trusted_time(saved[0],stamp()) and saved[0]>started:
                # 全表和直查使用独立观测时钟。恢复连接时旧全表也可能携带新直查。
                if singles and not publicity:
                    self.store({k:q for k,q in singles.items() if k in self.products},alerts=alerts)
                return dict(covered=saved[1],observed=saved[0])
            version = (started,finished,upstream,hashlib.sha256(dump(quotes).encode()).digest())
            if not direct and saved and saved[0]==started and self.board_versions.get(source)==version:
                pending = self.recheck[source]
                board = dict(started=started,finished=finished or started,upstreamTime=upstream,rows=quotes)
                changes = {k:snapshot_quote(self.products[k],board,publicity) for k in pending}
                if singles and not publicity:
                    watched = set(self.watch_keys())
                    for k,q in singles.items():
                        if k in self.products and (k in watched or k in pending or q!=self.last_singles.get(k)):
                            changes[k] = merge(changes[k],q,stamp()) if k in changes else q
                applied = self.store(changes,alerts=alerts)
                pending.clear()
                if singles and not publicity:
                    self.last_singles = {k:q for k,q in singles.items()
                                         if k in applied or q==self.last_singles.get(k)}
                return dict(covered=len(quotes),observed=started)
            previous = saved[1] if saved else sum(bool(q.get(field)) for q in self.quotes().values())
            if (not confirmed and collapsed(previous,len(quotes))) or (not quotes and not direct):
                raise Unavailable('覆盖异常，保留上次快照')
            extra = {}
            for name,value in quotes.items():
                if (not isinstance(name,str) or not name.strip() or len(name)>128 or
                    (publicity and (type(value)!=int or value<=0)) or
                    (not publicity and (not isinstance(value,dict) or not valid_sale(value) or not value['count']))):
                    raise Unavailable('快照字段异常')
                if name in self.exact:
                    continue
                key = 'listed_' + hashlib.sha256(name.encode()).hexdigest()[:24]
                extra[key] = dict(name=name, key=key, kind='其他', icon=None, aliases=[])
            if extra:
                with self.conn as conn:
                    conn.executemany('INSERT OR IGNORE INTO items VALUES(?,?)',[(k,dump(v)) for k,v in extra.items()])
                    self.index(self.items | extra)
            board = dict(started=started,finished=finished or started,upstreamTime=upstream,rows=quotes)
            changes = {}
            for key,row in self.products.items():
                if key not in direct:
                    q = snapshot_quote(row,board,publicity)
                    if singles and key in singles:
                        q = merge(q,singles[key],stamp())
                    changes[key] = q
            applied = self.store(changes,alerts=alerts,snapshot=(source,started,len(quotes)))
            if not direct:
                self.board_versions[source] = version
                self.recheck[source].clear()
                if not publicity:
                    self.last_singles = {k:q for k,q in (singles or {}).items() if k in applied}
        return dict(covered=len(quotes),observed=started)

    def remote_basic(self, progress, manual):
        with self.lock:
            keys = self.watch_keys() + [g['key'] for g in insights.positions(self.resolve) if g['key']]
            cached = self.conn.execute("SELECT info FROM jobs WHERE id='basic'").fetchone()
            last = json.loads(cached[0] or '{}') if cached else {}
            result = {k:last[k] for k in ('marketTime','publicityTime') if k in last}
            for source,ts in self.conn.execute('SELECT source,observed FROM snapshots'):
                result[source+'Time'] = ts
        failures = []
        summary = {}
        received = False
        for group,label in [('publicity','公示'),('market','在售')]:
            progress('读取'+label+'快照')
            try:
                data = self.relay.call(group,manual=manual)
                board = data['board']
                if not board or not board['rows']:
                    raise Unavailable('暂无快照')
                good = '失败' not in data['status']
                audit = board.get('audit',{})
                raw = board['rows'].copy()
                for name,value in board.get('rawDifferences',{}).items():
                    if value is None:
                        raw.pop(name,None)
                    else:
                        raw[name] = value
                if audit and (not audit.get('accepted') or audit.get('names')!=len(raw)):
                    raise Unavailable('快照校验异常')
                applied = self.apply_snapshot(raw,board['started'],publicity=group=='publicity',
                    confirmed=audit.get('confirmed') is True, singles=data.get('singles'),alerts=good,
                    finished=board.get('finished'),upstream=board.get('upstreamTime'))
                result[group+'Time'] = applied['observed']
                result[group+'Status'] = data['status']
                received = True
                if group=='market':
                    summary = data
                if not good:
                    failures.append(label)
            except (Unavailable,OSError,KeyError,TypeError,ValueError):
                failures.append(label)
        if not summary:
            summary = self.summary()
        if not received and not summary:
            raise Unavailable('无法连接行情服务，已保留本地缓存')
        if summary.get('coverage'):
            result['coverage'] = summary['coverage']
        if 'marketStatus' not in result:
            self.store({k:q for k,q in summary.get('singles',{}).items() if k in self.products})
        refs = dict(summary.get('references',{}))
        for key in summary.get('failedReferences',[]):
            refs.setdefault(key,dict(referenceFailed=True))
        with self.lock:
            monitored = set(keys)
            applied = self.store({k:q for k,q in refs.items() if k in self.products and (q.get('referenceTime') or q.get('referenceFailed'))
                                  and (q!=self.last_refs.get(k) or k in monitored)})
            self.last_refs = {k:q for k,q in refs.items() if k in applied or q==self.last_refs.get(k)}
        if 'dailyVersions' in summary:
            try:
                result['daysUpdated'] = self.sync_days(summary['dailyVersions'],progress,sources=summary.get('dailySources'))
                result['daysAvailable'] = len(summary['dailyVersions'])
            except (Unavailable,OSError,ValueError,TypeError,KeyError,sqlite3.Error):
                failures.append('万宝楼历史行情')
        elif self.summary_supported is False or summary:
            result['legacy'] = '服务暂不支持独立日报或参考价查询'
        with self.lock:
            quotes = self.quotes(keys)
        now = stamp()
        missing = [k for k in dict.fromkeys(keys) if
                   reference_state(quotes.get(k,{}),now) in ('missing','expired','review')
                   or quotes[k].get('referenceFailed')]
        if summary.get('verifySupported'):
            self.verify_supported = True
            with self.lock:
                for k in dict.fromkeys(keys):
                    q = quotes.get(k,{})
                    if check_state(q,now)!='已核验':
                        self.queue_check(k,q)
        result['focus'] = self.request_missing(missing,manual,progress)
        if any(result['focus'].get(s) for s in ('failed','invalid','deferred')):
            failures.append('部分重点外观')
        if failures:
            result['noticeError'] = '、'.join(failures)+'未更新'
        return result

    def request_missing(self, keys, manual, progress):
        # 按上轮最后尝试的键继续，保留单轮请求预算与每次 8 个的限制。
        self.focus_after = {k:t for k,t in self.focus_after.items() if t>stamp()}
        if self.focus_cursor in keys:
            start = keys.index(self.focus_cursor)+1
            keys = keys[start:]+keys[:start]
        eligible = [k for k in keys if k not in self.focus_after]
        counts = defaultdict(int)
        counts['waiting'] = len(keys)-min(len(eligible),160)
        def request(batch):
            try:
                rows = self.relay.call('focus',keys=batch,manual=manual,timeout=10)
            except (Unavailable,OSError) as exc:
                if '400' in str(exc) and len(batch)>1:
                    mid = len(batch)//2
                    request(batch[:mid])
                    request(batch[mid:])
                    return
                rows = {}
            for key in batch:
                row = rows.get(key,{})
                q = row.get('quote',{})
                state = row.get('state') or ('failed' if not row or row.get('failed') else
                        'queued' if row.get('pending') else 'complete' if
                        q.get('referenceTime',0)>=reference_day(stamp()) else 'deferred')
                counts[state] += 1
                if state in ('invalid','failed','queued','running','deferred'):
                    self.focus_after[key] = stamp()+dict(invalid=1800,failed=600,deferred=60).get(state,300)
                if state=='failed' and '参考价' in row.get('failed',[]):
                    q = dict(q,referenceFailed=True)
                if q:
                    self.store({key:q},alerts=state in ('complete','empty'))
        for pos in range(0,min(len(eligible),160),8):
            batch = eligible[pos:min(160,pos+8)]
            progress(f'正在补充参考价 {pos+1} / {len(keys)}')
            request(batch)
            self.focus_cursor = batch[-1]
        return dict(counts)

    def remote_detail(self, key, progress, manual, *, history_only=False):
        # 两个操作共用一个等待期限。先呈现已有摘要，待同一键的后台任务完成再取明细。
        end = time.monotonic()+180
        pending = {'history':'参考价'}
        if not history_only:
            pending['detail'] = '挂牌明细'
        failures, completed = [], []
        for delay in (0,3,5)+(8,)*22:
            if not pending or time.monotonic()+delay>=end or self.stop.wait(delay):
                break
            for op,label in tuple(pending.items()):
                remaining = end-time.monotonic()
                if remaining<=0:
                    break
                progress('正在补采'+label if delay else '读取'+label)
                try:
                    row = self.relay.call(op,keys=[key],manual=manual and not delay,
                                          timeout=min(remaining,10 if op=='history' else 180)).get(key,{})
                except (Unavailable,OSError) as exc:
                    if '更新中' in str(exc):
                        continue
                    failures.append(label)
                    pending.pop(op)
                    continue
                q = row.get('quote',{})
                busy = row.get('pending') or row.get('state') in ('deferred','queued','running')
                failed = row.get('failed') or []
                if op=='history' and failed:
                    q = dict(q,referenceFailed=True)
                if q:
                    self.store({key:q},alerts=not busy and not failed)
                if busy:
                    continue
                pending.pop(op)
                if failed:
                    failures.extend(failed)
                    if op=='detail' and '公示' not in failed and q.get('noticeTime'):
                        completed.append('公示')
                    if op=='detail' and '在售明细' not in failed and 'prices' in q:
                        completed.append('挂牌明细')
                elif not q or (op=='detail' and 'prices' not in q):
                    failures.append(label)
                else:
                    completed.append(label)
        failures.extend(pending.values())
        if failures:
            error = '、'.join(dict.fromkeys(failures))+'未更新，保留可用缓存'
            if not completed:
                raise Unavailable(error)
            return dict(noticeError=error,completed=completed)
        return {}

    def start_job(self, scope, key=None, manual=False):
        with self.lock:
            if scope not in ('catalog','basic','detail','verify','reference') or scope in ('detail','reference') and key not in self.items:
                raise ValueError('无法刷新该项目')
            key = self.redirects.get(key,key)
            job = scope+':' + key if scope in ('detail','reference') else scope
            if self.stop.is_set() or job in self.running:
                return {'started':False}
            row = self.conn.execute('SELECT attempt,success,info,error FROM jobs WHERE id=?',(job,)).fetchone()
            interval = 300 if scope == 'basic' and self.relay else 3600
            if row and (row[3] or 'noticeError' in (row[2] or '')):
                interval = 60
            last = max((v for v in row[:2] if trusted_time(v,stamp())),default=0) if row else 0
            if not manual and scope != 'catalog' and row and stamp() - last < interval:
                # 升级旧缓存时首开补趋势；没有样本的完整序列仍执行一小时间隔。
                missing = False
                if (scope == 'detail' and self.relay and row[1] and row[0] <= row[1]
                        and row[2] in (None,'{}')):
                    saved = self.conn.execute('SELECT payload FROM quotes WHERE key=?',(key,)).fetchone()
                    quote = json.loads(saved[0]) if saved else {}
                    missing = ('trend' not in quote or conflict(quote) or
                               quote.get('listingTime',0)<quote.get('quoted',0))
                if not missing:
                    return {'started':False}
            with self.conn as conn:
                conn.execute("""INSERT INTO jobs(id,attempt) VALUES(?,?) ON CONFLICT(id)
                                DO UPDATE SET attempt=excluded.attempt,error=NULL""",(job,stamp()))
            self.running[job] = '正在连接'
            threading.Thread(target=self.run, args=(scope, key, job, manual), daemon=True).start()
            return {'started':True}

    def run(self, scope, key, job, manual=False):
        def progress(msg):
            if self.stop.is_set():
                raise Unavailable('已暂停')
            with self.lock:
                self.running[job] = msg
        error = None
        try:
            if scope == 'catalog':
                info = self.sync(progress,manual)
            elif scope == 'verify':
                info = self.verify_batch()
            elif scope == 'reference':
                info = self.remote_detail(key,progress,True,history_only=True)
            elif scope == 'basic':
                info = self.remote_basic(progress,manual) if self.relay else self.basics(progress)
            else:
                info = self.remote_detail(key,progress,manual) if self.relay else self.detail(key,progress)
        except Unavailable as exc:
            error = str(exc)
        except OSError:
            error = '无法连接数据源，已保留本地数据'
        except Exception:
            error = '数据校验或保存失败，已保留上次结果'
        with self.lock:
            try:
                with self.conn as conn:
                    if error:
                        conn.execute('UPDATE jobs SET error=? WHERE id=?',(error,job))
                    else:
                        conn.execute('UPDATE jobs SET error=NULL,success=?,info=? WHERE id=?',(stamp(),dump(info),job))
            finally:
                self.running.pop(job, None)
                if self.stop.is_set() and not self.running:
                    self.conn.close()

    def check_monitored(self):
        # 仅为用户已启用均价提醒的外观续查 W 样本。每轮只派发一个，避免并发挤占用户查询。
        with self.lock:
            if self.stop.is_set() or any(job.startswith(('detail:','reference:')) for job in self.running):
                return
            row = self.conn.execute("""
                SELECT r.key FROM rules AS r LEFT JOIN jobs AS j ON j.id='reference:'||r.key
                WHERE r.enabled AND r.field='average'
                    AND MAX(IFNULL(j.attempt,0),IFNULL(j.success,0))<=?
                ORDER BY IFNULL(j.attempt,0) LIMIT 1
            """, (stamp()-3600,)).fetchone()
            if row and row[0] in self.items:
                self.start_job('reference', row[0])

    def launch(self):
        from relay import Relay
        self.relay = self.feed = Relay()
        def monitor():
            self.start_job('catalog')
            self.start_job('basic', manual=True)
            while not self.stop.is_set():
                self.start_job('basic')
                with self.lock:
                    if self.stop.is_set():
                        return
                    retry = self.conn.execute("SELECT 1 FROM jobs WHERE id='catalog' AND (error IS NOT NULL OR info LIKE '%noticeError%') AND attempt<=?",(stamp()-300,)).fetchone()
                if retry:
                    self.start_job('catalog')
                if self.verify_queue and self.verify_supported:
                    self.start_job('verify',manual=True)
                self.check_monitored()
                self.stop.wait(15)
        threading.Thread(target=monitor,daemon=True).start()


def valid_choice(label, icon):
    if not (Path(db.BASE_DIR) / 'market.sqlite').exists():
        entries = json.loads((ROOT / 'seed.json').read_text('utf8'))
        return any(i['name'] == label and i['icon'] == icon for i in entries)
    store = current()
    with store.lock:
        return any(i['name'] == label and i['icon'] == icon for i in store.items.values())


_store = None
_store_lock = threading.RLock()


def shutdown():
    global _store
    with _store_lock:
        if _store:
            with _store.lock:
                _store.stop.set()
                if _store.relay:
                    _store.relay.close()
                if not _store.running:
                    _store.conn.close()
            _store = None


def current():
    global _store
    with _store_lock:
        if not _store or _store.folder != Path(db.BASE_DIR):
            shutdown()
            _store = Market(db.BASE_DIR)
        return _store
