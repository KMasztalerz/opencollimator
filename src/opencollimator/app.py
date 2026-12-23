"""Application entry point."""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="opencollimator", description="Real-time star collimation for telescopes")
    ap.add_argument("--simulator", action="store_true", help="start with the simulated camera and mount")
    ap.add_argument("--video", help="open a SER/AVI video on start")
    ap.add_argument("--loop", action="store_true", help="loop the video")
    args = ap.parse_args(argv)

    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("OpenCollimator")
    app.setOrganizationName("OpenCollimator")
    from pathlib import Path

    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "resources" / "icon.png")))
    win = MainWindow()
    from .ui import theme
    app.setStyleSheet(theme.STYLESHEET)
    win.show()
    if args.simulator:
        idx = win.cmb_camera.count() - 1  # the simulator is always last
        win.cmb_camera.setCurrentIndex(idx)
        win._camera_selected(idx)
        win.settings.last_mount = "Simulator"
        win.connect_mount()
    elif args.video:
        from pathlib import Path

        from .drivers.camera.video import VideoFileCamera
        win.chk_loop.setChecked(args.loop)
        win.start_capture(lambda: VideoFileCamera(args.video, loop=args.loop), Path(args.video).name)
    return app.exec()
