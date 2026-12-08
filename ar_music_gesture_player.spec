# -*- mode: python ; coding: utf-8 -*-
import importlib.util
from PyInstaller.utils.hooks import collect_all

datas = [("hand_landmarker.task", ".")]
binaries = []
hiddenimports = []

for pkg in ("mediapipe", "cv2", "PIL", "websockets"):
    p_datas, p_bins, p_hidden = collect_all(pkg)
    datas += p_datas
    binaries += p_bins
    hiddenimports += p_hidden

for opt_pkg in ("pyaudiowpatch", "imageio_ffmpeg"):
    if importlib.util.find_spec(opt_pkg) is not None:
        p_datas, p_bins, p_hidden = collect_all(opt_pkg)
        datas += p_datas
        binaries += p_bins
        hiddenimports += p_hidden

a = Analysis(
    ["soundcloud_ar_player.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ARMusicGesturePlayer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="ARMusicGesturePlayer",
)
