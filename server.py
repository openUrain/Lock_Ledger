# -*- coding: utf-8 -*-
"""游戏记账 - 网页版 HTTP 服务器（零依赖，复用 db.py）"""
import csv
import io
import json
import os
import sqlite3
import sys
import threading
import webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as LocalServer
from urllib.parse import urlparse, parse_qs

import db
import account_defaults
import item_art
import insights
import market
import ledger_import
import undo

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PORT = 8000

CTYPE = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


def rows_to_list(rows):
    return [dict(r) for r in rows]


def send_json(handler, data, status=200):
    if status == 200 and undo.receipt():
        data = dict(data, undo=undo.receipt())
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def send_csv(handler, filename, header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    body = buf.getvalue().encode("utf-8-sig")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/csv; charset=utf-8")
    handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


_layout_lock = threading.Lock()


def table_preferences(update=None):
    # 桌面程序每次使用随机端口。偏好跟随账本目录，独立于浏览器缓存与交易数据。
    path = Path(db.BASE_DIR) / 'table-preferences.json'
    with _layout_lock:
        try:
            prefs = json.loads(path.read_text('utf8'))
        except (FileNotFoundError, ValueError):
            prefs = {}
        if not isinstance(prefs, dict):
            prefs = {}
        if update is not None:
            name, order = update['table'], update['columns']
            if (not isinstance(name, str) or not name.endswith('-table') or len(name) > 48
                    or not isinstance(order, list) or not 2 <= len(order) <= 64
                    or any(not isinstance(col, str) or not 0 < len(col) <= 100 for col in order)
                    or len(set(order)) != len(order)):
                raise ValueError('列顺序无效')
            prefs[name] = order
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(prefs, ensure_ascii=False), 'utf8')
            tmp.replace(path)
        return prefs


class ThreadingHTTPServer(LocalServer):
    def server_close(self):
        super().server_close()
        market.shutdown()


class Handler(BaseHTTPRequestHandler):
    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        if self.headers.get_content_type() != 'application/json':
            raise ValueError("请使用账本页面提交数据。")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求格式不正确。")
        return data

    def _route(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if path.startswith("/api/"):
                if self.command == "GET":
                    self._api(path, qs)
                else:
                    with undo.request():
                        self._api(path, qs)
            else:
                self._static(path)
        except (ValueError, KeyError, TypeError) as exc:
            send_json(self, {"error": str(exc) if isinstance(exc, ValueError) else "请核对填写的字段。"}, 400)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
        except (sqlite3.Error, OSError):
            send_json(self, {"error": "账本操作未完成，请检查文件占用和磁盘空间，再刷新核对。"}, 500)
        except Exception:
            send_json(self, {"error": "操作未完成，请刷新核对数据。"}, 500)

    # ---------- 静态文件 ----------
    def _static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        rel = path.lstrip("/")
        filepath = os.path.normpath(os.path.join(WEB_DIR, rel))
        if path == "/icon.ico":
            filepath = os.path.join(os.path.dirname(WEB_DIR), "icon.ico")
        elif not filepath.startswith(WEB_DIR + os.sep):
            self.send_error(404)
            return
        if not os.path.isfile(filepath):
            self.send_error(404)
            return
        ext = os.path.splitext(filepath)[1]
        with open(filepath, "rb") as f:
            body = f.read()
        # 首帧就使用本机已保存的主题，避免等窗口接口连上后再从浅色切到深色。
        host = getattr(self.server, "window_host", None)
        if path in ("/index.html", "/settings.html") and host is not None:
            start = b'<body class="light" data-start-theme="light">' if host.light else b'<body data-start-theme="dark">'
            body = body.replace(b"<body>", start, 1)
        if path == "/settings.html" and getattr(self.server, "preview", False):
            body = body.replace("版本 1.3.10</p>".encode(), "版本 1.3.10 · 默认区服预览</p>".encode())
        if path == "/index.html" and getattr(self.server, "preview", False):
            body = body.replace(b'<html lang="zh-CN">', b'<html lang="zh-CN" data-preview-tab="accounts">', 1)
            body = body.replace("<title>Lock账本</title>".encode(), "<title>Lock账本 · 功能预览</title>".encode())
            body = body.replace('class="title">Lock账本'.encode(), 'class="title">Lock账本 · 示例'.encode())
        self.send_response(200)
        self.send_header("Content-Type", CTYPE.get(ext, "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---------- API ----------
    def _api(self, path, qs):
        method = self.command
        parts = [p for p in path.split("/") if p]

        if path == "/api/table-preferences" and method in ("GET", "POST"):
            send_json(self, table_preferences(self._read_body() if method == "POST" else None))
            return
        if method == "GET" and path == "/api/earnings":
            size = int(qs["size"][0]) if "size" in qs else None
            send_json(self, insights.earnings(qs.get("period", ["day"])[0], qs.get("anchor", [None])[0], size))
            return
        if method == "GET" and path.startswith("/api/market/") and len(parts) == 3:
            send_json(self, market.current().view(parts[2], qs.get("key", [None])[0]))
            return
        if method == "POST" and path == "/api/market":
            send_json(self, market.current().change(self._read_body()))
            return

        if method == "POST" and path == "/api/art/images":
            send_json(self, {"images": item_art.images(self._read_body().get("ids"))})
            return

        if method == "GET" and path == "/api/server-tags":
            send_json(self, {"tags": db.server_tags()})
            return
        if method == "POST" and path == "/api/server-tags":
            data = self._read_body()
            db.set_server_tag(data["server"], data["color"])
            send_json(self, {"ok": True})
            return
        if method == "GET" and path == "/api/art/choices":
            send_json(self, item_art.choices())
            return

        if method == "POST" and path == "/api/art/choose":
            item_art.choose(self._read_body())
            send_json(self, {"ok": True})
            return

        if method == "POST" and path == "/api/undo":
            db.undo_latest(self._read_body().get("token"))
            send_json(self, {"ok": True})
            return

        if method == "POST" and path == "/api/account-default":
            account_defaults.choose(self._read_body())
            send_json(self, {"ok": True})
            return

        # GET /api/meta
        if method == "GET" and path == "/api/meta":
            accounts = [{"id": a["id"], "account_id": a["account_id"],
                         "zone": a["zone"], "server": a["server"],
                         "role": a["role"], "remark": a["remark"]}
                        for a in db.list_accounts()]
            account_defaults.annotate(accounts)
            if qs.get('view') == ['accounts']:
                send_json(self, {'zones': db.ZONES, 'accounts': accounts})
                return
            send_json(self, {
                "zones": db.ZONES,
                **db.stock_options(),
                "dateWarnings": db.date_warnings(),
                "accounts": accounts,
            })
            return

        # GET /api/overview
        if method == "GET" and path == "/api/overview":
            send_json(self, db.stats_overview())
            return

        # GET /api/stats?group=
        if method == "GET" and path == "/api/stats":
            g = qs.get("group", ["server"])[0]
            col = {"server": "b.server", "account": "a.account_id", "item": "b.item"}.get(g, "b.server")
            send_json(self, db.stats_group(col, overview=qs.get("overview") == ["1"]))
            return

        # GET /api/inventory?group=
        if method == "GET" and path == "/api/inventory":
            group = qs.get("group", ["server"])[0]
            send_json(self, db.inventory(group if group in ("server", "account", "all") else "server"))
            return

        # GET /api/sales
        if method == "GET" and path == "/api/sales":
            send_json(self, rows_to_list(db.list_sales()))
            return

        # DELETE /api/sales/<id>
        if method == "DELETE" and len(parts) == 3 and parts[1] == "sales":
            db.delete_sale(int(parts[2]))
            send_json(self, {"ok": True})
            return

        if method == "POST" and path in ("/api/sales", "/api/sales/preview"):
            data = self._read_body()
            if "account_id" not in data:
                raise ValueError("请刷新库存，并重新选择要卖出的账号。")
            args = dict(item=data["item"], server=data["server"], price=data["price"],
                        qty=data["qty"], tax_rate=data.get("tax_rate", 0),
                        account_id=data["account_id"])
            if path.endswith("/preview"):
                send_json(self, db.sale_preview(**args,sale_date=data.get("sale_date")))
            else:
                result = db.sell_fifo(**args, sale_date=data["sale_date"], remark=data.get("remark", ""),
                                      expected_batches=data.get("batches"), details=True)
                send_json(self, dict(result, ok=True))
            return

        if method == "GET" and path == "/api/buys":
            key = qs.get("account_id", ["*"])[0]
            if key != "*":
                key = None if key == "null" else int(key)
            rows = db.list_buys(qs.get("item", [None])[0], qs.get("server", [None])[0], key)
            send_json(self, rows_to_list(rows))
            return

        if (method == "POST" and path == "/api/buys") or (
                method == "PUT" and len(parts) == 3 and parts[1] == "buys"):
            data = self._read_body()
            if method == 'POST' and data.get('account_id') is None:
                raise ValueError('请选择已登记的账号。')
            if not data.get("buy_date") or not data.get("server"):
                raise ValueError("请选择买入日期和区服。")
            args = (data["account_id"], data["item"], data["price"], data["qty"], data["server"],
                    data["buy_date"], data.get("remark", ""))
            bid = db.add_buy(*args) if method == "POST" else db.update_buy(int(parts[2]), *args)
            send_json(self, {"ok": True, "id": bid})
            return

        # DELETE /api/buys/<id>
        if method == "DELETE" and len(parts) == 3 and parts[1] == "buys":
            db.delete_buy(int(parts[2]))
            send_json(self, {"ok": True})
            return

        # GET /api/accounts
        if method == "GET" and path == "/api/accounts":
            send_json(self, rows_to_list(db.list_accounts()))
            return

        # POST /api/accounts
        if method == "POST" and path == "/api/accounts":
            b = self._read_body()
            aid = db.add_account(b.get("account_id", ""), b.get("zone", ""),
                                 b.get("server", ""), b.get("role", ""),
                                 b.get("remark", ""))
            send_json(self, {"ok": True, "id": aid})
            return

        # PUT /api/accounts/<id>
        if method == "PUT" and len(parts) == 3 and parts[1] == "accounts":
            b = self._read_body()
            db.update_account(int(parts[2]), b.get("account_id", ""), b.get("zone", ""),
                              b.get("server", ""), b.get("role", ""), b.get("remark", ""))
            send_json(self, {"ok": True})
            return

        # DELETE /api/accounts/<id>
        if method == "DELETE" and len(parts) == 3 and parts[1] == "accounts":
            db.delete_account(int(parts[2]))
            send_json(self, {"ok": True})
            return

        # GET /api/accounts/export
        if method == "GET" and path == "/api/accounts/export":
            rows = [[a["account_id"], a["zone"], a["server"], a["role"], a["remark"]]
                    for a in db.list_accounts()]
            send_csv(self, "accounts.csv", ["账号", "大区", "区服", "角色", "备注"], rows)
            return

        if (method == "POST" and len(parts) in (3, 4) and parts[1] in ("accounts", "inventory")
                and parts[2] == "import" and (len(parts) == 3 or parts[3] == "preview")):
            action = ledger_import.preview if len(parts) == 4 else ledger_import.commit
            send_json(self, action(parts[1], self._read_body()))
            return

        # GET /api/inventory/export（格式与库存页面显示一致：道具名/服务器/账户/单价/总价/库存数/备注）
        if method == "GET" and path == "/api/inventory/export":
            rows = []
            for r in db.inventory("all"):
                rows.append([r["item"], r["label"] or "", r["account"] or "",
                             r["price"], r["remain_cost"],
                             r["remain"], r["remark"] or ""])
            send_csv(self, "inventory.csv",
                     ["道具名称", "区服", "账户", "单价", "总价", "库存数量", "备注"], rows)
            return

        send_json(self, {"error": "Not found"}, 404)

    def do_GET(self):
        self._route()

    def do_POST(self):
        self._route()

    def do_PUT(self):
        self._route()

    def do_DELETE(self):
        self._route()

    def log_message(self, *args):
        pass


def main():
    try:
        db.init_db()
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        url = f"http://127.0.0.1:{server.server_port}/"
        if sys.stdout:
            print(f"游戏记账已启动：{url}  （关闭本窗口即停止）")
        if os.environ.get("GAME_LEDGER_NO_BROWSER") != "1":
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        market.current().launch()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception:
        import traceback
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_error.log"),
                      "w", encoding="utf-8") as f:
                traceback.print_exc(file=f)
        except Exception:
            pass


if __name__ == "__main__":
    main()
