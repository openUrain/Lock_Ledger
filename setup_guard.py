"""安装器的独立预检程序。标准输出只返回备份文件名或空库标记。"""
import ctypes
from ctypes import wintypes
import sqlite3
import sys

import ledger_schema


def desktop_running():
    """旧版没有互斥量。只比较可执行文件名，托盘里的窗口同样会被识别。"""
    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("usage", wintypes.DWORD),
            ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
            ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
            ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
            ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.exe.casefold() in {"lockledger.exe", "gameledger.exe"}:
                return True
            found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    finally:
        kernel.CloseHandle(snapshot)


def main():
    try:
        if sys.platform == "win32" and desktop_running():
            return 20
    except OSError:
        return 24
    try:
        path = ledger_schema.ledger_path()
        if ledger_schema.ledger_exists(path):
            print(ledger_schema.before_install(path).name)
        else:
            ledger_schema.backup_settings(path.parent, "before-install-1.3.10-"+ledger_schema.uuid.uuid4().hex)
            print("NO_LEDGER")
    except ledger_schema.IncompatibleLedger:
        return 22
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xff
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return 21
        if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return 22
        return 23
    except OSError:
        return 23
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
