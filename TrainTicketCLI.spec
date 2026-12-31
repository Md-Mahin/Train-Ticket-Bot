# PyInstaller one-folder CLI build.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all


PROJECT_ROOT = Path(SPECPATH).resolve()


def without_downloaded_browsers(entries):
    excluded = {"ms-playwright", ".local-browsers", "local-browsers"}
    return [
        item
        for item in entries
        if not excluded.intersection(part.casefold() for part in Path(item[0]).parts)
    ]


playwright_datas, playwright_binaries, playwright_hiddenimports = collect_all(
    "playwright"
)

datas = without_downloaded_browsers(playwright_datas)
datas.append((str(PROJECT_ROOT / "booking_config.example.json"), "."))
binaries = without_downloaded_browsers(playwright_binaries)

a = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=playwright_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TrainTicketCLI",
    icon=str(PROJECT_ROOT / "train_logo.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TrainTicketCLI",
)
