"""Lock账本桌面入口。先判定单实例，联网同步在后台进行。"""
import socket
from pathlib import Path
import threading

import db
from window_host import Instance, TITLE, WindowHost


class Api:
    """仅向本机页面提供窗口操作和显式选择的 CSV 保存。"""

    def __init__(self, host):
        self._host = host
        self._window = None

    def window_state(self):
        host = self._host
        host.ui_ready = True
        pending, host.close_pending = host.close_pending, False
        return {**host.display_state(), "maximized": host.maximized, "askClose": pending,
                "native_drag": host.native_drag,
                "batches_collapsed": host.batches_collapsed}

    def open_settings(self):
        from settings_window import show
        self._host.dispatch(lambda: show(self._host, self._settings_url))

    def window_action(self, name):
        self._host.command(name)

    def save_preferences(self, close_to_tray, light, batches_collapsed=None):
        self._host.preferences(close_to_tray, light, batches_collapsed)

    def save_export(self, filename, content):
        import webview
        if filename not in {"inventory.csv", "accounts.csv"}:
            return False
        result = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename=filename, file_types=('CSV 文件 (*.csv)',))
        if not result:
            return False
        path = result[0] if isinstance(result, (tuple, list)) else result
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write(content.removeprefix("\ufeff"))
        return True


def make_server():
    import server
    class DesktopServer(server.ThreadingHTTPServer):
        # Windows 上 SO_REUSEADDR 会让两个账本同时绑定一个端口，可能串用界面和数据。
        allow_reuse_address = False
        request_queue_size = 32

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    return DesktopServer(("127.0.0.1", 0), server.Handler)


def main(initialize=db.init_db):
    instance = Instance(db.DB_PATH)
    try:
        if not instance.primary:
            return
        import webview
        try:
            initialize()
        except Exception as exc:
            import ctypes
            import ledger_schema
            reason = (str(exc) if isinstance(exc, ledger_schema.IncompatibleLedger)
                      else "请检查磁盘空间、目录权限和文件占用。")
            ctypes.windll.user32.MessageBoxW(
                None, "账本未能打开，本次数据库升级没有提交。\n" + reason +
                "\n请保留原文件。已完成的备份位于\n" + str(Path(db.BASE_DIR) / "backups"), TITLE, 0x10)
            return
        data_dir = Path(db.BASE_DIR)
        data_dir.mkdir(parents=True, exist_ok=True)
        host = WindowHost(instance, data_dir)
        with make_server() as httpd:
            httpd.window_host = host
            httpd.preview = initialize is not db.init_db
            thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .05},
                                      daemon=True, name="local-ledger")
            thread.start()
            import market
            market.current().launch()
            try:
                api = Api(host)
                api._settings_url = f"http://127.0.0.1:{httpd.server_port}/settings.html"
                window = webview.create_window(
                    TITLE, f"http://127.0.0.1:{httpd.server_port}/?desktop=1",
                    width=1280, height=820, min_size=(1000, 640),
                    background_color="#f4f6fa" if host.light else "#0e1116",
                    frameless=True, easy_drag=False, js_api=api)
                api._window = window
                window.events.before_show += host.attach
                webview.start(gui="edgechromium", private_mode=False, storage_path=str(data_dir / "webdata"))
            finally:
                host.dispose_tray()
                httpd.shutdown()
                thread.join()
    finally:
        instance.close()


if __name__ == "__main__":
    main()
