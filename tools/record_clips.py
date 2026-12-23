"""Record the website demo clips from the simulator, offscreen, with burned-in captions.

    QT_QPA_PLATFORM=offscreen python tools/record_clips.py OUT_DIR [demo screws stacked find still]

Writes demo-collimate-simulator.mp4, clip-screws.mp4, clip-stacked.mp4, clip-find.mp4 and
sim-in-focus.png. Needs ffmpeg. Settings go to a temporary folder, never the user's own.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("OPENCOLLIMATOR_OFFLINE", "1")  # random background field, no download

from PySide6.QtCore import QEventLoop, QRect, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

FPS = 15
SIZE = (1440, 900)
OUT = (1600, 900)  # video frame size


class Recorder:
    def __init__(self, win, out: Path):
        self.win, self.out = win, out
        self.caption = ""
        self.frames = 0
        self.extra = []  # dialogs to draw over the window
        self.every = 1  # keep every n-th frame (time-lapse)
        self._n = 0
        self.timer = QTimer()
        self.timer.setInterval(int(1000 / FPS))
        self.timer.timeout.connect(self.shot)
        self.tmp = Path(tempfile.mkdtemp()) / "frames"
        self.tmp.mkdir()

    def image(self) -> QImage:
        # every frame on the same canvas: the window can change size while widgets appear
        win = self.win.grab().toImage()
        img = QImage(OUT[0], OUT[1], QImage.Format_RGB888)
        img.fill(QColor(8, 14, 32))
        p = QPainter(img)
        sc = min(OUT[0] / win.width(), OUT[1] / win.height())
        tw, th = int(win.width() * sc), int(win.height() * sc)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(QRect((OUT[0] - tw) // 2, 0, tw, th), win)
        for d in self.extra:
            if d.isVisible():
                g = d.grab()
                p.setPen(QColor(0, 0, 0, 90))
                x = img.width() - g.width() - 24
                y = 90
                p.fillRect(QRect(x - 2, y - 2, g.width() + 4, g.height() + 4), QColor(0, 0, 0, 120))
                p.drawPixmap(x, y, g)
        if self.caption:
            f = QFont()
            f.setPixelSize(26)
            f.setBold(True)
            p.setFont(f)
            h = 58
            r = QRect(0, img.height() - h, img.width(), h)
            p.fillRect(r, QColor(8, 14, 32, 215))
            p.setPen(QColor(235, 240, 255))
            p.drawText(r, Qt.AlignCenter, self.caption)
        p.end()
        return img

    def shot(self) -> None:
        self._n += 1
        if self._n % self.every:
            return
        self.image().save(str(self.tmp / f"{self.frames:05d}.jpg"), "JPG", 92)
        self.frames += 1

    def start(self):
        self.timer.start()

    def finish(self) -> None:
        self.timer.stop()
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(self.tmp / "%05d.jpg"),
                        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-crf", "23", "-movflags", "+faststart", str(self.out)], check=True)
        print(f"{self.out}: {self.frames / FPS:.1f} s")


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def ramp(setter, a: float, b: float, seconds: float, steps_per_s: int = 15) -> None:
    n = max(1, int(seconds * steps_per_s))
    for i in range(n + 1):
        setter(a + (b - a) * i / n)
        wait(int(1000 / steps_per_s))


def new_window(tmp: Path):
    from opencollimator.config import Settings
    from opencollimator.drivers.camera.simulator import shared_sky

    Settings.path = staticmethod(lambda: tmp / "settings.json")
    from opencollimator.ui.main_window import MainWindow

    s = Settings()
    s.sim_slow_prompt = False
    w = MainWindow(s)
    w.resize(*SIZE)
    w.show()
    sky = shared_sky()
    return w, sky


def settle(w, sky, defocus: float, collim=(0.18, -0.10), exposure=10):
    w.practice.focus.setValue(defocus)
    with sky.lock:
        sky.collim_x, sky.collim_y = collim
        sky.star_x, sky.star_y = sky.width / 2, sky.height / 2
    w.spn_exp.setValue(exposure)


def demo(out: Path, tmp: Path) -> None:
    w, sky = new_window(tmp / "demo")
    w.settings.sim_mount = False
    w.start_practice()
    settle(w, sky, 0, (0.13, -0.08), 4)
    w.spn_gain.setValue(25)  # in focus: low gain so the coma flare shows instead of a saturated blob
    wait(2500)
    r = Recorder(w, out)
    r.start()
    r.caption = "In focus, the star looks fine, but the telescope is badly collimated"
    wait(3500)
    r.caption = "Defocus until the focus hint says the ring is the right size"
    w.spn_exp.setValue(10)
    w.spn_gain.setValue(100)
    target = w.focus_target().r_best
    ramp(lambda v: w.practice.focus.setValue(v), 0, target, 3.0)
    wait(2000)
    r.caption = "The arrow shows which way the shadow is off centre"
    wait(3000)
    r.caption = "Auto-collimation turns the (simulated) screws until the shadow is centred (4x speed)"
    w.show_motors()
    d = w.motor_dialog
    r.extra = [d]
    d.driver.setCurrentText("Simulator")
    d.dry.setChecked(False)
    d._connect()
    wait(500)
    d._start(True)
    r.every = 4
    t0 = time.monotonic()
    while time.monotonic() - t0 < 90:
        wait(250)
        if w.autocol.state.name in ("DONE", "FAILED", "IDLE") and time.monotonic() - t0 > 3:
            break
    print("auto-collimation:", w.autocol.state.name, f"{time.monotonic() - t0:.0f} s")
    r.every = 1
    r.caption = "Collimated"
    wait(2000)
    d.hide()
    r.extra = []
    r.caption = "Refocus: a clean, round star"
    w.spn_exp.setValue(4)
    w.spn_gain.setValue(25)
    ramp(lambda v: w.practice.focus.setValue(v), target, 0, 2.5)
    wait(3500)
    r.finish()
    w.stop_capture()
    w.close()


def screws(out: Path, tmp: Path) -> None:
    w, sky = new_window(tmp / "screws")
    w.settings.sim_mount = False
    w.start_practice()
    settle(w, sky, 60, (0.17, 0.0))
    w.practice.best_focus()
    wait(2500)
    r = Recorder(w, out)
    r.start()
    r.caption = "Practice telescope: three screws, laid out as the camera sees the mirror"
    wait(2500)
    r.caption = "Turn the screws on the side the arrow points to, and watch the arrow shrink"
    w.practice.step_group.buttons()[2].click()  # Coarse
    wait(600)
    for _ in range(5):  # screws 2 and 3 move the shadow sideways together
        w.practice.pad.turn(1, 1)
        wait(350)
        w.practice.pad.turn(2, -1)
        wait(350)
    wait(1500)
    r.caption = "Centred: the shadow sits in the middle of the ring"
    wait(3000)
    r.finish()
    w.stop_capture()
    w.close()


def stacked(out: Path, tmp: Path) -> None:
    w, sky = new_window(tmp / "stacked")
    w.settings.sim_mount = False
    sky.quality = "high"
    w.start_practice()
    w.practice.chk_turb.setChecked(True)
    settle(w, sky, 60, (0.10, -0.06), 4)
    w.practice.best_focus()
    wait(2500)
    r = Recorder(w, out)
    r.start()
    r.caption = "Short exposures in turbulent air: the live ring shimmers"
    wait(3500)
    r.caption = "Stacked view: a running average of the last frames, steady enough to read"
    w.chk_stacked.setChecked(True)
    wait(5000)
    r.caption = "Turn a screw: the stack follows within a few seconds"
    w.practice.pad.turn(0, -1)
    w.practice.pad.turn(0, -1)
    wait(5000)
    r.finish()
    w.practice.chk_turb.setChecked(False)
    w.chk_stacked.setChecked(False)
    w.stop_capture()
    w.close()


def find(out: Path, tmp: Path) -> None:
    w, sky = new_window(tmp / "find")
    w.start_practice()
    w.practice.focus.setValue(30)
    wait(3000)
    w.show_find_star()
    d = w.find_dialog
    r = Recorder(w, out)
    r.extra = [d]
    r.start()
    r.caption = "Find a star: bright single stars high in the sky, nearest first"
    wait(3000)
    d.table.selectRow(0)
    wait(800)
    r.caption = "Go and search: GoTo, then a spiral search until the star is in view"
    d.go(search=True)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 25:
        wait(250)
        if w.finder.state.name in ("FOUND", "FAILED", "IDLE") and time.monotonic() - t0 > 4:
            break
    r.caption = "Found: Centre it puts the star in the middle"
    w.centre_star()
    wait(4000)
    r.finish()
    d.hide()
    w.stop_capture()
    w.close()


def still(out: Path, tmp: Path) -> None:
    w, sky = new_window(tmp / "still")
    w.settings.sim_mount = False
    sky.quality = "high"
    w.start_practice()
    settle(w, sky, 0, (0.0, 0.0), 40)
    wait(5000)
    r = Recorder(w, out)
    r.image().save(str(out))
    print(out)
    w.stop_capture()
    w.close()


JOBS = {"demo": ("demo-collimate-simulator.mp4", demo), "screws": ("clip-screws.mp4", screws),
        "stacked": ("clip-stacked.mp4", stacked), "find": ("clip-find.mp4", find),
        "still": ("sim-in-focus.png", still)}


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    jobs = sys.argv[2:] or list(JOBS)
    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841
    tmp = Path(tempfile.mkdtemp())
    for j in jobs:
        name, fn = JOBS[j]
        fn(out / name, tmp)


if __name__ == "__main__":
    main()
