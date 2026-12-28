"""账本目录内的区服偏好。只存账号摘要与区服，不改交易或账号表。"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import threading

import db

_lock = threading.Lock()


def _key(name):
    return sha256(name.encode('utf8')).hexdigest()


def _path():
    return Path(db.BASE_DIR) / 'account-defaults.json'


def _read():
    try:
        data = json.loads(_path().read_text('utf8'))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def annotate(accounts):
    # 用完整账号表判定唯一性，不受分页、脱敏或库存数量影响。
    counts = Counter(a['account_id'] for a in accounts)
    prefs = _read()
    for a in accounts:
        name = a['account_id']
        a['onlyServer'] = counts[name] == 1
        a['isDefault'] = a['onlyServer'] or prefs.get(_key(name)) == a['server']


def choose(data):
    with _lock:
        row = db.get_account(data['id'])
        if not row or row['account_id'] != data['account_id'] or row['server'] != data['server']:
            raise ValueError('账号或区服已变更，请刷新后重试。')
        prefs = _read()
        prefs[_key(row['account_id'])] = row['server']
        path = _path()
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(prefs, ensure_ascii=False), 'utf8')
        tmp.replace(path)
