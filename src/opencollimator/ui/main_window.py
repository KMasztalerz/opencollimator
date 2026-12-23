"""Main window."""
from __future__ import annotations

import collections
import datetime as _dt
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QLocale, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..analysis.donut import analyse_donut, ring_enhance
from ..analysis.focus import focus_hint, focus_target, smallest_true_ring
from ..analysis.histogram import auto_levels, stretch
from ..analysis.pipeline import Analyzer, Measurement
from ..config import Settings
from ..control.mount_proxy import MountProxy
from ..control.autocollim import AutoCollimator
from ..control.finder import FinderState, StarFinder
from ..control.recenter import Calibration, RecenterController, State
from ..drivers.camera.base import CameraInfo
from ..drivers.camera.simulator import SimulatorCamera, shared_sky
from ..drivers.camera.video import VideoFileCamera
from ..drivers.mount.base import AXIS_BUTTONS
from ..fits import write_fits
from . import addons, dialogs, theme
from .capture import CaptureWorker
from .practice import PracticePanel
from .widgets import (Collapsible, ElidedLabel, EnlargedView, HeadroomBar, HistogramWidget, ImageView, SliderRow,
                      panel, section)

NO_CAMERA = "No camera connected"


def _fmt(v: float, spec: str, dash: str = "—") -> str:
    return dash if v is None or not math.isfinite(v) else format(v, spec)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None):
        # one decimal point everywhere: labels are formatted by Python with ".", so spin boxes must not
        # switch to "," with a European region setting
        QLocale.setDefault(QLocale.c())
        super().__init__()
        self.settings = settings or Settings.load()
        self.setWindowTitle(f"OpenCollimator {__version__}")
        self.analyzer = Analyzer(255, self.settings.optics.arcsec_per_px, self.settings.half_life_s)
        self.analyzer.stack.set_window(self.settings.stack_frames)
        self._apply_detection()
        self.worker: CaptureWorker | None = None
        self.cam_info: CameraInfo | None = None
        self.mount: MountProxy | None = None
        self.ctrl = RecenterController(None, log=self.log)
        self.ctrl.tolerance_px = self.settings.recenter_tolerance_px
        self.ctrl.calibration = Calibration.from_dict(self.settings.calibration)
        self.motors = None
        self.autocol = AutoCollimator(None, log=self.log)
        self.motor_dialog = None
        self.finder = StarFinder(None, log=self.log)
        self.finder.on_step = self.analyzer_release_quiet
        self.find_dialog = None
        self._recent_frames: collections.deque = collections.deque()
        self._centre_target: tuple[float, float] | None = None
        self._last_note = ""
        self._retired: list = []  # stopped capture threads that have not finished yet
        self._mount_can_move = False
        self._ring_r: float | None = None  # smoothed ring radius for the focus hint
        self._auto_pick = False  # lock onto the first star seen (practice telescope, found by the finder)
        self.last: Measurement | None = None
        self.last_frame: np.ndarray | None = None
        self.levels = (0.0, 255.0)
        self.auto_stretch = True
        self._lut = None
        self._lut_gamma = None
        self._shown = None
        self.reference = None
        self.enlarged: dict[str, EnlargedView] = {}
        self.details: dialogs.DetailsDialog | None = None
        self.calib_dialog: dialogs.CalibrationDialog | None = None
        self._last_ui = 0.0
        self.api = None
        self.csv = None
        self.phd2 = None
        if self.settings.phd2:  # reconnect after a restart, once the window is up
            QTimer.singleShot(0, lambda: self.act_phd2.setChecked(True))
        self._ae_count = 0
        theme.apply(self.settings.theme, self.settings.accent or None)
        self._build()
        self.setStyleSheet(theme.STYLESHEET)
        self.resize(1280, 820)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(15)
        self.log(f"OpenCollimator {__version__} ready. Choose your camera to start.")

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        """Layout: slim top bar, controls on the left, the star in the middle, stack and histogram on the right."""
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(8, 8, 8, 4)
        v.setSpacing(6)

        # --- top bar: camera, capture, menu, emergency stop
        top = QHBoxLayout()
        top.setSpacing(6)
        self.btn_estop = QPushButton("■  Stop")
        self.btn_estop.setObjectName("danger")
        self.btn_estop.setCheckable(True)
        self.btn_estop.setShortcut(QKeySequence(Qt.Key_Escape))
        self.btn_estop.setToolTip("Emergency stop (Esc): stops recentring, mount motion and motors")
        self.btn_estop.toggled.connect(self.emergency_stop)
        top.addWidget(self.btn_estop)
        top.addSpacing(6)
        self.cmb_camera = QComboBox()
        self.cmb_camera.setMinimumWidth(240)
        self._fill_camera_list()
        self.cmb_camera.activated.connect(self._camera_selected)
        self.cmb_camera.setToolTip("Camera")
        top.addWidget(self.cmb_camera)
        self.btn_capture = QPushButton("Start")
        self.btn_capture.setToolTip("Start or stop the camera")
        self.btn_capture.clicked.connect(self.toggle_capture)
        top.addWidget(self.btn_capture)
        self.lbl_fps = QLabel("")
        self.lbl_fps.setObjectName("muted")
        top.addWidget(self.lbl_fps)
        top.addStretch(1)
        self.btn_tools = QPushButton("☰  Menu")
        self.btn_tools.setMenu(self._tools_menu())
        top.addWidget(self.btn_tools)
        v.addLayout(top)

        # --- main area
        main = QHBoxLayout()
        main.setSpacing(8)
        main.addWidget(self._build_left(), 0)
        main.addWidget(self._build_center(), 1)
        main.addWidget(self._build_right(), 0)
        v.addLayout(main, 1)

        # --- one-line status
        bar = QHBoxLayout()
        self.lbl_guiding = QLabel("")
        bar.addWidget(self.lbl_guiding)
        self.lbl_status = ElidedLabel("")
        self.lbl_status.setObjectName("muted")
        bar.addWidget(self.lbl_status, 1)
        self.lbl_optics = QLabel()
        self.lbl_optics.setObjectName("muted")
        bar.addWidget(self.lbl_optics)
        v.addLayout(bar)
        self.txt_log = QPlainTextEdit()  # shown from Menu > Log
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumBlockCount(2000)
        self.log_window = None
        self._update_optics_label()

    def _tools_menu(self) -> QMenu:
        m = QMenu(self)

        def act(text, slot=None, checkable=False, menu=m):
            a = QAction(text, self, checkable=checkable)
            if slot is not None:
                (a.toggled if checkable else a.triggered).connect(slot)
            menu.addAction(a)
            return a

        self.btn_open = act("Open video...", self.open_video)
        self.chk_loop = act("Loop video", checkable=True)
        m.addSeparator()
        self.btn_details = act("Measurements...", self.show_details)
        self.act_log = act("Log...", self.show_log)
        self.act_find = act("Find a star...", self.show_find_star)
        self.btn_cal = act("Mount calibration...", self.show_calibration)
        self.act_center_target = act("Recentre to frame centre", self.target_frame_centre)
        self.act_release = act("Release selected star", self.release_star)
        self.btn_reset = act("Reset stack", self.reset_stack)
        m.addSeparator()
        self.act_snapshot = act("Save snapshot...", self.save_snapshot)
        self.act_stack = act("Save stacked image...", self.save_stack)
        self.act_record = act("Record SER video", self.toggle_record, checkable=True)
        m.addSeparator()
        self.act_optics = act("Optics...", self.edit_optics)
        self.act_drivers = act("Drivers...", self.show_drivers)
        cam = m.addMenu("Camera")
        self.act_options = act("Camera options...", self.camera_options, menu=cam)
        self.fmt_menu = cam.addMenu("Format")
        self.bin_menu = cam.addMenu("Binning")
        self._set_choice_menu(self.fmt_menu, ["RAW8", "RAW16"], "RAW8", self._format_changed)
        self._set_choice_menu(self.bin_menu, ["1"], "1", self._bin_changed)
        look = m.addMenu("Appearance")
        self.theme_actions = {}
        grp = QActionGroup(self)
        for name in theme.PALETTES:
            a = act(name, lambda on, n=name: on and self.set_theme(n), checkable=True, menu=look)
            a.setChecked(name == self.settings.theme)
            grp.addAction(a)
            self.theme_actions[name] = a
        look.addSeparator()
        act("Accent colour...", self.pick_accent, menu=look)
        act("Reset accent colour", lambda: self.set_accent(""), menu=look)
        m.addSeparator()
        self.act_motors = act("Motorised collimation (experimental)...", self.show_motors)
        self.act_practice = act("Practice telescope (simulator)", self.start_practice)
        comp = m.addMenu("Work with other apps")
        self.act_api = act("Companion API on localhost:8765", self.toggle_api, checkable=True, menu=comp)
        self.act_csv = act("Log measurements to CSV...", self.toggle_csv, checkable=True, menu=comp)
        self.act_phd2 = act("PHD2: pause guiding while OpenCollimator moves the mount", self.toggle_phd2,
                            checkable=True, menu=comp)
        self.act_export = act("Export log...", self.export_log, menu=comp)
        m.addSeparator()
        self.act_diag = act("Save diagnostics...", self.save_diagnostics)
        self.btn_help = act("Instructions", lambda: dialogs.InstructionsDialog(self).exec())
        self.act_about = act("About", self.about)
        return m

    def _set_choice_menu(self, menu: QMenu, items: list[str], current: str, slot) -> None:
        menu.clear()
        grp = QActionGroup(menu)
        for it in items:
            a = QAction(it, menu, checkable=True)
            a.setChecked(it == current)
            a.triggered.connect(lambda _=False, it=it: slot(it))
            grp.addAction(a)
            menu.addAction(a)

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        p = panel()
        lay = QVBoxLayout(p)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)
        lay.addWidget(section(title))
        return p, lay

    def _fold(self, title: str, expanded: bool = True) -> tuple[Collapsible, QVBoxLayout]:
        c = Collapsible(title, expanded)
        return c, c.content

    def _segmented(self, labels: list[str]) -> tuple[QWidget, list[QPushButton], QButtonGroup]:
        """Row of exclusive choices drawn as one rounded control."""
        w = QWidget()
        w.setObjectName("segmented")
        w.setAttribute(Qt.WA_StyledBackground, True)
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 2, 2, 2)
        h.setSpacing(2)
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        buttons = []
        for text in labels:
            b = QPushButton(text)
            b.setCheckable(True)
            grp.addButton(b)
            h.addWidget(b, 1)
            buttons.append(b)
        return w, buttons, grp

    def _build_left(self) -> QWidget:
        w = QWidget()
        w.setObjectName("plain")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(8)
        s = self.settings

        # practice telescope: shown automatically while the simulator is the camera
        sky = shared_sky()
        sky.quality = "high" if s.sim_hq else "simple"
        sky.live_turbulence = s.sim_turbulence
        sky.field_enabled, sky.field_online = s.sim_stars, s.sim_stars_online
        self.practice_card, lay = self._fold("Practice telescope")
        self.practice = PracticePanel(sky, s, self.log)
        self.practice.target_radius = lambda: self.focus_target().r_best
        self.practice.on_mount = self._practice_mount
        self.practice.on_autocentre = self._practice_autocentre
        self._practice_owns_mount = False
        self._want_autocentre = False
        lay.addWidget(self.practice)
        self.practice_card.setVisible(False)
        v.addWidget(self.practice_card)

        # camera: slider + number rows, like the capture programs astronomers already know
        p, lay = self._fold("Camera")
        self.spn_exp = SliderRow("Exposure", 0.05, 10000, s.exposure_ms, 2, " ms", log=True,
                                 tip="Exposure time. The slider is logarithmic.")
        self.spn_exp.value_changed.connect(self._exposure_changed)
        self.spn_gain = SliderRow("Gain", 0, 1000, s.gain, 0, tip="Camera (analogue) gain")
        self.spn_gain.value_changed.connect(lambda x: self._gain_changed(int(x)))
        self.spn_offset = SliderRow("Offset", 0, 100, s.offset, 0,
                                    tip="Black level pedestal. Raise it if the background clips at zero.")
        self.spn_offset.value_changed.connect(lambda x: self._offset_changed(int(x)))
        self.chk_ae = QCheckBox("Auto exposure")
        self.chk_ae.setChecked(s.auto_exposure)
        for wdg in (self.spn_exp, self.spn_gain, self.spn_offset, self.chk_ae):
            lay.addWidget(wdg)
        v.addWidget(p)

        # image: display-only controls plus frame averaging for faint stars
        p, lay = self._fold("Image")
        self.spn_dgain = SliderRow("Display gain", 1, 16, s.display_gain, 1, "×", log=True,
                                   tip="Digital gain for the picture only: makes faint rings visible. "
                                       "The measurements always use the raw data.")
        self.spn_dgain.value_changed.connect(self._image_changed)
        self.spn_gamma = SliderRow("Gamma", 0.3, 3.0, s.gamma, 2, log=True,
                                   tip="Below 1 lifts faint detail, above 1 darkens the background.")
        self.spn_gamma.value_changed.connect(self._image_changed)
        self.spn_avg = SliderRow("Average frames", 1, 16, s.average_frames, 0,
                                 tip="Averages the last N frames before analysis. Lowers noise on faint "
                                     "stars at the cost of a slower response.")
        self.spn_avg.value_changed.connect(self._image_changed)
        self.chk_hot = QCheckBox("Remove hot pixels")
        self.chk_hot.setToolTip("Replace single bright pixels with their neighbours before analysis and display")
        self.chk_hot.setChecked(s.hot_pixel_filter)
        self.chk_hot.toggled.connect(self._image_changed)
        for wdg in (self.spn_dgain, self.spn_gamma, self.spn_avg, self.chk_hot):
            lay.addWidget(wdg)
        v.addWidget(p)

        # levels: what part of the brightness range is shown
        p, lay = self._fold("Histogram")
        self.hist = HistogramWidget()
        self.hist.setToolTip("Drag the handles under the bars to choose the black and white levels")
        self.hist.levels_changed.connect(self._levels_dragged)
        self.hist.set_curve(self.settings.stretch_mode)
        lay.addWidget(self.hist)
        self.headroom = HeadroomBar()
        self.headroom.setToolTip("Star peak as a share of the camera's full scale. Keep it out of the red.")
        lay.addWidget(self.headroom)
        self.lbl_hstats = QLabel("")
        self.lbl_hstats.setObjectName("muted")
        lay.addWidget(self.lbl_hstats)
        h = QHBoxLayout()
        seg, (self.btn_autostretch, self.btn_hold), self.levels_group = self._segmented(["Auto", "Hold"])
        self.btn_autostretch.setToolTip("Follow the star: levels update with every frame")
        self.btn_hold.setToolTip("Keep the current levels")
        self.btn_autostretch.setChecked(True)
        self.btn_autostretch.toggled.connect(self._auto_toggled)
        h.addWidget(seg, 1)
        self.cmb_curve = QComboBox()
        self.cmb_curve.addItem("Soft", "asinh")
        self.cmb_curve.addItem("Linear", "linear")
        self.cmb_curve.setCurrentIndex(1 if self.settings.stretch_mode == "linear" else 0)
        self.cmb_curve.setToolTip("Display curve: Soft lifts faint rings, Linear shows brightness as measured")
        self.cmb_curve.currentIndexChanged.connect(lambda _: self._curve_changed(self.cmb_curve.currentData()))
        h.addWidget(self.cmb_curve)
        lay.addLayout(h)
        self.lbl_levels = QLabel()  # levels are shown on the histogram itself
        v.addWidget(p)

        # detection thresholds
        p, lay = self._fold("Detection", expanded=False)
        self.spn_sigma = SliderRow("Star threshold", 2, 20, s.star_sigma, 1, " σ",
                                   tip="How far above the background noise a star must be. "
                                       "Lower it for faint stars, raise it if noise is picked up.")
        self.spn_sigma.value_changed.connect(self._image_changed)
        self.spn_ring = SliderRow("Ring edge", 10, 60, s.ring_fraction * 100, 0, " %",
                                  tip="Where the ring edge is drawn, as a share of the ring brightness. "
                                      "Lower it in poor seeing, raise it if the outline looks too big.")
        self.spn_ring.value_changed.connect(self._image_changed)
        self.spn_minstar = SliderRow("Min star size", 1, 30, s.min_star_px, 1, " px",
                                     tip="Ignore objects whose bright core (half the peak brightness) is smaller "
                                         "than this radius, such as hot pixels. Raise it if a hot pixel is tracked.")
        self.spn_minstar.value_changed.connect(self._image_changed)
        self.spn_tol = SliderRow("Collimated within", 0.5, 10, s.collimated_pct, 1, " %",
                                 tip="Shadow offset, as a share of the ring radius, that counts as collimated. "
                                     "5 % matches well-collimated real telescopes under normal seeing; "
                                     "lower it on steady nights or for fast optics.")
        self.spn_tol.value_changed.connect(self._image_changed)
        for wdg in (self.spn_sigma, self.spn_ring, self.spn_minstar, self.spn_tol):
            lay.addWidget(wdg)
        v.addWidget(p)

        # mount
        p, lay = self._fold("Mount")
        h = QHBoxLayout()
        self.btn_mount_choose = QPushButton(self.settings.last_mount)
        self.btn_mount_choose.setToolTip("Choose the mount driver")
        self.btn_mount_choose.clicked.connect(self.choose_mount)
        self.btn_mount_connect = QPushButton("Connect")
        self.btn_mount_connect.clicked.connect(self._mount_button)
        self.btn_mount_disc = self.btn_mount_connect  # one button toggles
        h.addWidget(self.btn_mount_choose, 1)
        h.addWidget(self.btn_mount_connect, 1)
        lay.addLayout(h)
        self.lbl_mount = QLabel("Not connected")
        self.lbl_mount.setObjectName("muted")
        self.lbl_mount.setWordWrap(True)
        lay.addWidget(self.lbl_mount)
        self.btn_find = QPushButton("Find a star…")
        self.btn_find.setToolTip("Pick a bright star high in the sky, GoTo it and search until it is in view")
        self.btn_find.clicked.connect(self.show_find_star)
        lay.addWidget(self.btn_find)
        seg, (self.rb_manual, self.rb_auto), self.mode_group = self._segmented(["Manual", "Auto-centre"])
        self.rb_auto.setToolTip("Keep the star centred with the mount while you turn the screws")
        self.rb_manual.setChecked(True)
        self.rb_auto.toggled.connect(self._mode_changed)
        lay.addWidget(seg)
        self.lbl_mode = QLabel("")
        self.lbl_mode.setObjectName("muted")
        # direction pad
        pad = QGridLayout()
        pad.setSpacing(4)
        self.axis_buttons = []
        for name, (r, c, label) in {"DEC+": (0, 1, "N"), "RA+": (1, 0, "E"), "RA-": (1, 2, "W"),
                                    "DEC-": (2, 1, "S")}.items():
            b = QPushButton(label)
            b.setToolTip(f"{name}: tap for one pulse, hold to move like a hand controller")
            b.setFixedWidth(44)
            b.pressed.connect(lambda n=name: self._dir_pressed(n))
            b.released.connect(lambda n=name: self._dir_released(n))
            pad.addWidget(b, r, c)
            self.axis_buttons.append(b)
        self.spn_pulse = QSpinBox()
        self.spn_pulse.setRange(1, 10000)
        self.spn_pulse.setSuffix(" ms")
        self.spn_pulse.setValue(self.settings.pulse_ms)
        self.spn_pulse.setToolTip("Pulse length")
        pad.addWidget(self.spn_pulse, 1, 1)
        lay.addLayout(pad)
        h = QHBoxLayout()
        h.addWidget(QLabel("Hold speed"))
        self.cmb_rate = QComboBox()
        for label, rate in (("0.5× (guide)", 0.5), ("2×", 2.0), ("8×", 8.0), ("32×", 32.0), ("128×", 128.0)):
            self.cmb_rate.addItem(label, rate)
        i = self.cmb_rate.findData(self.settings.hold_rate)
        self.cmb_rate.setCurrentIndex(i if i >= 0 else 2)
        self.cmb_rate.setToolTip("Speed while a direction button is held, in multiples of the sidereal rate")
        self.cmb_rate.currentIndexChanged.connect(
            lambda _: setattr(self.settings, "hold_rate", float(self.cmb_rate.currentData())))
        h.addWidget(self.cmb_rate, 1)
        lay.addLayout(h)
        self._hold = None  # (name, mode) while a direction button is held
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._hold_start)
        self._repeat_timer = QTimer(self)
        self._repeat_timer.timeout.connect(self._hold_repeat)
        v.addWidget(p)

        # smoothing
        p, lay = self._fold("Response")
        seg, buttons, self.vib_group = self._segmented(["Fast", "Normal", "Calm"])
        for b, s_, tip in zip(buttons, (1, 2, 3), ("follows screw turns quickly", "balanced",
                                                    "steadier in wind or poor seeing"), strict=True):
            b.setToolTip(f"Readings settle over about {s_} s: {tip}")
            b.setChecked(abs(self.settings.half_life_s - s_) < 0.01)
            b.toggled.connect(lambda on, s_=s_: on and self._half_life(s_))
        lay.addWidget(seg)
        self.lbl_stab = QLabel("Stability —")
        self.lbl_stab.setObjectName("muted")
        self.lbl_stab.setToolTip("How much the raw readings jump around. Under 10 % is steady; "
                                 "above 20 % wait for calmer air.")
        lay.addWidget(self.lbl_stab)
        v.addWidget(p)
        v.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(w)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(310 + scroll.verticalScrollBar().sizeHint().width())
        return scroll

    def _metric(self, title: str, tip: str) -> tuple[QWidget, QLabel, QLabel]:
        w = QWidget()
        w.setObjectName("plain")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        val = QLabel("—")
        val.setObjectName("bigvalue")
        t = QLabel(title)
        t.setObjectName("metricname")
        w.setToolTip(tip)
        v.addWidget(t)
        v.addWidget(val)
        return w, val, t

    def _build_center(self) -> QWidget:
        p = panel()
        v = QVBoxLayout(p)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(6)
        self.view_star = ImageView("Choose a camera, then click a star")
        self.view_star.clicked.connect(self._star_clicked)
        v.addWidget(self.view_star, 1)
        # the focus state gets its own line: in the button row it was cut short or widened the window
        self.lbl_state = QLabel("")
        self.lbl_state.setObjectName("muted")
        self.lbl_state.setWordWrap(True)  # wraps onto a second line rather than being cut or widening the window
        self.lbl_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        v.addWidget(self.lbl_state)
        h = QHBoxLayout()
        self.btn_release = QPushButton("⤺ Full view")
        self.btn_release.setToolTip("Release the tracked star and show the whole frame again")
        self.btn_release.clicked.connect(self.release_star)
        self.btn_release.setVisible(False)
        h.addWidget(self.btn_release)
        h.addStretch(1)
        self.chk_arrow = QCheckBox("Arrow")
        self.chk_arrow.setToolTip("Arrow from the shadow centre to where it has to go; it shrinks as you get closer")
        self.chk_arrow.setChecked(self.settings.direction_arrow)
        self.chk_defref = QCheckBox("Reference")
        self.chk_defref.setToolTip("Keep the current ring and shadow outline as a dotted overlay to compare against")
        self.chk_defref.toggled.connect(self._defocus_reference)
        self.chk_ring = QCheckBox("Rings+")
        self.chk_ring.setToolTip("Brighten faint diffraction rings (display only)")
        self.chk_ring.setChecked(self.settings.ring_enhance)
        b = QPushButton("⤢")
        b.setToolTip("Enlarge")
        b.setFixedWidth(32)
        b.clicked.connect(lambda: self._enlarge("Star", self.view_star))
        self.chk_stacked = QCheckBox("Stacked")
        self.chk_stacked.setToolTip("Show the stacked (averaged) star here instead of the live frame, with "
                                    "rings and arrow measured on the stack: steady even in poor seeing")
        self.chk_stacked.setChecked(self.settings.main_view_stacked)
        self.chk_stacked.toggled.connect(lambda on: setattr(self.settings, "main_view_stacked", bool(on)))
        for wdg in (self.chk_arrow, self.chk_stacked, self.chk_defref, self.chk_ring, b):
            h.addWidget(wdg)
        v.addLayout(h)
        # kept for status_dict / details compatibility
        self.lbl_circ = QLabel()
        return p

    def _build_right(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(300)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        p, lay = self._card("Measurements")
        for title, tip, attr in (
                ("Offset", "Distance from the ring centre to the shadow centre, in pixels. Aim for 0.", "dr"),
                ("Score", "0-100 from a defocused star: how centred and round the shadow is", "gi"),
                ("FWHM", "In-focus star size, arcseconds", "fwhm")):
            row = QHBoxLayout()
            m, val, sub = self._metric(title, tip)
            row.addWidget(m, 1)
            lay.addLayout(row)
            setattr(self, f"lbl_{attr}", val)
            setattr(self, f"lbl_{attr}_sub", sub)
        v.addWidget(p, 0)
        p, lay = self._card("Stack")
        self.view_stack = ImageView("Builds up once a star is found")
        self.view_stack.setMinimumHeight(220)
        lay.addWidget(self.view_stack, 1)
        h = QHBoxLayout()
        self.lbl_stack = QLabel("")
        self.lbl_stack.setObjectName("muted")
        h.addWidget(self.lbl_stack, 1)
        lay.addLayout(h)
        h = QHBoxLayout()
        h.addWidget(QLabel("Average last"))
        self.spn_stack = QSpinBox()
        self.spn_stack.setRange(2, 500)
        self.spn_stack.setSuffix(" frames")
        self.spn_stack.setValue(self.settings.stack_frames)
        self.spn_stack.setToolTip("Running average of this many frames: fewer follows screw turns faster, "
                                  "more is smoother in poor seeing")
        self.spn_stack.valueChanged.connect(self._stack_frames)
        h.addWidget(self.spn_stack, 1)
        b = QPushButton("Reset")
        b.clicked.connect(self.reset_stack)
        h.addWidget(b)
        b = QPushButton("⤢")
        b.setToolTip("Enlarge")
        b.setFixedWidth(32)
        b.clicked.connect(lambda: self._enlarge("Stack", self.view_stack))
        h.addWidget(b)
        lay.addLayout(h)
        v.addWidget(p, 1)

        return w

    # ------------------------------------------------------------ helpers
    def log(self, text: str) -> None:
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        if hasattr(self, "txt_log"):
            self.txt_log.appendPlainText(f"{stamp}  {text}")
        if hasattr(self, "lbl_status"):
            self.lbl_status.setText(text)

    def _update_optics_label(self) -> None:
        o = self.settings.optics
        self.lbl_optics.setText(f"f/{o.focal_ratio:.1f} · {o.arcsec_per_px:.2f}″ per pixel")
        self.lbl_optics.setToolTip(o.summary() + "\nChange it in Menu > Optics")
        self.analyzer.arcsec_per_px = self.settings.optics.arcsec_per_px
        shared_sky().arcsec_per_px = min(3.0, max(0.05, self.settings.optics.arcsec_per_px))

    def _mac_camera_allowed(self) -> bool:
        """Ask macOS for camera access on the main thread before OpenCV opens a camera.

        Without this, macOS stops the program the moment a camera is opened by an app that has not
        been granted access (or that has no camera usage text, like a bare Python).
        """
        from PySide6.QtCore import QCameraPermission, QEventLoop

        app = QApplication.instance()
        perm = QCameraPermission()
        try:
            st = app.checkPermission(perm)
            if st == Qt.PermissionStatus.Undetermined:
                loop = QEventLoop()
                try:
                    app.requestPermission(perm, self, lambda _p: loop.quit())
                except TypeError:
                    app.requestPermission(perm, lambda _p: loop.quit())
                QTimer.singleShot(120_000, loop.quit)
                loop.exec()
                st = app.checkPermission(perm)
        except Exception as e:  # noqa: BLE001
            self.log(f"Camera permission check failed: {e}")
            st = Qt.PermissionStatus.Denied
        if st == Qt.PermissionStatus.Granted:
            return True
        frozen = getattr(sys, "frozen", False)
        QMessageBox.information(
            self, "Camera access",
            "macOS has not given OpenCollimator access to cameras.\n\n"
            "Open System Settings > Privacy & Security > Camera and turn on "
            + ("OpenCollimator." if frozen else "the app you start OpenCollimator from (for example Terminal), "
               "or use the OpenCollimator app from the website, which asks for access itself.")
            + "\n\nThen choose the camera again.")
        self.log("Camera: macOS camera access not granted")
        return False

    def show_drivers(self) -> None:
        d = addons.DriversDialog(self.log, self)
        d.exec()
        if d.changed:
            self._fill_camera_list()

    def _fill_camera_list(self) -> None:
        c = self.cmb_camera
        c.clear()
        c.addItem(NO_CAMERA, ("none", None))
        try:
            from ..drivers.camera import zwo
            if zwo.find_library() is None:
                c.addItem("ZWO camera (set up driver)...", ("zwo-setup", None))
            for i, name in enumerate(zwo.list_cameras()):
                c.addItem(f"ZWO: {name}", ("zwo", i))
        except Exception:  # noqa: BLE001
            pass
        try:
            from ..drivers.camera import touptek
            if touptek.find_library(touptek.ALTAIR) is None:
                c.addItem("Altair camera (set up driver)...", ("altair-setup", None))
            for d in touptek.list_cameras(touptek.ALTAIR):
                c.addItem(f"Altair: {d.name}", ("altair", d.id))
        except Exception:  # noqa: BLE001
            pass
        if sys.platform == "win32":
            c.addItem("ASCOM camera...", ("ascom", None))
        c.addItem("ASCOM Alpaca camera...", ("alpaca", None))
        c.addItem("Watch folder (images from another app)...", ("watch", None))
        for i in range(3):
            c.addItem(f"Webcam / UVC device {i}", ("webcam", i))
        c.addItem("Simulator (practice and testing)", ("sim", None))

    # ------------------------------------------------------------ camera
    def _camera_selected(self, index: int) -> None:
        kind, arg = self.cmb_camera.itemData(index)
        if kind == "none":
            self.stop_capture()
            return
        factory = None
        if kind == "zwo-setup":
            self.cmb_camera.setCurrentIndex(0)
            if addons.ensure("zwo-sdk", "ZWO cameras need ZWO's camera SDK, a free library from ZWO.",
                             self, self.log):
                if sys.platform == "win32":
                    addons.ensure("zwo-driver-win", "Windows also needs ZWO's USB driver once.", self, self.log)
                self._fill_camera_list()
            return
        if kind == "altair-setup":
            self.cmb_camera.setCurrentIndex(0)
            if addons.ensure("altair-sdk", "Altair cameras need Altair's camera SDK, a free library from Altair.",
                             self, self.log):
                self._fill_camera_list()
            return
        if kind == "sim":
            def factory():
                return SimulatorCamera()
        elif kind == "zwo":
            from ..drivers.camera.zwo import ZwoCamera

            def factory():
                return ZwoCamera(arg)
        elif kind == "altair":
            from ..drivers.camera.touptek import TouptekCamera

            def factory():
                return TouptekCamera(arg)
        elif kind == "ascom":
            from ..drivers.camera.ascom import AscomCamera, choose
            if not addons.ensure("ascom-platform", "ASCOM camera drivers need the ASCOM Platform.", self, self.log):
                return
            try:
                prog = choose("Camera", self.settings.ascom_camera_id)
            except Exception as e:  # noqa: BLE001
                self.log(f"ASCOM: {e}")
                return
            if not prog:
                return
            self.settings.ascom_camera_id = prog

            def factory():
                return AscomCamera(prog)
        elif kind == "alpaca":
            d = dialogs.CameraSourceDialog(self.settings, self)
            if not d.exec():
                return
            addr, num = d.addr.text().strip(), d.num.value()
            self.settings.alpaca_address = addr
            from ..drivers.camera.alpaca import AlpacaCamera

            def factory():
                return AlpacaCamera(addr, num)
        elif kind == "watch":
            folder = QFileDialog.getExistingDirectory(self, "Folder where your capture program saves images")
            if not folder:
                return
            from ..drivers.camera.watch import WatchFolderCamera

            def factory():
                return WatchFolderCamera(folder)
        elif kind == "webcam":
            from ..drivers.camera.webcam import WebcamCamera
            if sys.platform == "darwin" and not self._mac_camera_allowed():
                self.cmb_camera.setCurrentIndex(0)
                return

            def factory():
                return WebcamCamera(arg)
        if factory:
            self.start_capture(factory, self.cmb_camera.itemText(index))

    def open_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open video", "",
                                              "Videos (*.ser *.avi *.mp4 *.mov *.mkv);;All files (*)")
        if not path:
            return
        loop = self.chk_loop.isChecked()
        self.start_capture(lambda: VideoFileCamera(path, loop=loop), Path(path).name)

    def start_capture(self, factory, label: str) -> None:
        self.stop_capture()
        self.log(f"Connecting camera: {label}")
        self.analyzer = Analyzer(255, self.settings.optics.arcsec_per_px, self.settings.half_life_s)
        self.analyzer.stack.set_window(self.settings.stack_frames)
        self.analyzer.frame_index = 0
        self._apply_detection()
        w = CaptureWorker(factory, self)

        def configured():
            cam = w.camera
            cam.exposure_ms = self.spn_exp.value()
            cam.gain = int(self.spn_gain.value())
            return cam
        w.connected.connect(lambda info, w=w: self._camera_connected(info, label, w))
        w.failed.connect(lambda msg: self.log(f"Camera: {msg}"))
        w.connect_failed.connect(lambda msg, w=w: self._camera_failed(w, msg, label))
        w.finished_source.connect(self._video_finished)
        w.stopped.connect(lambda: self.log("Camera stopped"))
        self.worker = w
        # apply settings on the capture thread right after connecting
        w.command("set_exposure", self.spn_exp.value())
        w.command("set_gain", int(self.spn_gain.value()))
        w.command("set_offset", int(self.spn_offset.value()))
        w.start()
        self.btn_capture.setText("Stop")

    def _camera_failed(self, worker, msg: str, label: str) -> None:
        """Connecting failed: go back to a clean, stopped state instead of showing the old picture."""
        self.log(f"Could not connect {label}: {msg}")
        if self.worker is not worker:
            return
        self.stop_capture()
        self.last_frame = None
        self.last = None
        self.cam_info = None
        for v in (self.view_star, self.view_stack):
            v.clear_overlays()
            v.set_image(None)
            v.update()
        for lbl in (self.lbl_gi, self.lbl_dr):
            lbl.setText("—")
        self.lbl_state.setText("")

    def _camera_connected(self, info: CameraInfo, label: str, worker=None) -> None:
        if worker is not None and (self.worker is not worker or worker.camera is None):
            return  # stopped (or replaced) before the connection finished: a late signal
        self.cam_info = info
        self.analyzer.max_adu = info.max_adu
        self.levels = (0, info.max_adu)
        self._set_choice_menu(self.fmt_menu, info.formats, info.formats[0], self._format_changed)
        self._set_choice_menu(self.bin_menu, [str(b) for b in info.binnings], "1", self._bin_changed)
        if info.pixel_um and abs(info.pixel_um - self.settings.optics.pixel_um) > 0.01:
            self.settings.optics.pixel_um = info.pixel_um
            self._update_optics_label()
            self.log(f"Pixel size from camera: {info.pixel_um:g} µm")
        sim = isinstance(self.worker.camera, SimulatorCamera)
        self.practice_card.setVisible(sim)
        self._auto_pick = self._auto_pick or sim
        if sim and hasattr(self, "practice"):
            self._practice_session()
        if sim:
            self.practice_card.head.setChecked(True)
        fixed = isinstance(self.worker.camera, VideoFileCamera)
        for wdg in (self.spn_exp, self.spn_gain, self.chk_ae):
            wdg.setEnabled(not fixed)
        glo, ghi = info.gain_range
        self.spn_gain.setEnabled(not fixed and ghi > glo)
        if ghi > glo:
            self.spn_gain.setRange(glo, ghi)
        elo, ehi = info.exposure_range_ms
        self.spn_exp.setRange(max(elo, 0.01), min(ehi, 60_000.0))
        lo, hi = info.offset_range
        self.spn_offset.setEnabled(not fixed and hi > lo)
        if hi > lo:
            self.spn_offset.setRange(lo, hi)
        if info.width and info.height:
            self.log(f"Camera connected: {info.name} {info.width}×{info.height}, {info.bits}-bit")
        else:
            self.log(f"Camera connected: {info.name} (waiting for the first image)")

    def _video_finished(self) -> None:
        n = self.worker.frames if self.worker else 0
        name = self.worker.camera.path.name if self.worker and self.worker.camera else "video"
        self.log(f"End of video after {n} frames")
        if self.last is not None:
            self.log(f"VIDEO: {name} | frame {n} | stack {self.analyzer.stack.count}")

    def start_practice(self) -> None:
        """Menu > Practice telescope: switch to the simulator, which shows the screw panel."""
        for i in range(self.cmb_camera.count()):
            if self.cmb_camera.itemData(i)[0] == "sim":
                if not (self.worker and isinstance(self.worker.camera, SimulatorCamera)):
                    self.cmb_camera.setCurrentIndex(i)
                    self._camera_selected(i)
                break
        self.practice_card.setVisible(True)
        self.practice_card.head.setChecked(True)
        self._auto_pick = True
        self._practice_session()

    def _practice_session(self) -> None:
        """Simulator camera started: set up the simulated mount as the practice panel says."""
        s = self.settings
        self.practice.apply_mount_drift(s.sim_mount)
        if s.sim_mount and self.mount is None:
            self.connect_mount(practice=True)
        self._want_autocentre = s.sim_mount and s.sim_autocentre

    def _practice_mount(self, on: bool) -> None:
        if on and self.mount is None:
            self.connect_mount(practice=True)
            self._want_autocentre = self.settings.sim_autocentre
        elif not on and self._practice_owns_mount:
            self.rb_manual.setChecked(True)
            self.disconnect_mount()

    def _practice_autocentre(self, on: bool) -> None:
        self._want_autocentre = on and self.mount is not None
        if not on:
            self.rb_manual.setChecked(True)

    def stop_capture(self) -> None:
        if hasattr(self, "practice_card"):
            self.practice_card.setVisible(False)
        if getattr(self, "_practice_owns_mount", False):
            self.rb_manual.setChecked(True)
            self.disconnect_mount()
        if self.worker is not None:
            w, self.worker = self.worker, None
            w.stop()
            if not w.wait(5000):
                # still connecting (slow driver or a rapid Start/Stop): keep it alive until it ends,
                # a QThread destroyed while running takes the whole app down
                self._retired.append(w)
                w.finished.connect(lambda w=w: self._retired.remove(w) if w in self._retired else None)
        self.btn_capture.setText("Start")
        self.lbl_fps.setText("")

    def toggle_capture(self) -> None:
        if self.worker is not None:
            self.stop_capture()  # the camera stays chosen, so Start resumes it
        else:
            idx = self.cmb_camera.currentIndex()
            if idx <= 0:
                self.log("Choose a camera in the CAMERA list first")
                self.cmb_camera.showPopup()
                return
            self._camera_selected(idx)

    def camera_options(self) -> None:
        if not self.worker or not self.worker.camera:
            self.log("Connect a camera first")
            return
        cam = self.worker.camera
        dialogs.OptionsDialog(f"{cam.driver_name} options", cam.options(),
                              lambda n, v: self.worker.command("set_option", n, v), self).exec()

    def _exposure_changed(self, v: float) -> None:
        self.settings.exposure_ms = v
        if self.worker:
            self.worker.command("set_exposure", v)

    def _gain_changed(self, v: int) -> None:
        self.settings.gain = v
        if self.worker:
            self.worker.command("set_gain", v)

    def _offset_changed(self, v: int) -> None:
        self.settings.offset = v
        if self.worker:
            self.worker.command("set_offset", v)

    def _image_changed(self, _=None) -> None:
        s = self.settings
        s.display_gain = self.spn_dgain.value()
        s.gamma = self.spn_gamma.value()
        s.average_frames = int(self.spn_avg.value())
        s.star_sigma = self.spn_sigma.value()
        s.ring_fraction = self.spn_ring.value() / 100.0
        s.hot_pixel_filter = self.chk_hot.isChecked()
        s.min_star_px = self.spn_minstar.value()
        s.collimated_pct = self.spn_tol.value()
        self._apply_detection()

    def _apply_detection(self) -> None:
        a, s = self.analyzer, self.settings
        a.star_sigma = s.star_sigma
        a.ring_fraction = s.ring_fraction
        a.average_frames = max(1, int(s.average_frames))
        a.hot_pixel_filter = bool(s.hot_pixel_filter)
        a.min_star_px = max(1.0, float(s.min_star_px))

    def _display(self, img: np.ndarray, b: float, wl: float, mode: str) -> np.ndarray:
        """Stretch for the screen, with display gain and gamma (never touches the analysed data)."""
        g = max(self.settings.display_gain, 1.0)
        img8 = stretch(img, b, b + max(wl - b, 1e-3) / g, mode)
        gamma = self.settings.gamma
        if abs(gamma - 1.0) > 0.01:
            if self._lut_gamma != gamma:
                self._lut = (255.0 * (np.arange(256) / 255.0) ** gamma).astype(np.uint8)
                self._lut_gamma = gamma
            img8 = self._lut[img8]
        return img8

    def _format_changed(self, fmt: str) -> None:
        if self.worker and fmt:
            self.worker.command("set_format", fmt)
            bits = 16 if fmt == "RAW16" else 8
            self.analyzer.max_adu = float((1 << bits) - 1)
            if self.cam_info:
                self.cam_info.bits = bits
            self.reset_stack()

    def _bin_changed(self, b: str) -> None:
        if self.worker and b:
            self.worker.command("set_binning", int(b))
            self.settings.optics.binning = int(b)
            self._update_optics_label()
            self.analyzer.clear_selection()

    def _auto_exposure(self, m: Measurement) -> None:
        self._ae_count += 1
        clipped = m.overexposed or m.saturated
        # a clipped image says nothing about how much too bright it is: step down fast
        if self._ae_count % (3 if clipped else 8) or not self.worker:
            return
        if m.overexposed:
            ratio = 0.25
        elif m.star is None:
            return
        elif m.saturated:
            ratio = 0.4
        else:
            target = 0.6 * self.analyzer.max_adu
            peak = max(m.star.peak - m.background.level, 1.0)
            ratio = float(np.clip(target / peak, 0.5, 2.0))
        if abs(ratio - 1) > 0.15:
            new = float(np.clip(self.spn_exp.value() * ratio, 0.05, 5000))
            self.spn_exp.setValue(new)

    # ------------------------------------------------------------ mount
    def choose_mount(self) -> None:
        d = dialogs.MountDialog(self.settings, self)
        if not d.exec():
            return
        kind, addr = d.choice()
        if kind == "ASCOM":
            from ..drivers.camera.ascom import choose
            try:
                prog = choose("Telescope", self.settings.ascom_mount_id)
            except Exception as e:  # noqa: BLE001
                self.log(f"ASCOM: {e}")
                return
            if not prog:
                return
            self.settings.ascom_mount_id = prog
        elif kind == "Alpaca":
            self.settings.alpaca_address = addr
        elif kind == "LX200":
            self.settings.lx200_port = addr
        elif kind == "INDI":
            self.settings.indi_address = addr
        self.settings.last_mount = kind
        self.btn_mount_choose.setText(kind)

    def _mount_factory(self):
        s = self.settings
        kind = s.last_mount
        if kind == "ASCOM":
            from ..drivers.mount.ascom import AscomMount
            return lambda: AscomMount(s.ascom_mount_id)
        if kind == "Alpaca":
            from ..drivers.mount.alpaca import AlpacaMount
            return lambda: AlpacaMount(s.alpaca_address)
        if kind == "LX200":
            from ..drivers.mount.lx200 import LX200Mount
            return lambda: LX200Mount(s.lx200_port)
        if kind == "INDI":
            from ..drivers.mount.indi import IndiMount
            addr, _, dev = s.indi_address.partition(" ")
            return lambda: IndiMount(addr, dev.strip())
        from ..drivers.mount.simulator import SimulatorMount
        return lambda: SimulatorMount()

    def connect_mount(self, practice: bool = False) -> None:
        self.disconnect_mount()
        kind = "Simulator" if practice else self.settings.last_mount
        self._practice_owns_mount = practice
        if kind == "ASCOM" and not addons.ensure("ascom-platform", "ASCOM mount drivers need the ASCOM Platform.",
                                                 self, self.log):
            return
        if kind == "INDI" and not addons.ensure("indi", "No INDI server was found on this computer.", self, self.log):
            pass  # the server may run on another machine; try anyway
        if practice:
            from ..drivers.mount.simulator import SimulatorMount
            factory = SimulatorMount
        else:
            factory = self._mount_factory()
        proxy = MountProxy(factory, log=self.log)
        try:
            name = proxy.connect()
        except Exception as e:  # noqa: BLE001
            self.log(f"Mount: connection failed: {e}")
            self.lbl_mount.setText("Connection failed (see Menu > Log)")
            theme.set_tone(self.lbl_mount, "bad")
            return
        self.mount = proxy
        try:
            self._mount_can_move = proxy.can_move()
        except Exception:  # noqa: BLE001
            self._mount_can_move = False
        self.ctrl.mount = proxy
        self.finder.mount = proxy
        self._site_from_mount(proxy)
        if self.btn_estop.isChecked():
            proxy.emergency_stop()
        self.lbl_mount.setText(name)
        theme.set_tone(self.lbl_mount, "good")
        self.btn_mount_connect.setText("Disconnect")
        self.log(f"Mount connected: {name}")

    def disconnect_mount(self) -> None:
        if self.mount is not None:
            self.ctrl.stop()
            self.finder.stop()
            self.mount.disconnect()
            self.mount = None
            self._mount_can_move = False
            self.ctrl.mount = None
            self.finder.mount = None
            self._practice_owns_mount = False
            self.log("Mount disconnected")
        self.lbl_mount.setText("Not connected")
        theme.set_tone(self.lbl_mount, "")
        self.btn_mount_connect.setText("Connect")

    # hand-controller buttons: a tap sends one pulse, holding moves until release
    def _dir_pressed(self, name: str) -> None:
        self._hold = (name, "pending")
        self._hold_timer.start(300)

    def _hold_start(self) -> None:
        if self._hold is None or self.mount is None:
            return
        name = self._hold[0]
        rate = float(self.cmb_rate.currentData())
        try:
            if self._mount_can_move:
                self.mount.move(AXIS_BUTTONS[name], rate)
                self._hold = (name, "move")
                self.log(f"Moving {name} at {rate:g}× sidereal")
                return
        except Exception as e:  # noqa: BLE001
            self.log(f"Mount: {e}")
        # no continuous motion in this driver: repeat guide pulses while held
        self._hold = (name, "pulses")
        self._hold_repeat()
        self._repeat_timer.start(250)

    def _hold_repeat(self) -> None:
        if self._hold is None or self.mount is None or self.mount.blocked:
            self._repeat_timer.stop()
            return
        try:
            self.mount.pulse(AXIS_BUTTONS[self._hold[0]], 250)
        except Exception as e:  # noqa: BLE001
            self.log(f"Mount: {e}")
            self._repeat_timer.stop()

    def _dir_released(self, name: str) -> None:
        self._hold_timer.stop()
        self._repeat_timer.stop()
        hold, self._hold = self._hold, None
        if hold is None:
            return
        if hold[1] == "pending":
            self.manual_pulse(name)
        elif hold[1] == "move" and self.mount is not None:
            self.mount.stop_move()
            self.log(f"Move {name} stopped")

    def manual_pulse(self, name: str) -> None:
        if self.mount is None:
            self.log("Connect a mount first")
            return
        try:
            self.mount.pulse(AXIS_BUTTONS[name], self.spn_pulse.value())
            self.log(f"Pulse {name} {self.spn_pulse.value()} ms")
        except Exception as e:  # noqa: BLE001
            self.log(f"Mount: {e}")

    def emergency_stop(self, on: bool) -> None:
        if on:
            self.btn_estop.setText("Stopped: click to release")
            self.rb_manual.setChecked(True)  # before the stop, so switching modes does not clear it
            self.ctrl.emergency_stop()
            self.phd2_pause("emergency stop")
            if self.phd2 is not None:
                self.phd2.we_paused = False  # never restart guiding by itself after an emergency stop
            self.finder.stop()
            self._hold = None
            self._hold_timer.stop()
            self._repeat_timer.stop()
            self.autocol.emergency_stop()
            if self.mount is None:
                self.log("Emergency stop: no mount connected; guiding disabled")
            self.rb_manual.setChecked(True)
            for b in self.axis_buttons:
                b.setEnabled(False)
        else:
            self.btn_estop.setText("■  Stop")
            self.ctrl.release()
            self.autocol.release()
            for b in self.axis_buttons:
                b.setEnabled(True)

    def _back_to_manual(self) -> None:
        """Switch the mode buttons back to Manual after the current signal (no re-entrant toggles)."""
        QTimer.singleShot(0, lambda: self.rb_manual.setChecked(True))

    def _mode_changed(self, auto: bool) -> None:
        if not auto:
            self.ctrl.stop()
            self.phd2_resume()
            return
        if self.btn_estop.isChecked():
            self.log("Release the emergency stop first")
            self._back_to_manual()
            return
        if self.mount is None:
            self.log("AUTOMATIC needs a mount with pulse guiding: connect one first")
            self._back_to_manual()
            return
        if self.last is None or self.last.star is None:
            self.log("AUTOMATIC: no star found yet")
            self._back_to_manual()
            return
        now = time.monotonic()
        self.phd2_pause("Auto-centre")
        if self.ctrl.calibration is None:
            self.ctrl.start_calibration(now)
        else:
            self.ctrl.start_guiding(self._centre_target, now)
            self._centre_target = None

    def _mount_button(self) -> None:
        if self.mount is None:
            self.connect_mount()
        else:
            self.disconnect_mount()

    def show_log(self) -> None:
        if self.log_window is None:
            self.log_window = QDialog(self)
            self.log_window.setWindowTitle("Log")
            lay = QVBoxLayout(self.log_window)
            lay.addWidget(self.txt_log)
            self.log_window.resize(720, 420)
        self.log_window.show()
        self.log_window.raise_()

    def set_theme(self, name: str) -> None:
        self.settings.theme = name
        ss = theme.apply(name, self.settings.accent or None)
        app = QApplication.instance()
        app.setStyleSheet(ss)
        self.setStyleSheet(ss)
        for w in app.allWidgets():
            w.style().unpolish(w)
            w.style().polish(w)
            w.update()

    def set_accent(self, colour: str) -> None:
        self.settings.accent = colour
        self.set_theme(self.settings.theme)

    def pick_accent(self) -> None:
        from PySide6.QtGui import QColor
        c = QColorDialog.getColor(QColor(theme.ACCENT), self, "Accent colour")
        if c.isValid():
            self.set_accent(c.name())

    def show_motors(self) -> None:
        if self.motor_dialog is None:
            self.motor_dialog = dialogs.MotorDialog(self, self)
        self.motor_dialog.show()
        self.motor_dialog.raise_()

    def show_calibration(self) -> None:
        if self.calib_dialog is None:
            self.calib_dialog = dialogs.CalibrationDialog(self.ctrl, self)
            self.calib_dialog.start_requested.connect(self._start_calibration)
        self.calib_dialog.refresh()
        self.calib_dialog.show()

    def _start_calibration(self) -> None:
        if self.mount is None:
            self.log("Calibration needs a connected mount")
            return
        if self.last is None or self.last.star is None:
            self.log("Calibration needs a star in view")
            return
        self.ctrl.calibration = None
        self.ctrl.start_calibration(time.monotonic())

    def stop_guiding(self) -> None:
        self.ctrl.stop()
        self.rb_manual.setChecked(True)

    # ------------------------------------------------------------ find a star
    def show_find_star(self) -> None:
        from .finder import FindStarDialog
        if self.find_dialog is None:
            self.find_dialog = FindStarDialog(self)
        self.find_dialog.refresh_list()
        self.find_dialog.show()
        self.find_dialog.raise_()

    def _site_from_mount(self, mount) -> None:
        """Remember the mount's site location for Find a star, unless the user typed one."""
        if self.settings.site_lat is not None and (self.settings.site_lat or self.settings.site_lon):
            return
        try:
            site = mount.site()
        except Exception:  # noqa: BLE001 - optional
            site = None
        if site and (site[0] or site[1]):
            self.settings.site_lat, self.settings.site_lon = float(site[0]), float(site[1])
            self.log(f"Site location from the mount: {site[0]:.3f}°, {site[1]:.3f}°")

    def field_of_view_deg(self) -> tuple[float, float]:
        if self.last_frame is not None:
            h, w = self.last_frame.shape[:2]
        elif self.cam_info is not None:
            w, h = self.cam_info.width // max(1, self.settings.optics.binning), \
                self.cam_info.height // max(1, self.settings.optics.binning)
        else:
            w, h = 1280, 960
        scale = self.settings.optics.arcsec_per_px / 3600.0
        return w * scale, h * scale

    def analyzer_release_quiet(self) -> None:
        """Forget any star lock before a search step, so a star anywhere in the frame is found."""
        self.analyzer.clear_selection()

    def make_solver(self):
        """The plate solver for Find a star, or None when it is off."""
        s = self.settings
        if s.plate_solver not in ("Skyshot", "ASTAP"):
            return None
        from ..drivers.mount.simulator import SimulatorMount
        if isinstance(self.mount, SimulatorMount):
            from ..platesolve.simulated import SimulatedSolver
            return SimulatedSolver(self.mount)  # the simulated sky has no real star field to match
        from ..platesolve import make_solver
        return make_solver(s.plate_solver, s.solver_program, s.solver_data)

    def solver_status(self) -> str:
        solver = self.make_solver()
        if solver is None:
            return "GoTo, then spiral search"
        problem = solver.problem()
        return problem if problem else f"{solver.name} ready"

    def start_find(self, label: str, ra: float, dec: float, search: bool, rings: int) -> None:
        if self.btn_estop.isChecked():
            self.log("Release the emergency stop first")
            return
        if self.worker is None:
            self.log("Find a star: start the camera first, so the search can see the star")
            if self.find_dialog is not None:
                self.find_dialog.status.setText("Start the camera first: the search looks at the live image.")
            return
        self.rb_manual.setChecked(True)  # no recentring while slewing
        self.finder.rings = rings
        self.finder.solver = self.make_solver()
        self.finder.arcsec_per_px = self.settings.optics.arcsec_per_px
        if self.finder.solver is not None and self.finder.solver.problem():
            self.log(f"Find a star: plate solving skipped: {self.finder.solver.problem()}")
            self.finder.solver = None
        fov = self.field_of_view_deg()
        self.log(f"Find a star: {label} at RA {ra / 15:.4f} h, Dec {dec:+.3f}° "
                 f"({'with' if search else 'without'} search)")
        if self.phd2 is not None and self.phd2.guiding:
            self.phd2_pause("Find a star")
            self.phd2.we_paused = False  # after a slew its guide star is gone: choose a new one in PHD2
            self.log("PHD2: after the slew, select a new guide star in PHD2 and start guiding again")
        try:
            self.finder.start(ra, dec, min(fov), time.monotonic(), search=search)
        except Exception as e:  # noqa: BLE001
            self.log(f"Find a star: {e}")

    def centre_star(self) -> None:
        """Move the star to the frame centre: calibrate first when needed, then recentre."""
        if self.mount is None or self.last is None or self.last.star is None or self.last_frame is None:
            self.log("Centre: needs a connected mount and a star in view")
            return
        h, w = self.last_frame.shape[:2]
        self.analyzer.select_star(self.last.star.x, self.last.star.y)
        self._centre_target = (w / 2, h / 2)
        if self.rb_auto.isChecked():
            self._mode_changed(True)
        else:
            self.rb_auto.setChecked(True)

    def target_frame_centre(self) -> None:
        if self.last_frame is None:
            return
        h, w = self.last_frame.shape[:2]
        self.ctrl.target = (w / 2, h / 2)
        self.log("Recentring target set to the frame centre")

    # ------------------------------------------------------------ actions
    def edit_optics(self) -> None:
        d = dialogs.OpticsDialog(self.settings.optics, self)
        if d.exec():
            o = d.values()
            o.binning = self.settings.optics.binning
            self.settings.optics = o
            self._update_optics_label()
            self.analyzer.fwhm_f.reset()

    def reset_stack(self) -> None:
        self.analyzer.reset()
        self.log("Stack reset")

    def release_star(self) -> None:
        self.analyzer.clear_selection()
        self.log("Star selection released: showing the full frame")

    def _star_clicked(self, x: float, y: float) -> None:
        if self.analyzer.selected is not None and self.last is not None and self.last.star_crop is not None:
            ox, oy = self.last.crop_origin
            x, y = x + ox, y + oy
        if self.last_frame is not None:
            try:
                star = self.analyzer.star_near(self.last_frame, x, y)
            except Exception:  # noqa: BLE001 - fall back to selecting the clicked point
                star = self.last.star if self.last is not None else None
            if star is None:
                self.log("No star where you clicked: the current star is kept (Full view shows the whole frame)")
                return
            x, y = star.x, star.y
        self.analyzer.select_star(x, y)
        self.log(f"Star selected at ({x:.0f}, {y:.0f})")

    def _half_life(self, s: float) -> None:
        self.settings.half_life_s = s
        self.analyzer.set_half_life(s)

    def _levels_dragged(self, b: float, w: float) -> None:
        self.btn_hold.setChecked(True)
        self.levels = (b, w)

    def _auto_toggled(self, on: bool) -> None:
        self.auto_stretch = on

    def _curve_changed(self, mode: str) -> None:
        self.settings.stretch_mode = "linear" if mode == "linear" else "asinh"
        self.hist.set_curve(self.settings.stretch_mode)

    def _defocus_reference(self, on: bool) -> None:
        d = self.analyzer.last_defocused
        if on and d is not None and d.valid:
            self.reference = d
            self.log(f"Reference stored: offset {d.delta_r:.1f} px, score {d.centring_score:.0f}")
        elif on:
            self.log("No defocused measurement yet")
            self.chk_defref.setChecked(False)
        else:
            self.reference = None

    def _enlarge(self, title: str, view: ImageView) -> None:
        win = self.enlarged.get(title)
        if win is None:
            win = EnlargedView(f"{title} · OpenCollimator", view)
            self.enlarged[title] = win
        win.show()
        win.raise_()

    def show_details(self) -> None:
        if self.details is None:
            self.details = dialogs.DetailsDialog(self)
        self.details.show()
        self._update_details()

    def save_snapshot(self) -> None:
        if self.last_frame is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save snapshot", "snapshot.fits",
                                              "FITS (*.fits);;PNG (*.png)")
        if not path:
            return
        o = self.settings.optics
        self._save_image(path, self.last_frame, self.last_frame,
                         {"EXPTIME": self.spn_exp.value() / 1000.0, "GAIN": int(self.spn_gain.value()),
                          "FOCALLEN": o.total_focal_mm, "XPIXSZ": o.pixel_um, "XBINNING": o.binning})

    def _save_image(self, path: str, fits_img, png_img, header: dict) -> bool:
        """Write FITS or PNG/other by extension; log the outcome instead of raising."""
        try:
            if path.lower().endswith((".fits", ".fit", ".fts")):
                write_fits(path, fits_img, header)
            elif not cv2.imwrite(path, png_img):
                raise OSError("the image could not be written (check the folder and the file type)")
        except (OSError, cv2.error) as e:
            self.log(f"Could not save {path}: {e}")
            return False
        self.log(f"Saved {path}")
        return True

    def save_stack(self) -> None:
        img = self.analyzer.stack.image
        if img is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save stacked image", "stack.fits",
                                              "FITS (*.fits);;PNG (*.png)")
        if not path:
            return
        png = None if path.lower().endswith((".fits", ".fit", ".fts")) else stretch(img, 0, max(float(img.max()), 1))
        self._save_image(path, img.astype(np.float32), png, {"NCOMBINE": self.analyzer.stack.count})

    def toggle_record(self, on: bool) -> None:
        from ..drivers.camera.ser import SerWriter
        if on:
            if self.worker is None or self.last_frame is None:
                self.log("Start the camera before recording")
                self.act_record.setChecked(False)
                return
            path, _ = QFileDialog.getSaveFileName(self, "Record SER video",
                                                  _dt.datetime.now().strftime("%Y%m%d_%H%M%S.ser"), "SER (*.ser)")
            if not path:
                self.act_record.setChecked(False)
                return
            h, w = self.last_frame.shape[:2]
            depth = 16 if self.last_frame.dtype == np.uint16 else 8
            try:
                self.worker.recorder = SerWriter(path, w, h, depth)
            except OSError as e:
                self.log(f"Could not record to {path}: {e}")
                self.act_record.setChecked(False)
                return
            self.log(f"Recording to {path}")
        elif self.worker is not None and self.worker.recorder is not None:
            rec, self.worker.recorder = self.worker.recorder, None
            rec.close()
            self.log(f"Recording stopped: {rec.count} frames")

    # ------------------------------------------------------------ companion
    def status_dict(self) -> dict:
        """Snapshot of the current state, used by the companion API."""
        m = self.last
        o = self.settings.optics
        out = {"app": "OpenCollimator", "version": __version__,
               "camera": self.cam_info.name if self.cam_info else None,
               "capturing": self.worker is not None,
               "mount_connected": self.mount is not None,
               "guiding": self.ctrl.state.value,
               "emergency_stop": self.btn_estop.isChecked(),
               "phd2": None if self.phd2 is None else {
                   "state": self.phd2.state, "paused_by_us": self.phd2.we_paused,
                   "guide_rms_px": self.phd2.guide_rms_px()},
               "motors": None if self.motors is None else {
                   "axes": self.motors.axes, "state": self.autocol.state.value,
                   "dry_run": self.motors.dry_run, "steps_from_start": self.motors.session_position},
               "optics": {"type": o.telescope_type, "focal_mm": o.total_focal_mm, "arcsec_per_px": o.arcsec_per_px}}
        if m is not None:
            d = m.donut if m.donut is not None and m.donut.valid else m.last_defocused
            out.update({
                "frame": m.frame_index,
                "star": None if m.star is None else {"x": m.star.x, "y": m.star.y, "peak": m.star.peak},
                "defocused": m.defocused,
                "delta_r_px": m.delta_r if m.defocused else (d.delta_r if d else None),
                "offset_px": [m.offset_x, m.offset_y] if m.defocused else None,
                "score": m.centring_score if m.defocused else (d.centring_score if d else None),
                "thin_side_deg": d.thin_side_deg if d else None,
                "circularity": d.circularity if d else None,
                "fwhm_arcsec": m.fwhm_arcsec if math.isfinite(m.fwhm_arcsec) else m.last_valid_fwhm_arcsec,
                "stability_pct": m.stability_pct,
                "stack_frames": self.analyzer.stack.count,
                "notes": m.notes,
            })
        return out

    def _api_image(self, which: str):
        if which == "stack":
            st = self.analyzer.stack.image
            return None if st is None else stretch(st, 0, max(float(np.percentile(st, 99.9)), 1e-3))
        if self.last_frame is None:
            return None
        b, w = self.levels
        return stretch(self.last_frame, b, w, self.settings.stretch_mode)

    def toggle_api(self, on: bool) -> None:
        from ..companion.api import CompanionAPI
        if on:
            from PySide6.QtCore import QMetaObject
            actions = {"reset_stack": self.analyzer.reset,
                       "stop": lambda: QMetaObject.invokeMethod(self.btn_estop, "click", Qt.QueuedConnection)}
            self.api = CompanionAPI(self.status_dict, self._api_image, actions)
            try:
                self.api.start()
                self.log("Companion API running on http://127.0.0.1:8765/api/v1/status")
            except OSError as e:
                self.log(f"Companion API could not start: {e}")
                self.api = None
                self.act_api.setChecked(False)
        elif self.api is not None:
            self.api.stop()
            self.api = None
            self.log("Companion API stopped")

    def toggle_phd2(self, on: bool) -> None:
        from ..companion.phd2 import Phd2Client, Phd2Error
        self.settings.phd2 = on
        if on and self.phd2 is None:
            client = Phd2Client(self.settings.phd2_host, self.settings.phd2_instance, log=self.log)
            try:
                self.log(f"Connected to {client.connect()}")
            except Phd2Error as e:
                self.log(str(e))
                self.act_phd2.blockSignals(True)
                self.act_phd2.setChecked(False)
                self.act_phd2.blockSignals(False)
                self.settings.phd2 = False
                return
            self.phd2 = client
        elif not on and self.phd2 is not None:
            self.phd2.disconnect()  # resumes guiding if OpenCollimator paused it
            self.phd2 = None
            self.log("PHD2: disconnected")

    def phd2_pause(self, reason: str) -> None:
        if self.phd2 is None:
            return
        try:
            self.phd2.pause(reason)
        except Exception as e:  # noqa: BLE001 - PHD2 is an add-on: never block our own controls
            self.log(f"PHD2: {e}")

    def phd2_resume(self) -> None:
        if self.phd2 is None:
            return
        try:
            self.phd2.resume()
        except Exception as e:  # noqa: BLE001
            self.log(f"PHD2: {e}")

    def toggle_csv(self, on: bool) -> None:
        from ..companion.csvlog import CsvLogger
        if on:
            path, _ = QFileDialog.getSaveFileName(self, "Log measurements to CSV",
                                                  _dt.datetime.now().strftime("collimation_%Y%m%d_%H%M.csv"),
                                                  "CSV (*.csv)")
            if not path:
                self.act_csv.setChecked(False)
                return
            try:
                self.csv = CsvLogger(path)
            except OSError as e:
                self.log(f"Could not log to {path}: {e}")
                self.act_csv.setChecked(False)
                return
            self.log(f"Logging measurements to {path}")
        elif self.csv is not None:
            self.csv.close()
            self.csv = None
            self.log("CSV log closed")

    def export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export log", "opencollimator-log.txt", "Text (*.txt)")
        if path:
            Path(path).write_text(self.txt_log.toPlainText(), encoding="utf-8")

    def save_diagnostics(self, path: str | None = None) -> str | None:
        """Menu > Save diagnostics: log, settings, state, versions, drivers and the last raw frames in one zip."""
        from .. import diagnostics

        if path is None:
            name = time.strftime("opencollimator-diagnostics-%Y%m%d-%H%M.zip")
            path, _ = QFileDialog.getSaveFileName(self, "Save diagnostics", str(Path.home() / name), "Zip (*.zip)")
            if not path:
                return None
        try:
            status = self.status_dict()
        except Exception as e:  # noqa: BLE001
            status = {"error": str(e)}
        cam = None
        if self.cam_info is not None:
            from dataclasses import asdict
            cam = asdict(self.cam_info)
            if self.worker is not None and self.worker.camera is not None:
                c = self.worker.camera
                cam.update(driver=c.driver_name, exposure_ms=c.exposure_ms, gain=c.gain, offset=c.offset,
                           binning=c.binning, format=c.format, roi=c.roi, note=c.note)
        try:
            out = diagnostics.build(path, log_text=self.txt_log.toPlainText(), settings=self.settings,
                                    status=status, frames=list(self._recent_frames), camera=cam)
        except Exception as e:  # noqa: BLE001
            self.log(f"Diagnostics: {e}")
            return None
        self.log(f"Diagnostics saved: {out}")
        return str(out)

    def about(self) -> None:
        QMessageBox.about(self, "About OpenCollimator",
                          f"<b>OpenCollimator {__version__}</b><br>Real-time star collimation for telescopes."
                          "<br>Free and open source software under the GNU GPL v3."
                          "<br><br>Works with ASCOM, ASCOM Alpaca, ZWO, UVC cameras and LX200/OnStep mounts.")

    # ------------------------------------------------------------ loop
    def _remember_frame(self, frame) -> None:
        """Keep the last few raw frames (up to about 150 MB) for Save diagnostics."""
        buf = self._recent_frames
        buf.append(frame)
        while len(buf) > 10 or (len(buf) > 1 and sum(f.nbytes for f in buf) > 150e6):
            buf.popleft()

    def _check_geometry(self, frame, now: float) -> None:
        """Binning or ROI changed the frame size: keep pixel positions meaningful."""
        h, w = frame.shape[:2]
        self.ctrl.max_error_px = 0.35 * min(w, h)
        old = self.last_frame
        if old is None or old.shape[:2] == (h, w):
            return
        oh, ow = old.shape[:2]
        fx, fy = w / ow, h / oh
        self.ctrl.frame_changed(fx, fy, now)
        if self._centre_target is not None:
            self._centre_target = (w / 2, h / 2)
        self.analyzer.clear_selection()

    def _tick(self) -> None:
        if self.worker is None:
            return
        item = self.worker.take_latest()
        now = time.monotonic()
        cam = self.worker.camera
        note = getattr(cam, "note", "") if cam is not None else ""
        if note and note != self._last_note:
            self.log(f"Camera: {note}")
        self._last_note = note
        if self.act_record.isChecked() and self.worker.recorder is None:
            self.act_record.setChecked(False)  # the writer gave up (disk full, drive removed)
            self.log("Recording stopped: the file could not be written")
        if item is not None:
            frame, t = item
            self._check_geometry(frame, t)
            self.last_frame = frame
            self._remember_frame(frame)
            m = self.analyzer.process(frame, t)
            self.last = m
            if self.chk_ae.isChecked() and self.chk_ae.isEnabled():
                self._auto_exposure(m)
            star = (m.star.x, m.star.y) if m.star else None
            self.ctrl.update(star, t)
            if self.finder.active:
                self.finder.update(star is not None, t, frame)
                if self.finder.state == FinderState.FOUND:
                    self._auto_pick = True
            if self._auto_pick and star is not None and self.analyzer.selected is None:
                self.analyzer.select_star(*star)
                self._auto_pick = False
            if (self._want_autocentre and star is not None and self.analyzer.selected is not None
                    and self.mount is not None and not self.finder.active and not self.btn_estop.isChecked()):
                self._want_autocentre = False
                if not self.rb_auto.isChecked():
                    self._centre_target = None
                    self.rb_auto.setChecked(True)
            if self.autocol.active:
                if self.autocol.motors is not None and self.autocol.motors.is_moving():
                    self.analyzer.forget_average()
                d = m.donut
                if d is not None and d.valid:
                    self.autocol.ring_radius = d.outer.r
                self.autocol.tolerance_rel = self.settings.collimated_pct / 100.0
                if m.coarse and d is not None:  # large error: steer by the ring's bright side
                    self.autocol.update((d.asymmetry_x, d.asymmetry_y), t, coarse=True)
                else:
                    self.autocol.update((d.offset_x, d.offset_y) if d is not None and d.valid else None, t)
            if self.csv is not None:
                try:
                    self.csv.write(m)
                except OSError as e:
                    self.log(f"CSV log stopped: {e}")
                    self.csv = None
                    self.act_csv.setChecked(False)
        # redraw only when there is a new measurement (redrawing the same frame wastes CPU)
        if self.last is not None and self.last is not self._shown and now - self._last_ui > 0.05:
            self._last_ui = now
            self._shown = self.last
            self._refresh(self.last)

    def seeing_estimate_arcsec(self) -> float | None:
        """Seeing for the focus hint: the simulator's own value, else the last in-focus FWHM."""
        if self.worker is not None and isinstance(self.worker.camera, SimulatorCamera):
            sky = shared_sky()
            return 2.355 * sky.seeing_px * sky.arcsec_per_px
        fw = self.last.last_valid_fwhm_arcsec if self.last is not None else float("nan")
        return fw if math.isfinite(fw) else None

    def focus_target(self):
        o = self.settings.optics
        frame = self.last_frame.shape[:2] if self.last_frame is not None else (960, 1280)
        return focus_target(o.aperture_mm, o.central_obstruction_pct / 100.0, o.arcsec_per_px,
                            self.seeing_estimate_arcsec(), min(frame))

    def _focus_hint(self, m: Measurement) -> tuple[str, str]:
        """'Defocus more / less / OK' from the smoothed ring radius."""
        if not self.settings.focus_hint:
            return "", ""
        d = m.donut
        if m.defocused and d is not None and d.valid:
            r = d.outer.r
            self._ring_r = r if self._ring_r is None else 0.8 * self._ring_r + 0.2 * r
            return focus_hint(self._ring_r, self.focus_target())
        return focus_hint(None, self.focus_target())

    def _stack_frames(self, n: int) -> None:
        self.settings.stack_frames = int(n)
        self.analyzer.stack.set_window(int(n))

    def _analyse_stack(self, st, m: Measurement):
        """Ring measured on the stacked star (None when there is no usable ring)."""
        if st is None or m.star is None or self.analyzer.stack.count < 3:
            return None
        noise = m.background.sigma / math.sqrt(max(self.analyzer.stack.count, 1))
        try:
            sd = analyse_donut(st, 0.0, max(noise, 1e-6), threshold_fraction=self.analyzer.ring_fraction)
        except Exception:  # noqa: BLE001 - display only
            return None
        return sd if sd is not None and sd.valid and sd.inner is not None else None

    def _stack_verdict(self, sd) -> tuple[bool, str]:
        rel = sd.delta_r / max(sd.outer.r, 1e-6)
        enough = self.analyzer.stack.count >= 5 and not self._ring_too_small(sd)
        if enough and rel * 100 <= self.settings.collimated_pct:
            arcsec = sd.delta_r * self.settings.optics.arcsec_per_px
            return True, f"✓ Collimated (stack) · offset {sd.delta_r:.1f} px ({arcsec:.2f}″)"
        return False, ""

    def _donut_overlays(self, v, d, ok: bool, text: str) -> None:
        v.outer = (d.outer.x, d.outer.y, d.outer.r)
        if d.inner is not None:
            v.inner = (d.inner.x, d.inner.y, d.inner.r)
        v.goal = (d.outer.x, d.outer.y, max(self.settings.collimated_pct / 100 * d.outer.r, 1.5), ok)
        if text:
            v.banner = (text, ok)
        if self.chk_arrow.isChecked() and d.inner is not None and not ok:
            # from the shadow centre to where it has to go; 6x longer than the error so it is
            # visible, and it shrinks as the shadow gets closer
            dx, dy = d.outer.x - d.inner.x, d.outer.y - d.inner.y
            v.arrow = (d.inner.x, d.inner.y, math.degrees(math.atan2(dy, dx)),
                       min(6 * math.hypot(dx, dy), d.outer.r), "")

    def _ring_too_small(self, d) -> bool:
        """So close to focus that the offset reads too small: never "Collimated" (the focus hint says defocus more)."""
        o = self.settings.optics
        return d.outer.r < smallest_true_ring(o.aperture_mm, o.arcsec_per_px)

    def _collimation_verdict(self, m: Measurement, d) -> tuple[bool, str]:
        """Collimated when the smoothed shadow offset is within the tolerance and the readings are steady."""
        if d.outer.r <= 0 or not math.isfinite(m.delta_r) or self._ring_too_small(d):
            return False, ""
        arcsec = m.delta_r * self.settings.optics.arcsec_per_px
        if self.analyzer.collimated(m, self.settings.collimated_pct / 100.0):
            return True, f"✓ Collimated · offset {m.delta_r:.1f} px ({arcsec:.2f}″)"
        return False, ""

    def _refresh(self, m: Measurement) -> None:
        w = self.worker
        if self.practice_card.isVisible():
            self.practice.sync()
        self.lbl_fps.setText(f"{w.fps:.0f} fps" if w and w.fps else "")
        # histogram
        hs = m.hist
        lost = self.analyzer.selected is not None and m.star is None
        if self.auto_stretch and not lost:  # keep the levels while a tracked star is lost, so it fades
            self.levels = auto_levels(hs)
            if m.star is not None:
                # scale to the star, not to a stray hot pixel elsewhere in the frame
                top = float(np.percentile(m.star_crop, 99.8)) if m.star_crop is not None else m.star.peak
                self.levels = (self.levels[0], max(self.levels[0] + 1, top))
        b, wl = self.levels
        self.hist.set_data(hs.counts, hs.max_adu, hs.median)
        self.hist.set_levels(b, wl)
        sat = hs.saturated_pct > 0.001 or (m.psf is not None and m.psf.saturated)
        peak = m.star.peak if m.star else hs.maximum
        frac = peak / max(hs.max_adu, 1.0)
        self.headroom.set_fraction(frac)
        self.lbl_hstats.setText("Clipping: shorten the exposure" if sat else f"Star peak {frac * 100:.0f} %")
        theme.set_tone(self.lbl_hstats, "bad" if sat else "")
        self.lbl_hstats.setToolTip(f"Levels {b:.0f}–{wl:.0f} · median {hs.median:.0f} · brightest {hs.maximum:.0f} "
                                   f"of {hs.max_adu:.0f} · clipped {hs.saturated_pct:.3f} %")
        mode = self.settings.stretch_mode

        # live star
        v = self.view_star
        v.clear_overlays()
        tracking = self.analyzer.selected is not None and m.star_crop is not None
        st = self.analyzer.stack.image
        sd = self._analyse_stack(st, m)
        show_stack = (self.chk_stacked.isChecked() and tracking and st is not None
                      and m.star is not None and sd is not None)
        if show_stack:
            img = st
            ox = oy = 0
        elif tracking:
            img = m.star_crop
            ox, oy = m.crop_origin
        else:
            img = self.analyzer.clean if self.analyzer.clean is not None else self.last_frame
            ox = oy = 0
            if img is not None and img.ndim == 3:
                img = img.mean(axis=2)
        if img is not None:
            if show_stack:
                img8 = self._display(img, 0, max(float(np.percentile(img, 99.9)), 1e-3), mode)
            else:
                img8 = self._display(img, b, wl, mode)
            if self.chk_ring.isChecked():
                img8 = ring_enhance(img8)
            v.set_image(img8)
        if tracking:
            v.badge = "Star lost: too faint? Press Release to search the whole view" if m.star is None else ""
        else:
            v.badge = "Click the star" if m.star else "No star found"
        self.btn_release.setVisible(self.analyzer.selected is not None)
        d = m.donut
        if m.star is not None:
            if show_stack:
                ok, text = self._stack_verdict(sd)
                self._donut_overlays(v, sd, ok, text)
                v.badge = "Stacked view"
            elif tracking and d is not None and d.valid:
                ok, text = self._collimation_verdict(m, d)
                self._donut_overlays(v, d, ok, text)
                theme.set_tone(self.lbl_dr, "good" if ok else "")
            elif tracking:
                r = m.psf.hfd_px / 2 if m.psf is not None and math.isfinite(m.psf.hfd_px) else 4
                v.outer = (m.star.x - ox, m.star.y - oy, max(r, 2.0))
            else:
                v.marker = (m.star.x - ox, m.star.y - oy)
        if self.reference is not None and tracking and not show_stack and m.star_crop is not None and d is not None:
            # draw the reference rings centred on today's outer edge
            r = self.reference
            dx, dy = d.outer.x - r.outer.x, d.outer.y - r.outer.y
            v.reference = ((r.outer.x + dx, r.outer.y + dy, r.outer.r),
                           (r.inner.x + dx, r.inner.y + dy, r.inner.r) if r.inner else None)
        if self.ctrl.state == State.GUIDING and self.ctrl.target is not None and not show_stack:
            v.target = (self.ctrl.target[0] - ox, self.ctrl.target[1] - oy)
        v.update()

        # stack, with rings and arrow measured on the stack itself (steady: seeing and noise average out)
        vs = self.view_stack
        vs.clear_overlays()
        if st is not None:
            top = float(np.percentile(st, 99.9))
            vs.set_image(self._display(st, 0, max(top, 1e-3), mode))
            if sd is not None:
                ok, text = self._stack_verdict(sd)
                self._donut_overlays(vs, sd, ok, "✓ Collimated" if ok else "")
                vs.crosshair = (sd.outer.x, sd.outer.y)
            else:
                vs.marker = (st.shape[1] / 2, st.shape[0] / 2)
        else:
            vs.set_image(None)
        vs.update()
        n = self.analyzer.stack.count
        self.lbl_stack.setText(f"{n} frames · ΔR {sd.delta_r:.1f} px" if sd is not None else f"{n} frames")
        if self.analyzer.stack.max_window < self.spn_stack.value():
            self.lbl_stack.setToolTip(f"Large star: at most {self.analyzer.stack.max_window} frames fit in memory")

        # score
        if m.defocused:
            self.lbl_gi.setText(_fmt(m.centring_score, ".0f"))
            self.lbl_dr.setText(f"{_fmt(m.delta_r, '.1f')} px")
            hint, tone = self._focus_hint(m)
            self.lbl_state.setText(hint if hint else "Defocused")
            theme.set_tone(self.lbl_state, tone)
            gi = m.centring_score
            theme.set_tone(self.lbl_gi, "good" if gi >= 90 else "warn" if gi >= 60 else "bad")
        else:
            # with no star in view, old numbers would be read as current ones while turning screws
            # last ring values only beside a measured in-focus star; never next to an unreadable blob
            ld = m.last_defocused if m.star is not None and m.psf is not None else None
            if ld is not None and not ld.valid:
                ld = None
            self.lbl_gi.setText(_fmt(ld.centring_score, ".0f") if ld else "—")
            theme.set_tone(self.lbl_gi, "")
            self.lbl_dr.setText(f"{_fmt(ld.delta_r, '.1f')} px" if ld else "—")
            self._ring_r = None
            if m.overexposed:
                self.lbl_state.setText(m.notes[0])
                theme.set_tone(self.lbl_state, "bad")
            elif m.star is None:
                self.lbl_state.setText("Star lost" if self.analyzer.selected is not None else "")
                theme.set_tone(self.lbl_state, "warn" if self.analyzer.selected is not None else "")
            elif m.psf is None:
                self.lbl_state.setText(m.notes[0] if m.notes else "Star found")
                theme.set_tone(self.lbl_state, "warn")
            else:
                hint, tone = self._focus_hint(m)
                self.lbl_state.setText(f"In focus · {hint}" if hint else "In focus")
                theme.set_tone(self.lbl_state, tone)
        if show_stack:
            # readouts from the stack too, so the numbers match the steady picture
            self.lbl_dr.setText(f"{sd.delta_r:.1f} px")
            gi = sd.centring_score
            self.lbl_gi.setText(_fmt(gi, ".0f"))
            theme.set_tone(self.lbl_gi, "good" if gi >= 90 else "warn" if gi >= 60 else "bad")
            theme.set_tone(self.lbl_dr, "good" if self._stack_verdict(sd)[0] else "")
            self._ring_r = sd.outer.r if self._ring_r is None else 0.8 * self._ring_r + 0.2 * sd.outer.r
            hint, tone = focus_hint(self._ring_r, self.focus_target()) if self.settings.focus_hint else ("", "")
            self.lbl_state.setText(f"Stacked · {hint}" if hint else "Stacked")
            theme.set_tone(self.lbl_state, tone)
        if m.notes and not show_stack:
            # keep the focus advice next to warnings such as a saturated core (a slightly
            # defocused star is often reported that way and needs "Defocus more")
            hint, tone = self._focus_hint(m) if m.star else ("", "")
            self.lbl_state.setText(" · ".join(m.notes + ([hint] if hint else [])))
            theme.set_tone(self.lbl_state, tone if hint else "")
        fw = m.fwhm_arcsec if math.isfinite(m.fwhm_arcsec) else m.last_valid_fwhm_arcsec
        self.lbl_fwhm.setText(f"{_fmt(fw, '.2f')}″" if math.isfinite(fw) else "—")
        self.lbl_fwhm_sub.setText("FWHM" if math.isfinite(m.fwhm_arcsec) else "FWHM (last in focus)")
        circ = d.circularity if d is not None else float("nan")
        stab = m.stability_pct
        self.lbl_circ.setText(f"Circularity: {_fmt(circ, '.3f')} · Stability: "
                              f"{'unavailable' if stab is None else f'{stab:.0f}%'}")
        self.lbl_stab.setText(f"Stability {'—' if stab is None else f'{stab:.0f} %'}")
        theme.set_tone(self.lbl_stab, "" if stab is None else "good" if stab < 10 else "warn" if stab < 20 else "bad")

        # guiding status
        st_ = self.ctrl.state
        if st_ == State.GUIDING:
            self.lbl_guiding.setText("● Auto-centre on")
            theme.set_tone(self.lbl_guiding, "good")
        elif st_ in (State.CAL_RA_OUT, State.CAL_RA_BACK, State.CAL_DEC_OUT, State.CAL_DEC_BACK):
            self.lbl_guiding.setText(f"● Calibrating: {st_.value}")
            theme.set_tone(self.lbl_guiding, "warn")
        elif st_ == State.STOPPED:
            self.lbl_guiding.setText("● Stopped: press Stop again to release")
            theme.set_tone(self.lbl_guiding, "bad")
        else:
            self.lbl_guiding.setText("")
            theme.set_tone(self.lbl_guiding, "")
            # calibration finished while in AUTOMATIC: start recentring
            if self.ctrl.paused:
                self.ctrl.paused = False
                self.rb_manual.setChecked(True)
            elif self.rb_auto.isChecked() and self.ctrl.calibration is not None and self.mount is not None:
                self.ctrl.start_guiding(self._centre_target, time.monotonic())
                self._centre_target = None
            elif self.rb_auto.isChecked() and self.ctrl.calibration is None:
                self.rb_manual.setChecked(True)
        if self.ctrl.calibration is not None:
            self.settings.calibration = self.ctrl.calibration.to_dict()
        if self.calib_dialog is not None and self.calib_dialog.isVisible():
            self.calib_dialog.refresh()
        if self.motor_dialog is not None and self.motor_dialog.isVisible():
            self.motor_dialog.refresh()

        for win in self.enlarged.values():
            if win.isVisible():
                win.sync()
        if self.details is not None and self.details.isVisible():
            self._update_details()

    def _update_details(self) -> None:
        m = self.last
        if m is None:
            return
        o = self.settings.optics
        rows = [("Frame", str(m.frame_index)),
                ("Background", f"{m.background.level:.1f} ± {m.background.sigma:.1f} ADU")]
        if m.star:
            rows += [("Star position", f"{m.star.x:.1f}, {m.star.y:.1f} px"),
                     ("Star peak", f"{m.star.peak:.0f} ADU"),
                     ("Star radius", f"{m.star.radius:.1f} px")]
        d = m.donut
        if d is not None and d.valid:
            rows += [("Outer centre", f"{d.outer.x:.2f}, {d.outer.y:.2f}"),
                     ("Outer radius", f"{d.outer.r:.2f} px"),
                     ("Shadow centre", f"{d.inner.x:.2f}, {d.inner.y:.2f}"),
                     ("Shadow radius", f"{d.inner.r:.2f} px"),
                     ("Offset ΔX, ΔY (raw)", f"{d.offset_x:+.2f}, {d.offset_y:+.2f} px"),
                     ("ΔR (raw)", f"{d.delta_r:.2f} px ({d.relative_offset * 100:.1f}% of radius)"),
                     ("ΔR (smoothed)", f"{m.delta_r:.2f} px"),
                     ("Thin side direction", f"{d.thin_side_deg:.0f}°"),
                     ("Obstruction (measured)", f"{d.obstruction * 100:.0f}%"),
                     ("Circularity", f"{d.circularity:.4f}"),
                     ("Ring thickness min/max", f"{d.ring_profile.min():.1f} / {d.ring_profile.max():.1f} px"),
                     ("Score", f"{m.centring_score:.1f}")]
        if m.psf is not None:
            p = m.psf
            rows += [("FWHM", f"{p.fwhm_px:.2f} px = {p.fwhm_px * o.arcsec_per_px:.2f}″"),
                     ("FWHM X / Y", f"{p.fwhm_x_px:.2f} / {p.fwhm_y_px:.2f} px"),
                     ("HFD", f"{p.hfd_px:.2f} px"),
                     ("Ellipticity", f"{p.ellipticity:.3f} at {p.angle_deg:.0f}°"),
                     ("Saturated", "yes" if p.saturated else "no")]
        rows += [("Plate scale", f"{o.arcsec_per_px:.3f}″/px"),
                 ("Airy disc Ø", f"{o.airy_diameter_arcsec:.2f}″"),
                 ("Stack", f"{self.analyzer.stack.count} frames"),
                 ("Notes", "; ".join(m.notes) or "—")]
        self.details.set_rows(rows)

    def closeEvent(self, e: QCloseEvent) -> None:
        for w in list(self._retired):
            w.wait(15000)
        self.ctrl.stop()
        if self.phd2 is not None:
            self.phd2.disconnect()
        self.autocol.stop()
        if self.motors is not None:
            try:
                self.motors.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if self.api is not None:
            self.api.stop()
        if self.csv is not None:
            self.csv.close()
        if self.worker is not None and self.worker.recorder is not None:
            self.worker.recorder.close()
        self.stop_capture()
        self.disconnect_mount()
        self.settings.exposure_ms = self.spn_exp.value()
        self.settings.gain = int(self.spn_gain.value())
        self.settings.auto_exposure = self.chk_ae.isChecked()
        self.settings.offset = int(self.spn_offset.value())
        self._image_changed()
        self.settings.pulse_ms = self.spn_pulse.value()
        self.settings.ring_enhance = self.chk_ring.isChecked()
        self.settings.direction_arrow = self.chk_arrow.isChecked()
        self.settings.recenter_tolerance_px = self.ctrl.tolerance_px
        try:
            self.settings.save()
        except OSError:
            pass
        super().closeEvent(e)
