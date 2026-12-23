"""Dialogs: optics, device options, mount selection, calibration, help, details, simulator."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QWidget,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
)

from ..config import TELESCOPE_TYPES, Optics


def _dspin(lo, hi, val, dec=2, step=1.0, suffix=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    if suffix:
        s.setSuffix(suffix)
    return s


class OpticsDialog(QDialog):
    def __init__(self, optics: Optics, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Optical setup")
        self.o = optics
        f = QFormLayout(self)
        self.type = QComboBox()
        self.type.addItems(TELESCOPE_TYPES)
        self.type.setCurrentText(optics.telescope_type)
        self.aperture = _dspin(20, 3000, optics.aperture_mm, 0, 10, " mm")
        self.focal = _dspin(50, 50000, optics.native_focal_mm, 0, 10, " mm")
        self.barlow = _dspin(0.3, 10, optics.barlow, 2, 0.5, " ×")
        self.pixel = _dspin(0.5, 30, optics.pixel_um, 2, 0.1, " µm")
        self.obstruction = _dspin(0, 60, optics.central_obstruction_pct, 0, 1, " %")
        self.result = QLabel()
        self.result.setObjectName("readout")
        f.addRow("Telescope type", self.type)
        f.addRow("Aperture", self.aperture)
        f.addRow("Native focal length", self.focal)
        f.addRow("Barlow / reducer", self.barlow)
        f.addRow("Camera pixel size", self.pixel)
        f.addRow("Central obstruction", self.obstruction)
        f.addRow(self.result)
        for w in (self.aperture, self.focal, self.barlow, self.pixel):
            w.valueChanged.connect(self._update)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self._update()

    def values(self) -> Optics:
        return Optics(
            self.type.currentText(),
            self.aperture.value(),
            self.focal.value(),
            self.barlow.value(),
            self.pixel.value(),
            self.o.binning,
            self.obstruction.value(),
            True,
        )

    def _update(self):
        o = self.values()
        self.result.setText(
            f"Total {o.total_focal_mm:,.0f} mm  f/{o.focal_ratio:.1f}  "
            f'{o.arcsec_per_px:.3f}"/px  Airy Ø {o.airy_diameter_arcsec:.2f}"'
        )


class OptionsDialog(QDialog):
    """Generic editor for a driver's ``options()`` dict."""

    def __init__(self, title: str, options: dict, apply, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        f = QFormLayout(self)
        self.apply = apply
        if not options:
            f.addRow(QLabel("This camera has no extra options."))
        for name, (val, kind, rng) in options.items():
            if kind == "int":
                w = QSpinBox()
                w.setRange(int(rng[0]), int(rng[1]))
                w.setValue(int(val))
            else:
                w = _dspin(rng[0], rng[1], float(val), 3, (rng[1] - rng[0]) / 100)
            w.valueChanged.connect(lambda v, n=name: self.apply(n, v))
            f.addRow(name, w)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        f.addRow(bb)


class MountDialog(QDialog):
    """Pick the mount driver. Returns (kind, address)."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose mount")
        self.s = settings
        v = QVBoxLayout(self)
        self.group = QButtonGroup(self)
        self.rb = {}
        for kind, label in (
            ("Simulator", "Simulator (practice without a telescope)"),
            ("ASCOM", "ASCOM driver (Windows)"),
            ("Alpaca", "ASCOM Alpaca (network, any OS)"),
            ("LX200", "LX200 / OnStep (serial port or WiFi)"),
        ):
            rb = QRadioButton(label)
            self.group.addButton(rb)
            self.rb[kind] = rb
            v.addWidget(rb)
        self.rb.get(settings.last_mount, self.rb["Simulator"]).setChecked(True)
        if sys.platform != "win32":
            self.rb["ASCOM"].setEnabled(False)
            self.rb["ASCOM"].setToolTip("ASCOM COM drivers only exist on Windows")
        form = QFormLayout()
        self.alpaca = QLineEdit(settings.alpaca_address)
        disc = QPushButton("Discover")
        disc.clicked.connect(self._discover)
        row = QHBoxLayout()
        row.addWidget(self.alpaca)
        row.addWidget(disc)
        form.addRow("Alpaca server", row)
        self.lx = QComboBox()
        self.lx.setEditable(True)
        self.lx.addItems(self._serial_ports())
        self.lx.setCurrentText(settings.lx200_port)
        form.addRow("LX200 port", self.lx)
        self.indi = QLineEdit(settings.indi_address)
        self.indi.setPlaceholderText("localhost:7624 [device name]")
        form.addRow("INDI server", self.indi)
        v.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    @staticmethod
    def _serial_ports() -> list[str]:
        try:
            from serial.tools import list_ports  # type: ignore

            return [p.device for p in list_ports.comports()]
        except Exception:  # noqa: BLE001
            return []

    def _discover(self):
        from ..drivers.alpaca import discover

        found = discover()
        if found:
            self.alpaca.setText(f"{found[0][0]}:{found[0][1]}")
            self.rb["Alpaca"].setChecked(True)
        else:
            self.alpaca.setPlaceholderText("No Alpaca server answered")

    def choice(self) -> tuple[str, str]:
        kind = next(k for k, rb in self.rb.items() if rb.isChecked())
        addr = {"Alpaca": self.alpaca.text().strip(), "LX200": self.lx.currentText().strip(),
                "INDI": self.indi.text().strip()}.get(kind, "")
        return kind, addr


class CameraSourceDialog(QDialog):
    """Network / webcam camera selection for sources that need an address."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Alpaca camera")
        f = QFormLayout(self)
        self.addr = QLineEdit(settings.alpaca_address)
        self.num = QSpinBox()
        self.num.setRange(0, 15)
        f.addRow("Server (host:port)", self.addr)
        f.addRow("Device number", self.num)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


class CalibrationDialog(QDialog):
    start_requested = Signal()

    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mount calibration and recentring")
        self.ctrl = ctrl
        f = QFormLayout(self)
        info = QLabel(
            "Calibration pulses the mount East/West and North/South and measures how the star "
            "moves on the sensor. Run it once per camera orientation. Recentring then uses it to "
            "keep the star at its reference position while you turn the collimation screws."
        )
        info.setWordWrap(True)
        f.addRow(info)
        self.cal_ms = QSpinBox()
        self.cal_ms.setRange(50, 10000)
        self.cal_ms.setValue(ctrl.cal_pulse_ms)
        self.cal_ms.setSuffix(" ms")
        self.tol = _dspin(1, 200, ctrl.tolerance_px, 1, 1, " px")
        self.aggr = _dspin(0.1, 1.0, ctrl.aggressiveness, 2, 0.05)
        self.maxp = QSpinBox()
        self.maxp.setRange(50, 10000)
        self.maxp.setValue(ctrl.max_pulse_ms)
        self.maxp.setSuffix(" ms")
        self.settle = _dspin(0, 10, ctrl.settle_s, 1, 0.1, " s")
        f.addRow("Calibration pulse", self.cal_ms)
        f.addRow("Recentring tolerance", self.tol)
        f.addRow("Aggressiveness", self.aggr)
        f.addRow("Longest correction", self.maxp)
        f.addRow("Settle time", self.settle)
        self.status = QLabel()
        self.status.setObjectName("readout")
        f.addRow(self.status)
        btn = QPushButton("Start calibration")
        btn.clicked.connect(self._start)
        f.addRow(btn)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.refresh()

    def _apply(self):
        c = self.ctrl
        c.cal_pulse_ms = self.cal_ms.value()
        c.tolerance_px = self.tol.value()
        c.aggressiveness = self.aggr.value()
        c.max_pulse_ms = self.maxp.value()
        c.settle_s = self.settle.value()

    def _start(self):
        self._apply()
        self.start_requested.emit()

    def reject(self):
        self._apply()
        super().reject()

    def refresh(self):
        c = self.ctrl.calibration
        if c is None:
            t = "Not calibrated"
        else:
            t = (
                f"RA  {c.ra_px_per_ms[0] * 1000:+.1f}, {c.ra_px_per_ms[1] * 1000:+.1f} px/s\n"
                f"Dec {c.dec_px_per_ms[0] * 1000:+.1f}, {c.dec_px_per_ms[1] * 1000:+.1f} px/s\n"
                f"Axes off square by {c.orthogonality_error_deg:.1f}°"
            )
        self.status.setText(f"State: {self.ctrl.state.value}\n{t}")


INSTRUCTIONS = """
<h2>Star collimation with OpenCollimator</h2>
<p><b>Before you start.</b> Let the telescope cool down. Pick a bright star high in the sky (less
turbulence) and centre it. Use a high magnification: a Barlow helps. Enter your optics with
<i>Menu → Optics</i> so the measurements are in arcseconds.</p>
<h3>1. Connect</h3>
<p>Choose your camera and press <i>Start</i>. Set exposure and gain so the star is bright but not
saturated (keep the star peak bar under the histogram out of the red). Connect the mount if it supports
pulse guiding (ASCOM, Alpaca, LX200/OnStep). Click the star to track it.</p>
<h3>2. Rough collimation (defocused)</h3>
<p>Defocus until the star becomes a ring with a dark central shadow (20 to 60 pixels radius works
well). <i>Offset</i> is the distance between the shadow and the centre of the ring, and
<i>Score</i> runs to 100 for a perfectly centred shadow. The green arrow starts at the shadow and points to where
it has to go; it gets shorter as you get closer.</p>
<p>Turn one collimation screw a small amount and watch the arrow: shorter means keep going, longer means
turn the other way or try another screw. When the target circle turns green and <b>✓ Collimated</b>
appears, you are done. The star will drift: with <i>Auto-centre</i> the mount brings it back; in <i>Manual</i>
use the N/E/W/S buttons. Repeat until the offset is close to 0.</p>
<ul>
<li><b>Newtonian:</b> adjust the primary mirror screws.</li>
<li><b>SCT / EdgeHD:</b> adjust the three secondary screws (never loosen one fully).</li>
<li><b>Maksutov:</b> most use primary push-pull screws at the back.</li>
<li><b>RC / Dall-Kirkham:</b> adjust the secondary for on-axis concentricity; the primary tilt
needs off-axis stars (check star shapes at the field corners).</li>
<li><b>Prime focus:</b> tilt the camera/corrector assembly.</li>
</ul>
<h3>3. Fine collimation (in focus)</h3>
<p>Refocus. Watch <i>FWHM</i> and the stack: the core should be round, with any flare
symmetric. Turn on <i>Reference</i> to keep your last defocused outline on screen. Let the
readings settle before judging; a high <i>Stability</i> percentage means seeing is
dominating.</p>
<h3>4. Verify</h3>
<p>Check slightly inside and outside focus: the rings should look the same on both sides.</p>
<h3>Safety</h3>
<p><i>Stop</i> (or Esc) stops recentring, aborts mount motion and blocks new pulses until you
click it again. A pulse that the mount has already accepted may finish.</p>
"""


class InstructionsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Instructions")
        v = QVBoxLayout(self)
        t = QTextBrowser()
        t.setHtml(INSTRUCTIONS)
        v.addWidget(t)
        self.resize(640, 620)


class DetailsDialog(QDialog):
    """Live table of every measurement."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Measurement details")
        self.setWindowModality(Qt.NonModal)
        v = QVBoxLayout(self)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Quantity", "Value"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        v.addWidget(self.table)
        self.resize(420, 520)

    def set_rows(self, rows: list[tuple[str, str]]):
        self.table.setRowCount(len(rows))
        for i, (k, val) in enumerate(rows):
            self.table.setItem(i, 0, QTableWidgetItem(k))
            self.table.setItem(i, 1, QTableWidgetItem(val))


class SimulatorDialog(QDialog):  # replaced by ui/practice.py in the main window; kept for scripts
    """Practice collimating with the simulated telescope."""

    def __init__(self, sky, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Practice telescope (simulator)")
        self.sky = sky
        g = QGridLayout(self)
        intro = QLabel(
            "Turn the three simulated collimation screws to bring the shadow to the centre. "
            "Each turn also moves the star, just like on a real telescope."
        )
        intro.setWordWrap(True)
        g.addWidget(intro, 0, 0, 1, 4)
        for i, ang in enumerate(sky.screw_angles_deg):
            g.addWidget(QLabel(f"Screw {i + 1} ({ang:.0f}°)"), i + 1, 0)
            for j, t in enumerate((-0.25, -0.05, 0.05, 0.25)):
                b = QPushButton(f"{t:+.2f}")
                b.clicked.connect(lambda _=False, i=i, t=t: self.sky.turn_screw(i, t))
                g.addWidget(b, i + 1, j + 1)
        g.addWidget(QLabel("Focus"), 5, 0)
        self.focus = QSlider(Qt.Horizontal)
        self.focus.setRange(0, 200)
        self.focus.setValue(int(sky.defocus_px))
        self.focus.valueChanged.connect(lambda v: setattr(self.sky, "defocus_px", float(v)))
        g.addWidget(self.focus, 5, 1, 1, 4)
        g.addWidget(QLabel("Seeing"), 6, 0)
        self.seeing = QSlider(Qt.Horizontal)
        self.seeing.setRange(0, 80)
        self.seeing.setValue(int(sky.seeing_px * 10))
        self.seeing.valueChanged.connect(self._seeing)
        g.addWidget(self.seeing, 6, 1, 1, 4)
        rnd = QPushButton("Random miscollimation")
        rnd.clicked.connect(self._random)
        g.addWidget(rnd, 7, 0, 1, 5)

    def _seeing(self, v):
        self.sky.seeing_px = v / 10.0
        self.sky.jitter_px = v / 25.0

    def _random(self):
        import random

        with self.sky.lock:
            self.sky.collim_x = random.uniform(-0.25, 0.25)
            self.sky.collim_y = random.uniform(-0.25, 0.25)


class MotorDialog(QDialog):
    """Motorised collimation (experimental): connect motors, jog, learn, run the closed loop."""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        from ..drivers.collimator.registry import collimator_drivers

        self.win = win
        self.setWindowTitle("Motorised collimation (experimental)")
        self.setWindowModality(Qt.NonModal)
        v = QVBoxLayout(self)
        warn = QLabel("Experimental. Motors turn your collimation screws. Start with small steps and "
                      "Dry run on, keep a hand near Stop (Esc), and use Return to start "
                      "to undo everything this session moved.")
        warn.setWordWrap(True)
        warn.setProperty("tone", "warn")
        v.addWidget(warn)
        f = QFormLayout()
        self.driver = QComboBox()
        self.drivers = collimator_drivers()
        self.driver.addItems(list(self.drivers))
        self.driver.currentTextChanged.connect(self._driver_changed)
        self.conn = QLineEdit()
        f.addRow("Motor driver", self.driver)
        f.addRow("Connection", self.conn)
        row = QHBoxLayout()
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.clicked.connect(self._connect)
        self.btn_disconnect = QPushButton("Disconnect")
        self.btn_disconnect.clicked.connect(self._disconnect)
        row.addWidget(self.btn_connect)
        row.addWidget(self.btn_disconnect)
        f.addRow(row)
        v.addLayout(f)

        self.jog_box = QWidget()
        self.jog = QGridLayout(self.jog_box)
        v.addWidget(self.jog_box)

        f2 = QFormLayout()
        self.step = QSpinBox()
        self.step.setRange(1, 5000)
        self.step.setValue(50)
        self.probe = QSpinBox()
        self.probe.setRange(5, 5000)
        self.probe.setValue(200)
        self.maxmove = QSpinBox()
        self.maxmove.setRange(1, 20000)
        self.maxmove.setValue(1000)
        self.limit = QSpinBox()
        self.limit.setRange(10, 1_000_000)
        self.limit.setValue(5000)
        self.tol = _dspin(0.1, 20, 0.6, 2, 0.1, " px")
        self.dry = QCheckBox("Dry run (show planned moves, move nothing)")
        self.dry.setChecked(True)
        f2.addRow("Jog step", self.step)
        f2.addRow("Learning probe", self.probe)
        f2.addRow("Largest single move", self.maxmove)
        f2.addRow("Travel limit from start (±)", self.limit)
        f2.addRow("Target ΔR", self.tol)
        f2.addRow(self.dry)
        v.addLayout(f2)

        row = QHBoxLayout()
        for text, fn in (("Learn + collimate", lambda: self._start(True)), ("Collimate", lambda: self._start(False)),
                         ("Stop", self._stop), ("Return to start", self._return), ("Save move log...", self._save)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        self.status = QLabel("Motors: not connected")
        self.status.setObjectName("readout")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self._driver_changed(self.driver.currentText())
        self.refresh()

    def _driver_changed(self, name):
        self.conn.setPlaceholderText(self.drivers.get(name, ""))
        self.conn.setEnabled(bool(self.drivers.get(name)))

    def _apply(self):
        m = self.win.motors
        ac = self.win.autocol
        if m is not None:
            m.max_step = self.maxmove.value()
            m.travel_limit = self.limit.value()
            m.dry_run = self.dry.isChecked()
        ac.probe_steps = self.probe.value()
        ac.max_move = self.maxmove.value()
        ac.tolerance_px = self.tol.value()

    def _connect(self):
        from ..drivers.collimator.registry import make_collimator
        self._disconnect()
        try:
            m = make_collimator(self.driver.currentText(), self.conn.text())
            desc = m.connect()
        except Exception as e:  # noqa: BLE001
            self.win.log(f"Motors: {e}")
            self.status.setText(f"Connection failed: {e}")
            return
        m.reset_session()
        self.win.motors = m
        self.win.autocol.motors = m
        if self.win.btn_estop.isChecked():
            m.emergency_stop()
        self.win.log(f"Motors connected: {desc}")
        while self.jog.count():
            w = self.jog.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, name in enumerate(m.axes):
            self.jog.addWidget(QLabel(name), i, 0)
            for j, sign in enumerate((-1, 1)):
                b = QPushButton("−" if sign < 0 else "+")
                b.clicked.connect(lambda _=False, i=i, sign=sign: self._jog(i, sign))
                self.jog.addWidget(b, i, j + 1)
        self._apply()
        self.refresh()

    def _disconnect(self):
        if self.win.motors is not None:
            self.win.autocol.stop()
            try:
                self.win.motors.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.win.motors = None
            self.win.autocol.motors = None
            self.win.log("Motors disconnected")
        self.refresh()

    def _jog(self, axis, sign):
        self._apply()
        try:
            self.win.motors.move(axis, sign * self.step.value(), "manual jog")
        except Exception as e:  # noqa: BLE001
            self.win.log(f"Motors: {e}")
        self.refresh()

    def _start(self, learn):
        import time
        self._apply()
        if self.win.motors is None:
            self.win.log("Connect the motors first")
            return
        if self.win.last is None or not self.win.last.defocused:
            self.win.log("Auto-collimation needs a defocused star with a visible shadow")
            return
        try:
            self.win.autocol.start(time.monotonic(), learn=learn or None)
        except Exception as e:  # noqa: BLE001
            self.win.log(f"Auto-collimation: {e}")
        self.refresh()

    def _stop(self):
        self.win.autocol.stop()
        self.refresh()

    def _return(self):
        if self.win.motors is None:
            return
        self._apply()
        self.win.autocol.stop()
        try:
            self.win.motors.return_to_start()
            self.win.log("Motors returned to the session start")
        except Exception as e:  # noqa: BLE001
            self.win.log(f"Motors: {e}")
        self.refresh()

    def _save(self):
        from PySide6.QtWidgets import QFileDialog
        if self.win.motors is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save move log", "collimation-moves.csv", "CSV (*.csv)")
        if path:
            self.win.motors.save_journal(path)

    def refresh(self):
        m = self.win.motors
        ac = self.win.autocol
        if m is None:
            self.status.setText("Motors: not connected")
            return
        pos = ", ".join(f"{p:+d}" for p in m.session_position) if m.session_position else "0"
        last = m.journal[-1] if m.journal else None
        hist = " → ".join(f"{h:.1f}" for h in ac.history[-6:])
        self.status.setText(f"State: {ac.state.value}{' (DRY RUN)' if m.dry_run else ''}\n"
                            f"Steps from start: {pos}\n"
                            f"ΔR history: {hist or '—'}\n"
                            f"Last move: {f'{m.axes[last.axis]} {last.steps:+d} ({last.reason})' if last else '—'}")


SOLVER_HELP = {
    "Skyshot": (
        "Skyshot is a free offline plate solver (engine under the Apache 2.0 licence, "
        "<a href='https://github.com/ashtree74/skyshot-solver'>project page</a>). The downloadable apps include "
        "the <b>skyshot</b> program; from source, build it with cargo. Its star data is a separate download "
        "from skyshot.app with its own terms: <b>non-commercial use only</b> (see LICENSE-DATA.txt in each "
        "download). OpenCollimator does not ship the data. Collimation fields are narrow, so take Full + DEEP."),
    "ASTAP": (
        "ASTAP is a free plate solver (MPL 2.0). Install it and a star database from "
        "<a href='https://www.hnsky.org/astap.htm'>hnsky.org/astap.htm</a>. For collimation fields "
        "(well under a degree) take the D80 or D50 database. Leave the folder empty to use ASTAP's own."),
}


class SolverDialog(QDialog):
    """Where the plate solver program and its star data are."""

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        s = win.settings
        self.name = s.plate_solver if s.plate_solver in SOLVER_HELP else "Skyshot"
        self.setWindowTitle(f"Plate solving: {self.name}")
        v = QVBoxLayout(self)
        info = QLabel(SOLVER_HELP[self.name])
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        info.setTextFormat(Qt.RichText)
        v.addWidget(info)
        f = QFormLayout()
        self.program = QLineEdit(s.solver_program)
        self.program.setPlaceholderText("Found automatically when installed in the usual place")
        self.data = QLineEdit(s.solver_data)
        self.data.setPlaceholderText("Default folder")
        bp, bd = QPushButton("Choose..."), QPushButton("Choose...")
        bp.clicked.connect(self._pick_program)
        bd.clicked.connect(self._pick_data)
        for label, edit, btn in (("Program", self.program, bp), ("Star data folder", self.data, bd)):
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            row.addWidget(btn)
            f.addRow(label, row)
        v.addLayout(f)
        self.download = None
        if self.name == "Skyshot":
            from ..platesolve.skyshot import PRESETS
            row = QHBoxLayout()
            self.preset = QComboBox()
            for key, (label, mb) in PRESETS.items():
                self.preset.addItem(f"{label} ({mb / 1000:.1f} GB)", key)
            self.preset.setCurrentIndex(len(PRESETS) - 1)
            self.btn_download = QPushButton("Download star data...")
            self.btn_download.clicked.connect(self.start_download)
            row.addWidget(self.preset, 1)
            row.addWidget(self.btn_download)
            v.addLayout(row)
            from PySide6.QtCore import QTimer
            self.dl_timer = QTimer(self)
            self.dl_timer.timeout.connect(self._poll_download)
        self.status = QLabel()
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        for e in (self.program, self.data):
            e.textChanged.connect(self._check)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._check()
        self.resize(560, 300)

    def _pick_program(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Solver program")
        if path:
            self.program.setText(path)

    def _pick_data(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path = QFileDialog.getExistingDirectory(self, "Star data folder")
        if path:
            self.data.setText(path)

    def start_download(self) -> None:
        from PySide6.QtWidgets import QCheckBox as _Check
        from PySide6.QtWidgets import QMessageBox

        from ..platesolve.skyshot import DATA_RELEASE, PRESETS, DataDownload, tools_dir
        tools = tools_dir(self.program.text().strip())
        if tools is None:
            self.status.setText("Skyshot's download tools are not here: they come with the downloadable apps, or "
                                "choose the skyshot program inside its source checkout first.")
            return
        key = self.preset.currentData()
        box = QMessageBox(self)
        box.setWindowTitle("Skyshot star data")
        box.setTextFormat(Qt.RichText)
        # macOS draws the main text bold: keep it to the question, the terms go in the informative text
        box.setText(f"Download Skyshot star data {DATA_RELEASE} ({PRESETS[key][1] / 1000:.1f} GB) "
                    "from skyshot.app?")
        box.setInformativeText(
            "The data is made by Skyshot's author from ASTAP and ESA Gaia catalogues "
            "and is offered for <b>non-commercial use only</b>, under the terms in LICENSE-DATA.txt that come "
            "with it (also at <a href='https://skyshot.app/downloads/'>skyshot.app/downloads</a>). Skyshot's "
            "own downloader checks every file. For commercial work use ASTAP instead.")
        chk = _Check("I will use this star data for non-commercial purposes only")
        box.setCheckBox(chk)
        box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        if box.exec() != QMessageBox.Ok:
            self.status.setText("Download cancelled: nothing was downloaded.")
            return
        if not chk.isChecked():
            self.status.setText("Not downloaded: the data may only be used non-commercially.")
            return
        self.download = DataDownload(tools, key)
        self.download.start()
        self.btn_download.setEnabled(False)
        self.status.setText("Starting the download...")
        self.dl_timer.start(500)

    def _poll_download(self) -> None:
        d = self.download
        if d is None:
            return
        if not d.done:
            self.status.setText(d.progress or "Starting the download...")
            return
        self.dl_timer.stop()
        self.btn_download.setEnabled(True)
        if d.error:
            self.status.setText(f"Download failed: {d.error}")
        else:
            self.data.setText(str(d.dest))
            self._check()

    def _check(self, *_) -> None:
        from ..platesolve import make_solver
        problem = make_solver(self.name, self.program.text().strip(), self.data.text().strip()).problem()
        self.status.setText(problem or "✓ Ready")

    def accept(self) -> None:
        s = self.win.settings
        s.solver_program, s.solver_data = self.program.text().strip(), self.data.text().strip()
        super().accept()
