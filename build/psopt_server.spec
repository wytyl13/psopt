# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = [('C:/Users/weiyutao/.conda/envs/psopt/lib/site-packages/highspy.libs', 'highspy.libs')]
hiddenimports = ['api.server.psopt_server']
tmp_ret = collect_all('gurobipy')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['C:/Users/weiyutao/20260823/psopt/run_server.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['C:/Users/weiyutao/20260823/psopt/scripts/exe_rthook.py'],
    excludes=['matplotlib', 'openpyxl', 'scipy.stats', 'sqlite3', 'pytest', '_pytest', 'tomli', 'scipy.cluster', 'scipy.datasets', 'scipy.fft', 'scipy.fftpack', 'scipy.integrate', 'scipy.interpolate', 'scipy.io', 'scipy.misc', 'scipy.ndimage', 'scipy.odr', 'scipy.optimize', 'scipy.signal', 'scipy.special', 'scipy.spatial'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='psopt_server',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
