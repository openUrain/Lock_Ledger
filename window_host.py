"""Lock账本 Windows 窗口生命周期。原生控件只从 WinForms UI 线程操作。"""
import ctypes
from ctypes import wintypes
import hashlib
import json
import mmap
import os
from pathlib import Path
import threading

TITLE = "Lock账本"
ROOT = Path(__file__).resolve().parent


def appearance_values(values):
    clean = {}
    if isinstance(values, dict):
        if isinstance(values.get("separate"), bool):
            clean["separate"] = values["separate"]
        for key in ("unified", "chinese", "latin", "digits"):
            name = values.get(key)
            if isinstance(name, str) and len(name) <= 128 and name.isprintable():
                clean[key] = name
        for key in ("profit", "loss"):
            if values.get(key) in ("red", "orange", "ochre", "green", "teal", "blue", "purple", "pink"):
                clean[key] = values[key]
    return clean


USER = ctypes.WinDLL("user32", use_last_error=True)
KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
KERNEL.CreateEventW.restype = wintypes.HANDLE
KERNEL.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
KERNEL.WaitForSingleObject.restype = wintypes.DWORD
KERNEL.SetEvent.argtypes = KERNEL.CloseHandle.argtypes = (wintypes.HANDLE,)
USER.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
USER.SetForegroundWindow.argtypes = (wintypes.HWND,)
USER.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
USER.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class Instance:
    """相同 Windows 会话和账本路径只允许一个桌面窗口。自动重置事件可接住启动中的唤醒。"""

    def __init__(self, database):
        path = os.path.normcase(os.path.realpath(database)).encode('utf-8')
        name = "Local\\LockLedger." + hashlib.sha256(path).hexdigest()[:24]
        self.event = KERNEL.CreateEventW(None, False, False, name)
        exists = ctypes.get_last_error() == 183
        if not self.event:
            raise ctypes.WinError(ctypes.get_last_error())
        self.primary = not exists
        self.owner = mmap.mmap(-1, 4, tagname=name + ".Owner")
        self.thread = None
        self.stopping = False
        if exists:
            pid = int.from_bytes(self.owner[:], "little")
            if pid:
                USER.AllowSetForegroundWindow(pid)
            KERNEL.SetEvent(self.event)
        else:
            self.owner[:] = os.getpid().to_bytes(4, "little")

    def listen(self, on_wake):
        def wait():
            while KERNEL.WaitForSingleObject(self.event, 0xffffffff) == 0:
                if self.stopping:
                    break
                on_wake()
        self.thread = threading.Thread(target=wait, daemon=True, name="window-wake")
        self.thread.start()

    def close(self):
        if self.thread:
            self.stopping = True
            KERNEL.SetEvent(self.event)
            self.thread.join()
        self.owner.close()
        KERNEL.CloseHandle(self.event)


class WindowHost:
    def __init__(self, instance, data_dir):
        self.instance = instance
        self.prefs = Path(data_dir) / "window-preferences.json"
        self.form = self.tray = None
        self.exiting = False
        self.maximized = False
        self.native_drag = False
        self.close_to_tray = True
        self.close_confirmed = False
        self.close_pending = False
        self.ui_ready = False
        self.light = True
        self.appearance = {}
        self.settings_form = None
        self.batches_collapsed = False
        try:
            settings = json.loads(self.prefs.read_text(encoding="utf-8"))
            if isinstance(settings, dict):
                # 旧版也会把默认退出写进配置，只有新版明确确认过的选择才能跳过询问。
                if settings.get("close_confirmed") is True and isinstance(settings.get("close_to_tray"), bool):
                    self.close_to_tray = settings["close_to_tray"]
                    self.close_confirmed = True
                self.light = settings.get("light") is not False
                self.appearance = appearance_values(settings.get("appearance"))
                self.batches_collapsed = settings.get("batches_collapsed") is True
        except (OSError, ValueError):
            pass
        self.write_lock = threading.Lock()

    def preferences(self, close_to_tray, light, batches_collapsed=None, appearance=None):
        if any(v is not None and not isinstance(v, bool) for v in (close_to_tray, light)):
            raise ValueError("窗口设置无效")
        changes = appearance_values(appearance)
        if appearance is not None and changes != appearance:
            raise ValueError("外观设置无效")
        if batches_collapsed is not None and not isinstance(batches_collapsed, bool):
            raise ValueError("明细栏设置无效")
        with self.write_lock:
            if light is None:
                light = self.light
            appearance = self.appearance | changes
            # 只改配色或收起明细不会替用户确认关闭方式。
            confirmed = self.close_confirmed or close_to_tray is not None
            if close_to_tray is None:
                close_to_tray = self.close_to_tray
            if batches_collapsed is None:
                batches_collapsed = self.batches_collapsed
            tmp = self.prefs.with_suffix(".tmp")
            data = dict(close_confirmed=confirmed, close_to_tray=close_to_tray,
                        light=light, batches_collapsed=batches_collapsed, appearance=appearance)
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.prefs)
            self.close_to_tray = close_to_tray
            self.close_confirmed = confirmed
            self.light = light
            self.appearance = appearance
            self.batches_collapsed = batches_collapsed
        self.dispatch(self.notify_preferences)

    def display_state(self):
        return dict(light=self.light, appearance=self.appearance, close_to_tray=self.close_to_tray,
                    close_confirmed=self.close_confirmed, tray=self.tray is not None)

    def notify_preferences(self):
        message = json.dumps({"preferences": self.display_state()})
        for form in (self.form, self.settings_form):
            if form is not None and not form.IsDisposed:
                core = form.webview.CoreWebView2
                if core is not None:
                    core.PostWebMessageAsJson(message)

    def attach(self, window):
        from System import Action
        from System.Drawing import Icon, Size
        from System.Windows.Forms import CloseReason, FormWindowState, NotifyIcon, Screen
        import tray_menu
        self.action = Action
        self.states = FormWindowState
        self.screen = Screen
        form = self.form = window.native
        self.icon = Icon(str(ROOT / "icon.ico"))
        form.Icon = self.icon

        def closing(sender, args):
            if self.settings_form is not None and not self.settings_form.IsDisposed:
                self.settings_form.Close()
            if (not self.exiting and args.CloseReason == CloseReason.UserClosing
                    and self.tray and self.tray.Visible):
                if not self.close_confirmed:
                    args.Cancel = True
                    if form.WindowState == self.states.Minimized or not form.Visible:
                        self.restore_window()
                    if self.ui_ready and form.webview.CoreWebView2 is not None:
                        form.webview.CoreWebView2.PostWebMessageAsJson('{"askClose":true}')
                    else:
                        self.close_pending = True
                    return
                if self.close_to_tray:
                    args.Cancel = True
                    form.Hide()
                    return
            self.exiting = True
            self.dispose_tray()

        def request_close(*_):
            # WebView2 的关闭事件不需要再往已销毁的页面回传结果。
            self.dispatch(form.Close)

        def webview_ready(sender, args):
            if args.IsSuccess:
                sender.CoreWebView2.WindowCloseRequested += request_close
                try:
                    sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
                    self.native_drag = True
                except Exception:
                    # 旧版 WebView2 仍可通过窗口消息拖动。
                    self.native_drag = False

        def resized(*_):
            if form.WindowState == self.states.Minimized:
                return
            maximized = form.WindowState == self.states.Maximized
            if self.maximized != maximized:
                self.maximized = maximized
                if not maximized:
                    form.MaximumSize = Size.Empty
                core = form.webview.CoreWebView2
                if core is not None:
                    core.PostWebMessageAsJson(json.dumps({"maximized": maximized}))

        form.webview.CoreWebView2InitializationCompleted += webview_ready
        form.FormClosing += closing
        form.Resize += resized
        self.menu = tray_menu.create(self)
        self.tray = NotifyIcon()
        self.tray.Icon = self.icon
        self.tray.Text = TITLE
        self.tray.ContextMenuStrip = self.menu
        self.tray.DoubleClick += self.restore_window
        self.tray.Visible = True
        self.instance.listen(lambda: self.dispatch(self.restore_window))

    def dispatch(self, callback):
        if not self.exiting and self.form and not self.form.IsDisposed:
            self.form.BeginInvoke(self.action(callback))

    def restore_window(self, *_):
        self.form.Show()
        hwnd = self.form.Handle.ToInt64()
        if self.form.WindowState == self.states.Minimized:
            USER.ShowWindow(hwnd, 9)  # SW_RESTORE
        self.form.Activate()
        USER.SetForegroundWindow(hwnd)

    def exit_app(self, *_):
        self.exiting = True
        self.form.Close()

    def dispose_tray(self):
        if self.tray is not None:
            self.tray.Visible = False
            self.tray.Dispose()
            self.menu.Dispose()
            self.tray = None

    def command(self, name):
        def perform():
            form = self.form
            if name == "minimize":
                form.WindowState = self.states.Minimized
            elif name == "maximize":
                if self.maximized:
                    form.WindowState = self.states.Normal
                else:
                    form.MaximumSize = self.screen.FromControl(form).WorkingArea.Size
                    form.WindowState = self.states.Maximized
            elif name == "close":
                form.Close()
            elif name == "drag" or name in EDGES:
                if USER.GetAsyncKeyState(1) & 0x8000:
                    USER.ReleaseCapture()
                    # WM_SYSCOMMAND 交给系统处理移动和缩放，保留键盘与 DPI 行为。
                    cmd = 0xF012 if name == "drag" else 0xF000 + EDGES[name]
                    USER.PostMessageW(form.Handle.ToInt64(), 0x0112, cmd, 0)
        self.dispatch(perform)


EDGES = {"w": 1, "e": 2, "n": 3, "nw": 4, "ne": 5, "s": 6, "sw": 7, "se": 8}
