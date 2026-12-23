# PyInstaller build recipe. Run through build.ps1, not directly.
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "assets", "icon.ico"), "assets")]
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")   # bundled ffmpeg.exe
datas += collect_data_files("soundcard")                            # WASAPI C headers it loads at runtime

hidden = collect_submodules("dxcam") + collect_submodules("soundcard") + [
    "comtypes", "comtypes.client", "comtypes.stream", "PIL._tkinter_finder",
]

a = Analysis(
    [os.path.join(ROOT, "app.py")],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "scipy", "pandas", "IPython", "pytest", "setuptools"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ScreenRecorder",
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    version=os.path.join(SPECPATH, "version_info.txt"),
    console=False,
    upx=False,          # UPX-packed files trigger antivirus false positives
    disable_windowed_traceback=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ScreenRecorder", upx=False)
