# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['desktop.py'],
    pathex=[],
    binaries=[],
    datas=[('web', 'web'), ('icon.ico', '.'), ('artwork.sqlite', '.'), ('catalog/seed.json', 'catalog'),
           ('catalog/icons', 'catalog/icons')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'lxml', 'jinja2', 'yaml', 'psutil', 'charset_normalizer'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LockLedger',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
    version='release_version_info.txt',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='LockLedger',
)

# 安装器先释放这一个自包含的预检程序，无需加载或覆盖原安装目录。
guard = Analysis(['setup_guard.py'], pathex=[], binaries=[], datas=[], hiddenimports=[],
                 excludes=['webview', 'openpyxl', 'tkinter', 'numpy', 'PIL'])
guard_exe = EXE(PYZ(guard.pure), guard.scripts, guard.binaries, guard.datas, [],
                name='LockLedgerBackup', console=True, version='release_version_info.txt', upx=False, icon=['icon.ico'])
