"""Find a star: pick a bright collimation star, GoTo it and spiral search until it is in view."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import astro
from ..control.finder import FinderState

COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def _compass(az: float) -> str:
    return COMPASS[int((az + 22.5) % 360 // 45)]


def _dspin(lo, hi, val, dec, step, suffix="") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    s.setSuffix(suffix)
    return s


class FindStarDialog(QDialog):
    """Non-modal: stays open while the search runs, so you can watch the image."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Find a star")
        self.candidates: list[astro.Candidate] = []
        s = win.settings
        v = QVBoxLayout(self)

        intro = QLabel("Pick a bright single star high in the sky. OpenCollimator slews the mount to it "
                       "and, if the star is not in the small collimation field, searches around it in a spiral.")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        v.addWidget(intro)

        g = QGridLayout()
        self.lat = _dspin(-90, 90, s.site_lat if s.site_lat is not None else 0.0, 4, 0.5, "°")
        self.lon = _dspin(-180, 180, s.site_lon if s.site_lon is not None else 0.0, 4, 0.5, "°")
        self.lat.setToolTip("Latitude, north positive")
        self.lon.setToolTip("Longitude, east positive (west is negative)")
        self.btn_site = QPushButton("From mount")
        self.btn_site.setToolTip("Read the site location from the connected mount")
        self.btn_site.clicked.connect(self.site_from_mount)
        g.addWidget(QLabel("Latitude"), 0, 0)
        g.addWidget(self.lat, 0, 1)
        g.addWidget(QLabel("Longitude"), 0, 2)
        g.addWidget(self.lon, 0, 3)
        g.addWidget(self.btn_site, 0, 4)
        self.min_alt = _dspin(10, 85, s.finder_min_alt, 0, 5, "°")
        self.min_alt.setToolTip("Stars lower than this are left out: low stars suffer from seeing")
        self.mag_min = _dspin(-1.5, 4.5, s.finder_mag_min, 1, 0.5)
        self.mag_max = _dspin(-1.5, 4.5, s.finder_mag_max, 1, 0.5)
        self.mag_min.setToolTip("Brightest magnitude to list (very bright stars may need very short exposures)")
        self.mag_max.setToolTip("Faintest magnitude to list")
        self.chk_doubles = QCheckBox("Show double stars")
        self.chk_doubles.setChecked(s.finder_doubles)
        self.chk_doubles.setToolTip("Double stars are hidden by default: a companion spoils the ring pattern")
        g.addWidget(QLabel("Min altitude"), 1, 0)
        g.addWidget(self.min_alt, 1, 1)
        g.addWidget(QLabel("Magnitude"), 1, 2)
        mh = QHBoxLayout()
        mh.addWidget(self.mag_min)
        mh.addWidget(QLabel("to"))
        mh.addWidget(self.mag_max)
        g.addLayout(mh, 1, 3)
        g.addWidget(self.chk_doubles, 1, 4)
        v.addLayout(g)
        for w in (self.lat, self.lon, self.min_alt, self.mag_min, self.mag_max):
            w.valueChanged.connect(self.refresh_list)
        self.chk_doubles.toggled.connect(self.refresh_list)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Star", "Mag", "Altitude", "Direction", "Side", "From scope"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, 6):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(260)
        self.table.doubleClicked.connect(lambda _: self.go(search=True))
        self.table.setToolTip("Side: east or west of the meridian. Stay on one side so the mount does not flip.")
        v.addWidget(self.table, 1)

        h = QHBoxLayout()
        self.rings = QSpinBox()
        self.rings.setRange(0, 6)
        self.rings.setValue(s.finder_rings)
        self.rings.setToolTip("How far the spiral search goes: 3 rings cover 7 × 7 overlapping fields")
        h.addWidget(QLabel("Search rings"))
        h.addWidget(self.rings)
        self.lbl_fov = QLabel()
        self.lbl_fov.setObjectName("muted")
        h.addWidget(self.lbl_fov, 1)
        v.addLayout(h)

        ps = QHBoxLayout()
        self.solver = QComboBox()
        self.solver.addItems(["Off", "Skyshot", "ASTAP"])
        self.solver.setCurrentText(s.plate_solver if s.plate_solver in ("Skyshot", "ASTAP") else "Off")
        self.solver.setToolTip("After the GoTo, solve one frame to see where the scope really points, "
                               "sync the mount and go again. Needs a solver program and star data "
                               "that you install (the simulator solves on its own).")
        self.solver.currentTextChanged.connect(self._solver_changed)
        self.btn_solver = QPushButton("Set up...")
        self.btn_solver.clicked.connect(self.setup_solver)
        self.lbl_solver = QLabel()
        self.lbl_solver.setObjectName("muted")
        self.lbl_solver.setWordWrap(True)
        ps.addWidget(QLabel("Plate solve first"))
        ps.addWidget(self.solver)
        ps.addWidget(self.btn_solver)
        ps.addWidget(self.lbl_solver, 1)
        v.addLayout(ps)
        self._solver_changed()

        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        b = QHBoxLayout()
        self.btn_go = QPushButton("Go and search")
        self.btn_go.setDefault(True)
        self.btn_go.setToolTip("Slew to the star, then spiral search until it is in the frame")
        self.btn_go.clicked.connect(lambda: self.go(search=True))
        self.btn_goto = QPushButton("Go to only")
        self.btn_goto.setToolTip("Slew to the star without searching")
        self.btn_goto.clicked.connect(lambda: self.go(search=False))
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self.stop)
        self.btn_centre = QPushButton("Centre it")
        self.btn_centre.setToolTip("Calibrate the mount if needed, then move the star to the frame centre")
        self.btn_centre.clicked.connect(win.centre_star)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.clicked.connect(self.refresh_list)
        for w in (self.btn_refresh, self.btn_goto, self.btn_go, self.btn_stop, self.btn_centre):
            b.addWidget(w)
        v.addLayout(b)
        self.resize(640, 560)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(500)
        self._last_list = 0.0
        self.refresh_list()

    # --- data -----------------------------------------------------------
    def _save(self) -> None:
        s = self.win.settings
        s.site_lat, s.site_lon = self.lat.value(), self.lon.value()
        s.finder_min_alt = self.min_alt.value()
        s.finder_mag_min, s.finder_mag_max = self.mag_min.value(), self.mag_max.value()
        s.finder_doubles = self.chk_doubles.isChecked()
        s.finder_rings = self.rings.value()
        s.plate_solver = self.solver.currentText()

    def _solver_changed(self, *_):
        self.win.settings.plate_solver = self.solver.currentText()
        self.btn_solver.setEnabled(self.solver.currentText() != "Off")
        self.lbl_solver.setText(self.win.solver_status())

    def setup_solver(self) -> None:
        from .dialogs import SolverDialog
        SolverDialog(self.win, self).exec()
        self._solver_changed()

    def site_from_mount(self) -> None:
        m = self.win.mount
        if m is None:
            self.status.setText("Connect the mount first (Mount card), or type the location.")
            return
        try:
            site = m.site()
        except Exception as e:  # noqa: BLE001
            site = None
            self.win.log(f"Mount: {e}")
        if not site:
            self.status.setText("The mount did not report its location: type it in.")
            return
        self.lat.setValue(site[0])
        self.lon.setValue(site[1])
        self.status.setText("Location read from the mount.")

    def _scope_position(self) -> tuple[float, float] | None:
        m = self.win.mount
        if m is None:
            return None
        try:
            pos = m.position()
        except Exception:  # noqa: BLE001
            return None
        if pos and m.equinox == "j2000":
            pos = astro.precess(pos[0], pos[1], astro.julian_date(datetime.now(timezone.utc)))
        return pos

    def refresh_list(self) -> None:
        self._save()
        self._last_list = time.monotonic()
        if self.lat.value() == 0 and self.lon.value() == 0:
            self.table.setRowCount(0)
            self.status.setText("Set your location (or press From mount) to list the stars above you.")
            return
        sel = self.selected()
        self.candidates = astro.suggest(
            self.lat.value(), self.lon.value(), min_alt=self.min_alt.value(),
            mag_range=(self.mag_min.value(), self.mag_max.value()),
            near=self._scope_position(), include_doubles=self.chk_doubles.isChecked(), limit=25)
        self.table.setRowCount(len(self.candidates))
        for r, c in enumerate(self.candidates):
            dist = f"{c.distance_deg:.0f}°" if c.distance_deg is not None else ""
            cells = [c.star.label + (" (double)" if c.star.double else ""), f"{c.star.vmag:.1f}",
                     f"{c.alt:.0f}°", _compass(c.az), c.side, dist]
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if col:
                    it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, col, it)
        row = 0
        if sel is not None:
            row = next((i for i, c in enumerate(self.candidates) if c.star.hr == sel.star.hr), 0)
        if self.candidates:
            self.table.selectRow(row)
        if not self.candidates:
            self.status.setText("No star matches: lower the minimum altitude or widen the magnitude range.")

    def selected(self) -> astro.Candidate | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows or rows[0].row() >= len(self.candidates):
            return None
        return self.candidates[rows[0].row()]

    # --- actions --------------------------------------------------------
    def go(self, search: bool) -> None:
        self._save()
        c = self.selected()
        if c is None:
            self.status.setText("Choose a star in the list first.")
            return
        if self.win.mount is None:
            self.status.setText("Connect a GoTo mount first (Mount card).")
            return
        try:
            if not self.win.mount.can_goto():
                self.status.setText("This mount driver cannot slew to coordinates. Point the scope at "
                                    f"{c.star.label} by hand, then use the N/E/S/W buttons.")
                return
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"Mount: {e}")
            return
        if self.win.mount.equinox == "j2000":
            ra, dec = c.star.j2000_epoch_now(astro.julian_date(datetime.now(timezone.utc)))
        else:
            ra, dec = c.ra_deg, c.dec_deg
        self.win.start_find(c.star.label, ra, dec, search, self.rings.value())

    def stop(self) -> None:
        self.win.finder.stop()

    def tick(self) -> None:
        f = self.win.finder
        fov = self.win.field_of_view_deg()
        self.lbl_fov.setText(f"Field {fov[0] * 60:.1f}′ × {fov[1] * 60:.1f}′ (Optics and camera)")
        if f.state != FinderState.IDLE:
            self.status.setText(f.progress)
            tone = {FinderState.FOUND: "good", FinderState.FAILED: "bad"}.get(f.state, "")
            from . import theme
            theme.set_tone(self.status, tone)
        self.btn_stop.setEnabled(f.active)
        self.btn_go.setEnabled(not f.active)
        self.btn_goto.setEnabled(not f.active)
        self.btn_centre.setEnabled(not f.active and self.win.last is not None and self.win.last.star is not None)
        if time.monotonic() - self._last_list > 30 and not f.active:
            self.refresh_list()

    def closeEvent(self, e) -> None:  # noqa: N802
        self._save()
        super().closeEvent(e)
