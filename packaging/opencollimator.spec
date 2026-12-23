# PyInstaller spec: builds a self-contained app folder (no Python needed on the target machine).
# Run from the repository root:  pyinstaller packaging/opencollimator.spec
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
res = root / "src" / "opencollimator" / "resources"

# Skyshot plate solver, built from source by the release workflow into packaging/skyshot (optional)
skyshot = root / "packaging" / "skyshot"
skyshot_files = [(str(f), str(Path("skyshot") / f.relative_to(skyshot).parent))
                 for f in skyshot.rglob("*") if f.is_file()] if skyshot.is_dir() else []

a = Analysis(
    [str(root / "packaging" / "launch.py")],
    pathex=[str(root / "src")],
    datas=[(str(res), "opencollimator/resources")] + skyshot_files
    + (collect_data_files("libusb", includes=["_platform/macos/**", "*.txt", "LICENSE*"])
       if sys.platform == "darwin" else []),
    hiddenimports=["zwoasi", "serial", "serial.tools.list_ports"] + (["libusb"] if sys.platform == "darwin" else []) + (["win32com", "pythoncom"] if sys.platform == "win32" else []),
    excludes=["tkinter", "matplotlib", "cryptography", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OpenCollimator", console=False,
          icon=str(res / "icon.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="OpenCollimator")
if sys.platform == "darwin":
    sys.path.insert(0, str(root / "src"))
    from opencollimator import __version__

    app = BUNDLE(coll, name="OpenCollimator.app", icon=None, bundle_identifier="io.github.opencollimator",
                 info_plist={
                     # without this text macOS stops the app the moment it opens a webcam
                     "NSCameraUsageDescription": "OpenCollimator shows and measures the star seen by your camera.",
                     "CFBundleShortVersionString": __version__,
                     "CFBundleVersion": __version__,
                     "NSHighResolutionCapable": True,
                 })
