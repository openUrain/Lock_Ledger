"""只上传采集端程序、公开目录和服务定义。远程操作仅限 lock-ledger。"""
from pathlib import Path
import subprocess
import hashlib
import io
import tarfile
import tempfile
import sys
import argparse
import json

ROOT = Path(__file__).resolve().parents[1]
WHEEL = 'waitress-3.0.2-py3-none-any.whl'
SHA = 'c56d67fd6e87c2ee598b76abdd4e96cfad1f24cacdea5078d382b1f9d7b5ed2e'
FILES = ('quotes.py','daily_market.py','gateway.py','sources.py','public_catalog.py','collector.py','catalog/seed.json',
         'catalog/preview.json','catalog/publicity.json','ops/lock-ledger.service')
INSTALL = r"""
set -eu
base=/opt/lock-ledger
dest=$base/releases/$1
unit=/etc/systemd/system/lock-ledger.service
if [ -e "$base" ] && [ ! -f "$base/.managed" ]; then exit 11; fi
if [ -e "$unit" ] && [ ! -f "$base/.managed" ]; then exit 12; fi
install -d -m 755 "$base" "$base/releases"
touch "$base/.managed"
if [ ! -d "$dest" ]; then
 stage=$(mktemp -d "$base/releases/incoming.XXXXXX")
 tar --no-same-owner -xzf - -C "$stage"
 chmod 755 "$stage"
 cd "$stage"
 sha256sum --check checksums
 PYTHONPATH="$stage/waitress-3.0.2-py3-none-any.whl" /usr/bin/python3 -B -c 'import waitress, gateway; from collector import Collector; import tempfile; from pathlib import Path; tmp=tempfile.TemporaryDirectory(); c=Collector(Path(tmp.name)); assert len(c.products)>1000'
 mv "$stage" "$dest"
fi
previous=$(readlink "$base/current" || true)
if [ "$previous" = "$dest" ] && systemctl is-active --quiet lock-ledger; then echo unchanged; exit 0; fi
activate(){
 ln -sfn "$1" "$base/next"
 mv -Tf "$base/next" "$base/current"
 install -m 644 "$1/ops/lock-ledger.service" "$unit"
 systemctl daemon-reload
 systemctl restart lock-ledger
}
activate "$dest"
start=$(date +%s)
ready=0
while [ "$(date +%s)" -lt "$((start + 75))" ]; do
 sleep 1
 if systemctl is-active --quiet lock-ledger &&
    curl -fs --max-time 2 http://127.0.0.1:18764/healthz >/dev/null &&
    curl -fs --max-time 4 -H 'Content-Type: application/json' -d '{"op":"summary"}' http://127.0.0.1:18764/api/v1/query |
    /usr/bin/python3 -B -c 'import json,sys; d=json.load(sys.stdin)["data"]; assert d["coverage"]["total"]>1000 and d["dailyVersions"]'; then
    ready=1
    echo "readySeconds=$(($(date +%s)-start))"
    break
 fi
done
if [ "$ready" != 1 ]; then
 if [ -n "$previous" ]; then activate "$previous"; fi
 exit 13
fi
systemctl enable lock-ledger
echo "active=$dest previous=$previous"
"""

def deploy(wheel_path=None, board_path=None):
    data={name:(ROOT/name).read_bytes() for name in FILES}
    if board_path:
        # 历史种子仅取已确认的公开全市场在售数据，剔除不属于日报的字段。
        old=json.loads(board_path.read_bytes())
        rows={name:dict(low=q['low'],count=q['count']) for name,q in old['rows'].items()}
        data['catalog/market-backup.json']=json.dumps(dict(started=old['started'],rows=rows),
            ensure_ascii=False,separators=(',',':')).encode()
    if wheel_path:
        wheel=wheel_path.read_bytes()
    else:
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable,'-m','pip','download','--disable-pip-version-check',
                            '--only-binary=:all:','--no-deps','-d',folder,'waitress==3.0.2'],check=True)
            wheel=(Path(folder)/WHEEL).read_bytes()
    if hashlib.sha256(wheel).hexdigest()!=SHA:
        raise ValueError('Waitress checksum mismatch')
    data[WHEEL]=wheel
    data['checksums']=''.join(hashlib.sha256(v).hexdigest()+'  '+k+'\n' for k,v in data.items()).encode()
    release=hashlib.sha256(data['checksums']).hexdigest()[:16]
    payload=io.BytesIO()
    with tarfile.open(mode='w:gz',fileobj=payload) as tar:
        for name,content in data.items():
            info=tarfile.TarInfo(name)
            info.size=len(content)
            info.mode=0o644
            tar.addfile(info,io.BytesIO(content))
    import shlex
    cmd='sudo -n /bin/sh -c '+shlex.quote(INSTALL)+' sh '+release
    subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','ovh',cmd],
                   input=payload.getvalue(),check=True,timeout=180)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--wheel',type=Path)
    parser.add_argument('--market-backup',type=Path)
    args=parser.parse_args()
    deploy(args.wheel,args.market_backup)
