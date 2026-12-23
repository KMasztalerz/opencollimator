"""Practice telescope panel: the simulator's three collimation screws, laid out as on the mirror."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from . import theme
from .widgets import SliderRow

STEPS = (("Fine", 0.02), ("Normal", 0.05), ("Coarse", 0.2))


class MirrorPad(QWidget):
    """Mirror seen from the camera, with a − / + pair at each screw. No dragging or knob turning."""

    def __init__(self, sky, parent=None):
        super().__init__(parent)
        self.sky = sky
        self.setObjectName("plain")
        self.setMinimumHeight(250)
        self.turns = [0.0, 0.0, 0.0]
        self.step = 0.05
        self.buttons = []
        self.labels = []
        for i in range(3):
            minus, plus = QToolButton(self), QToolButton(self)
            minus.setText("−")
            plus.setText("+")
            for b, sgn in ((minus, -1), (plus, 1)):
                b.setFixedSize(30, 28)
                b.setAutoRepeat(True)  # hold to keep turning
                b.setAutoRepeatDelay(400)
                b.setAutoRepeatInterval(150)
                b.setToolTip(f"Screw {i + 1}: turn {'anticlockwise' if sgn < 0 else 'clockwise'} by one step")
                b.clicked.connect(lambda _=False, i=i, sgn=sgn: self.turn(i, sgn))
            lbl = QLabel(self)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setObjectName("muted")
            self.buttons.append((minus, plus))
            self.labels.append(lbl)
        self._update_labels()

    def turn(self, i: int, sgn: int) -> None:
        self.sky.turn_screw(i, sgn * self.step)
        self.turns[i] += sgn * self.step
        self._update_labels()

    def reset_counts(self) -> None:
        self.turns = [0.0, 0.0, 0.0]
        self._update_labels()

    def _update_labels(self) -> None:
        for i, lbl in enumerate(self.labels):
            lbl.setText(f"Screw {i + 1}  {self.turns[i]:+.2f}")
            lbl.adjustSize()
        self._place()

    def _geometry(self):
        w, h = self.width(), self.height()
        r = min(w * 0.33, h * 0.30)
        return QPointF(w / 2, h / 2), r

    def _place(self) -> None:
        c, r = self._geometry()
        for i, ang in enumerate(self.sky.screw_angles_deg):
            a = math.radians(ang)  # image coordinates: 0 = right, 90 = down, as in the star view
            p = c + QPointF(math.cos(a), math.sin(a)) * (r * 1.02)
            minus, plus = self.buttons[i]
            minus.move(int(p.x() - 31), int(p.y() - 14))
            plus.move(int(p.x() + 1), int(p.y() - 14))
            lbl = self.labels[i]
            below = math.sin(a) > -0.3
            lbl.move(int(p.x() - lbl.width() / 2), int(p.y() + (16 if below else -16 - lbl.height())))

    def resizeEvent(self, e) -> None:  # noqa: N802
        self._place()
        super().resizeEvent(e)

    def paintEvent(self, _) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geometry()
        p.setPen(QPen(QColor(theme.BORDER), 2))
        p.setBrush(QColor(theme.FIELD))
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(theme.MUTED), 1, Qt.DashLine))
        p.drawEllipse(c, r * 0.33, r * 0.33)
        # spokes to each screw, so the layout reads as one triangle
        p.setPen(QPen(QColor(theme.BORDER), 1))
        pts = []
        for ang in self.sky.screw_angles_deg:
            a = math.radians(ang)
            pts.append(c + QPointF(math.cos(a), math.sin(a)) * r)
        for a_, b_ in ((0, 1), (1, 2), (2, 0)):
            p.drawLine(pts[a_], pts[b_])


class PracticePanel(QWidget):
    """Everything for the simulated telescope in one place: screws, focus, seeing, quality."""

    def __init__(self, sky, settings, log=print, parent=None):
        super().__init__(parent)
        self.sky, self.settings, self.log = sky, settings, log
        self.setObjectName("plain")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        tip = QLabel("Screws as the camera sees the mirror. Press − or + and watch the arrow shrink.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        v.addWidget(tip)
        self.pad = MirrorPad(sky)
        v.addWidget(self.pad)
        h = QHBoxLayout()
        h.addWidget(QLabel("Step"))
        self.step_group = QButtonGroup(self)
        for name, val in STEPS:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setToolTip(f"{val:g} turn per press")
            b.setChecked(abs(val - self.pad.step) < 1e-9)
            b.toggled.connect(lambda on, val=val: on and setattr(self.pad, "step", val))
            self.step_group.addButton(b)
            h.addWidget(b, 1)
        v.addLayout(h)
        self.focus = SliderRow("Focus (ring radius)", 0, 200, sky.defocus_px, 0, " px",
                               tip="0 is in focus. Best focus for collimating sets the size the focus hint aims for.")
        self.focus.value_changed.connect(lambda x: setattr(self.sky, "defocus_px", float(x)))
        v.addWidget(self.focus)
        h = QHBoxLayout()
        self.btn_best = QPushButton("Best focus for collimating")
        self.btn_best.setToolTip("Set the ring to the size the focus hint aims for (from aperture, "
                                 "obstruction, seeing and image scale)")
        self.btn_best.clicked.connect(self.best_focus)
        self.btn_infocus = QPushButton("In focus")
        self.btn_infocus.setToolTip("Focus the star (for the final in-focus check)")
        self.btn_infocus.clicked.connect(lambda: self.focus.setValue(0))
        h.addWidget(self.btn_best, 2)
        h.addWidget(self.btn_infocus, 1)
        v.addLayout(h)
        #: set by the main window: returns the ring radius (camera px) the focus hint aims for
        self.target_radius = None
        self.seeing = SliderRow("Seeing", 0, 6, sky.seeing_px, 1, " px",
                                tip="Atmospheric blur (sigma). Larger is a worse night.")
        self.seeing.value_changed.connect(self._seeing)
        v.addWidget(self.seeing)
        self.chk_hq = QCheckBox("High-quality optics")
        self.chk_hq.setToolTip("Diffraction, several colours, spider vanes and moving air: the same physics as "
                               "the star images on the website, computed live. "
                               "If this computer cannot draw it at 24 fps, the app asks before switching.")
        self.chk_hq.setChecked(sky.quality == "high")
        self.chk_hq.toggled.connect(self._quality)
        v.addWidget(self.chk_hq)
        self.chk_turb = QCheckBox("Live turbulence (hard)")
        self.chk_turb.setToolTip("Recompute the air every frame: the ring breaks into speckles and shimmers, "
                                 "like short exposures on a poor night. Off: steady air with gentle boiling, "
                                 "which is how a good collimation night looks.")
        self.chk_turb.setChecked(sky.live_turbulence)
        self.chk_turb.setEnabled(sky.quality == "high")
        self.chk_turb.toggled.connect(self._turbulence)
        v.addWidget(self.chk_turb)
        self.chk_slow = QCheckBox("Ask when it runs below 24 fps")
        self.chk_slow.setToolTip("Offer simpler optics when this computer cannot draw high quality at "
                                 "24 frames per second. Nothing is switched without asking.")
        self.chk_slow.setChecked(settings.sim_slow_prompt)
        self.chk_slow.toggled.connect(self._slow_prompt)
        v.addWidget(self.chk_slow)
        self.slow_box = None
        self._slow_asked = False
        self.chk_stars = QCheckBox("Background stars")
        self.chk_stars.setToolTip("Faint real stars around the target, from the Gaia catalogue (downloaded once "
                                  "per target from CDS VizieR and kept on this computer; only the target's "
                                  "position is sent). Offline, a random field with realistic star counts. "
                                  "They show up in longer exposures, as on a real night.")
        self.chk_stars.setChecked(settings.sim_stars)
        self.chk_stars.toggled.connect(self._stars)
        v.addWidget(self.chk_stars)
        self.chk_mount = QCheckBox("Simulated mount (drift, periodic error)")
        self.chk_mount.setToolTip("Connect a simulated mount: the star drifts like on a real mount with "
                                  "tracking errors, and N/E/S/W, Find a star and Auto-centre work on it")
        self.chk_mount.setChecked(settings.sim_mount)
        self.chk_mount.toggled.connect(self._mount)
        v.addWidget(self.chk_mount)
        self.chk_centre = QCheckBox("Auto-centre the star")
        self.chk_centre.setToolTip("Calibrate the simulated mount and keep the star centred while you turn "
                                   "the screws, as on a real telescope with a guiding mount")
        self.chk_centre.setChecked(settings.sim_autocentre)
        self.chk_centre.setEnabled(settings.sim_mount)
        self.chk_centre.toggled.connect(self._centre)
        v.addWidget(self.chk_centre)
        #: set by the main window
        self.on_mount = None
        self.on_autocentre = None
        h = QHBoxLayout()
        rnd = QPushButton("Miscollimate")
        rnd.setToolTip("Random collimation error to practise on")
        rnd.clicked.connect(self._random)
        h.addWidget(rnd, 1)
        v.addLayout(h)

    def apply_mount_drift(self, on: bool) -> None:
        with self.sky.lock:
            self.sky.drift_x_px_s, self.sky.drift_y_px_s = (0.15, -0.05) if on else (0.0, 0.0)
            self.sky.pe_amp_px = 4.0 if on else 0.0

    def _mount(self, on: bool) -> None:
        self.settings.sim_mount = bool(on)
        self.chk_centre.setEnabled(on)
        self.apply_mount_drift(on)
        if self.on_mount is not None:
            self.on_mount(bool(on))

    def _centre(self, on: bool) -> None:
        self.settings.sim_autocentre = bool(on)
        if self.on_autocentre is not None:
            self.on_autocentre(bool(on))

    def best_focus(self) -> None:
        if self.target_radius is None:
            return
        r = float(self.target_radius()) * max(1, self.settings.optics.binning)
        self.focus.setValue(round(min(r, 200.0)))
        self.log(f"Simulator: ring radius set to {r:.0f} px, the best size for collimating here")

    def _seeing(self, x: float) -> None:
        self.sky.seeing_px = float(x)
        self.sky.jitter_px = float(x) / 2.5

    def _stars(self, on: bool) -> None:
        self.sky.field_enabled = bool(on)
        self.settings.sim_stars = bool(on)

    def _turbulence(self, on: bool) -> None:
        self.sky.live_turbulence = bool(on)
        self.settings.sim_turbulence = bool(on)
        self._retime()

    def _quality(self, on: bool) -> None:
        self.chk_turb.setEnabled(on)
        self.sky.quality = "high" if on else "simple"
        self.settings.sim_hq = self.sky.quality == "high"
        self._retime()

    def _slow_prompt(self, on: bool) -> None:
        self.settings.sim_slow_prompt = bool(on)
        self.settings.save()
        self._slow_asked = False

    def _retime(self) -> None:
        """The user changed the quality: measure again, and ask again if it is still too slow."""
        self.sky.reset_timing()
        self._slow_asked = False
        theme.set_tone(self.chk_hq, "")

    def _random(self) -> None:
        import random

        with self.sky.lock:
            self.sky.collim_x = random.uniform(-0.25, 0.25)
            self.sky.collim_y = random.uniform(-0.25, 0.25)
        self.pad.reset_counts()

    def sync(self) -> None:
        """Called on each frame: when high quality is too slow here, ask the user (once) what to do."""
        if not (self.sky.too_slow and self.sky.quality == "high") or self._slow_asked:
            return
        self._slow_asked = True
        fps = 1000.0 / max(self.sky.hq_ms, 1e-3)
        theme.set_tone(self.chk_hq, "warn")
        self.log(f"Simulator: high-quality optics draw about {fps:.0f} fps on this computer (below 24)")
        if self.settings.sim_slow_prompt:
            self.ask_slow(fps)

    def ask_slow(self, fps: float) -> None:
        """Non-blocking question: switch to simple optics, drop live turbulence, or keep high quality."""
        from PySide6.QtWidgets import QMessageBox

        box = QMessageBox(self.window())
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Simulator is running slowly")
        box.setText(f"High-quality optics draw only about {fps:.0f} frames per second on this computer, "
                    "below 24 fps, so the star may look jerky.")
        box.setInformativeText("Switch to simple optics? They are fast everywhere and fine for practice. "
                               "You can turn high quality back on at any time.")
        simple = box.addButton("Use simple optics", QMessageBox.AcceptRole)
        steady = box.addButton("Turn off live turbulence", QMessageBox.ActionRole) if self.sky.live_turbulence \
            else None
        box.addButton("Keep high quality", QMessageBox.RejectRole)
        box.setDefaultButton(simple)
        from PySide6.QtWidgets import QCheckBox as _Chk

        dont = _Chk("Don't ask again")
        box.setCheckBox(dont)

        def done(_=None):
            clicked = box.clickedButton()
            if dont.isChecked():
                self.chk_slow.setChecked(False)  # saves the setting
            if clicked is simple:
                self.chk_hq.setChecked(False)
            elif steady is not None and clicked is steady:
                self.chk_turb.setChecked(False)
            self.slow_box = None

        box.finished.connect(done)
        box.setModal(False)
        self.slow_box = box
        box.show()
