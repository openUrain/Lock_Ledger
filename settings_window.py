"""独立设置窗口。仅在第一次点击齿轮时加载，使用主窗口的消息循环。"""
import ctypes
from ctypes import wintypes as w

from window_host import USER


def installed_fonts():
    """Windows 字体族按字符集枚举，略过竖排别名和符号专用字体。"""
    class EnumLogFont(ctypes.Structure):
        _fields_ = [("metrics", w.LONG * 5), ("style", w.BYTE * 3),
                    ("charset", w.BYTE), ("flags", w.BYTE * 4), ("face", w.WCHAR * 32),
                    ("full", w.WCHAR * 64)]

    groups = {"chinese": set(), "latin": set()}
    callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(EnumLogFont), ctypes.c_void_p, w.DWORD, w.LPARAM)

    @callback
    def collect(ptr, metrics, kind, param):
        font = ptr.contents
        name = font.face
        # lfFaceName 最长 31 字符。保留本地化族名，截断时改用完整的字体名。
        suffix = font.full.removeprefix(name)
        if name and font.full.startswith(name) and suffix and (len(name) == 31 or not suffix[0].isspace()):
            name = font.full
        if kind & 4 and name and not name.startswith("@") and name.isprintable():
            if font.charset in (134, 136):
                groups["chinese"].add(name)
            if font.charset == 0:
                groups["latin"].add(name)
        return 1

    gdi = ctypes.WinDLL("gdi32")
    gdi.EnumFontFamiliesExW.argtypes = (w.HDC, ctypes.POINTER(EnumLogFont), callback, w.LPARAM, w.DWORD)
    USER.GetDC.restype = w.HDC
    USER.ReleaseDC.argtypes = (w.HWND, w.HDC)
    dc = USER.GetDC(None)
    try:
        gdi.EnumFontFamiliesExW(dc, ctypes.byref(EnumLogFont(charset=1)), collect, 0, 0)
    finally:
        USER.ReleaseDC(None, dc)
    return {key: sorted(names, key=str.casefold) for key, names in groups.items()}


class SettingsApi:
    def __init__(self, host):
        self._host = host

    def read_settings(self):
        return self._host.display_state()

    def fonts(self):
        return installed_fonts()

    def change(self, patch):
        values = dict(patch)
        self._host.preferences(values.pop("close_to_tray", None), values.pop("light", None),
                               appearance=values)
        return self.read_settings()

    def control(self, name):
        def perform():
            form = self._window.native
            if form.IsDisposed:
                return
            if name == "close":
                form.Close()
            elif name == "minimize":
                form.WindowState = self._host.states.Minimized
            elif name == "drag" and USER.GetAsyncKeyState(1) & 0x8000:
                USER.ReleaseCapture()
                USER.PostMessageW(form.Handle.ToInt64(), 0x0112, 0xF012, 0)
        self._host.dispatch(perform)


def show(host, url):
    import webview
    form = host.settings_form
    if form is not None and not form.IsDisposed:
        if form.WindowState == host.states.Minimized:
            form.WindowState = host.states.Normal
        form.Activate()
        USER.SetForegroundWindow(form.Handle.ToInt64())
        return

    api = SettingsApi(host)
    window = webview.create_window(
        "设置 · Lock账本", url, width=858, height=664, min_size=(684, 450),
        frameless=True, easy_drag=False, resizable=False, js_api=api,
        background_color="#ffffff" if host.light else "#1a2029")
    api._window = window
    form = host.settings_form = window.native
    form.Icon = host.icon
    area = host.screen.FromControl(host.form).WorkingArea
    form.Height = min(form.Height, area.Height)
    form.Width = min(form.Width, area.Width)
    form.Left = max(area.Left, min(area.Right - form.Width, host.form.Left + (host.form.Width - form.Width) // 2))
    form.Top = max(area.Top, min(area.Bottom - form.Height, host.form.Top + (host.form.Height - form.Height) // 2))

    def closed(*_):
        if host.settings_form is form:
            host.settings_form = None

    form.FormClosed += closed

