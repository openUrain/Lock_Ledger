# -*- mode: python ; coding: utf-8 -*-
a = Analysis(
    ['preview.py'], pathex=[], binaries=[],
    datas=[('web', 'web'), ('icon.ico', '.'), ('artwork.sqlite', '.'), ('catalog', 'catalog')],
    hiddenimports=[], noarchive=False,
    excludes=['numpy', 'lxml', 'jinja2', 'yaml', 'psutil', 'charset_normalizer', 'tkinter'],
)
exe = EXE(
    PYZ(a.pure), a.scripts, a.binaries, a.datas, [],
    name='LockLedgerPreview', console=False, upx=False,
    icon=['icon.ico'], version='version_info.txt',
)
