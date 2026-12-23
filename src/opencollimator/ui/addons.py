"""Driver setup: a consent prompt for one driver, and Menu > Drivers listing all of them."""
from __future__ import annotations

import webbrowser
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout)

from ..addons import Component, all_components
from ..addons.download import probe_size
from . import theme


class _Worker(QThread):
    progress = Signal(int, int)
    done = Signal(bool, str)
    line = Signal(str)

    def __init__(self, comp: Component, parent=None):
        super().__init__(parent)
        self.comp = comp
        self.cancel = False

    def run(self) -> None:
        try:
            msg = self.comp.install(lambda n, t: self.progress.emit(n, t), lambda: self.cancel, self.line.emit)
            self.done.emit(True, msg)
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, str(e))


class _SizeProbe(QThread):
    found = Signal(str)

    def __init__(self, comp: Component, parent=None):
        super().__init__(parent)
        self.comp = comp

    def run(self) -> None:
        try:
            url = self.comp.download_url()
            n = probe_size(url, self.comp.hosts) if url else None
            self.found.emit(f"{n / 1e6:.1f} MB" if n else "size not given by the server")
        except Exception:  # noqa: BLE001
            self.found.emit("could not reach the download site")


class AddonDialog(QDialog):
    """Explains one missing driver and installs it only after the user agrees."""

    def __init__(self, comp: Component, reason: str = "", log=print, parent=None):
        super().__init__(parent)
        self.comp, self.log = comp, log
        self.installed = False
        self.setWindowTitle(comp.name)
        self.setMinimumWidth(480)
        v = QVBoxLayout(self)
        title = QLabel(f"<b>{comp.name}</b>" + (" is needed" if reason else ""))
        title.setStyleSheet("font-size: 17px")
        v.addWidget(title)
        if reason:
            r = QLabel(reason)
            r.setWordWrap(True)
            v.addWidget(r)
        p = QLabel(comp.purpose)
        p.setWordWrap(True)
        v.addWidget(p)

        g = QGridLayout()
        g.setHorizontalSpacing(12)
        rows = [("From", comp.publisher or "-")]
        if comp.kind in ("download", "installer"):
            rows.append(("Download", "checking size..."))
        if comp.licence:
            rows.append(("Licence", f'<a href="{comp.licence_url}">{comp.licence}</a>' if comp.licence_url
                         else comp.licence))
        self.value_labels = {}
        for i, (k, val) in enumerate(rows):
            kl = QLabel(k)
            kl.setObjectName("muted")
            vl = QLabel(val)
            vl.setOpenExternalLinks(True)
            vl.setWordWrap(True)
            g.addWidget(kl, i, 0)
            g.addWidget(vl, i, 1)
            self.value_labels[k] = vl
        v.addLayout(g)
        for n in comp.notes:
            nl = QLabel("• " + n)
            nl.setObjectName("muted")
            nl.setWordWrap(True)
            v.addWidget(nl)
        if comp.kind in ("manual", "file"):
            for i, s in enumerate(comp.manual_steps, 1):
                sl = QLabel(f"{i}. {s}")
                sl.setWordWrap(True)
                v.addWidget(sl)

        self.chk = QCheckBox("I accept the licence above" if comp.licence else "Go ahead")
        self.chk.setVisible(comp.kind in ("download", "installer"))
        v.addWidget(self.chk)
        self.bar = QProgressBar()
        self.bar.hide()
        v.addWidget(self.bar)
        self.lbl_result = QLabel("")
        self.lbl_result.setWordWrap(True)
        v.addWidget(self.lbl_result)

        h = QHBoxLayout()
        self.btn_go = QPushButton({"download": "Download and install", "installer": "Download and run installer",
                                   "system": "Set up", "manual": "Open website",
                                   "file": f"Open {comp.publisher or 'vendor'} website"}[comp.kind])
        self.btn_go.setDefault(True)
        self.btn_self = QPushButton("I'll install it myself")
        self.btn_close = QPushButton("Not now")
        h.addWidget(self.btn_go)
        h.addWidget(self.btn_self)
        h.addStretch(1)
        h.addWidget(self.btn_close)
        v.addLayout(h)
        self.btn_self.setVisible(comp.kind != "manual")
        if comp.kind == "file":
            self.btn_self.setText("Choose downloaded file...")
            self._watch_downloads()
        self.btn_go.setEnabled(comp.kind not in ("download", "installer"))
        self.chk.toggled.connect(self.btn_go.setEnabled)
        self.btn_go.clicked.connect(self._go)
        self.btn_self.clicked.connect(self._myself)
        self.btn_close.clicked.connect(self._close)
        self.worker: _Worker | None = None
        if comp.kind in ("download", "installer"):
            self.probe = _SizeProbe(comp, self)
            self.probe.found.connect(lambda t: self.value_labels["Download"].setText(
                f"{t}, from {comp.hosts[0] if comp.hosts else 'the vendor'}"))
            self.probe.start()

    def _watch_downloads(self) -> None:
        """For drivers the user downloads: pick the file up from Downloads as soon as it is complete."""
        from PySide6.QtCore import QTimer

        self._seen: tuple | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self._check_downloads)
        self.timer.start()
        self.lbl_result.setText("Watching your Downloads folder for the file...")
        theme.set_tone(self.lbl_result, "")
        self._check_downloads()

    def _check_downloads(self) -> None:
        if self.installed:
            self.timer.stop()
            return
        p = self.comp.downloaded()
        if p is None:
            return
        try:
            st = p.stat()
        except OSError:
            return
        key = (str(p), st.st_size, st.st_mtime)
        if key != self._seen:  # still growing: wait until the size holds still for one check
            self._seen = key
            return
        self.timer.stop()
        self.log(f"{self.comp.name}: found {p.name} in Downloads")
        try:
            self._done(True, self.comp.use_existing(p))
        except Exception as e:  # noqa: BLE001
            self._done(False, f"{p.name}: {e}")

    def _go(self) -> None:
        c = self.comp
        if c.kind in ("manual", "file"):
            webbrowser.open(c.homepage)
            return
        self.btn_go.setEnabled(False)
        self.chk.setEnabled(False)
        self.bar.show()
        self.bar.setRange(0, 0)
        self.btn_close.setText("Cancel")
        self.worker = _Worker(c, self)
        self.worker.progress.connect(self._progress)
        self.worker.line.connect(self.log)
        self.worker.done.connect(self._done)
        self.worker.start()

    def _progress(self, n: int, total: int) -> None:
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * n / total))
        self.bar.setFormat(f"{n / 1e6:.1f} MB")

    def _done(self, ok: bool, msg: str) -> None:
        self.bar.hide()
        self.btn_close.setText("Close")
        self.lbl_result.setText(msg)
        theme.set_tone(self.lbl_result, "good" if ok else "bad")
        self.log(f"{self.comp.name}: {msg}")
        self.installed = ok
        if not ok:
            self.btn_go.setEnabled(True)
            self.chk.setEnabled(True)

    def _myself(self) -> None:
        c = self.comp
        if c.kind == "file":
            path, _ = QFileDialog.getOpenFileName(self, f"Choose the {c.name} file", str(Path.home() / "Downloads"),
                                                  "SDK zip or library (*.zip *.dll *.dylib *.so *.so.*);;All files (*)")
            if path:
                try:
                    self._done(True, c.use_existing(Path(path)))
                except Exception as e:  # noqa: BLE001
                    self._done(False, str(e))
            return
        webbrowser.open(c.homepage)
        if not c.accepts_file:
            steps = "\n".join(f"{i}. {s}" for i, s in enumerate(c.manual_steps, 1))
            self.lbl_result.setText(steps or "Install it from the website, then restart OpenCollimator.")
            return
        r = QMessageBox.question(self, c.name, "The website is open. When you have the file, choose it here "
                                 "(the downloaded zip or the library itself).\n\nChoose it now?")
        if r != QMessageBox.Yes:
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Choose the {c.name} file")
        if not path:
            return
        try:
            self._done(True, c.use_existing(Path(path)))
        except Exception as e:  # noqa: BLE001
            self._done(False, str(e))

    def _close(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel = True
            self.worker.wait(5000)
        self.accept() if self.installed else self.reject()

    def closeEvent(self, e) -> None:  # noqa: N802
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel = True
            self.worker.wait(5000)
        super().closeEvent(e)


class DriversDialog(QDialog):
    """Menu > Drivers: what is installed, and a button for what is not."""

    def __init__(self, log=print, parent=None):
        super().__init__(parent)
        self.log = log
        self.changed = False
        self.setWindowTitle("Drivers")
        self.setMinimumWidth(560)
        self.v = QVBoxLayout(self)
        intro = QLabel("Optional drivers for your equipment. Alpaca, LX200/OnStep, webcams, the watch folder "
                       "and the simulator need nothing extra.")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        self.v.addWidget(intro)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.v.addLayout(self.grid)
        h = QHBoxLayout()
        h.addStretch(1)
        b = QPushButton("Close")
        b.clicked.connect(self.accept)
        h.addWidget(b)
        self.v.addLayout(h)
        self.refresh()

    def refresh(self) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for i, c in enumerate(all_components()):
            st = c.status()
            name = QLabel(f"<b>{c.name}</b><br><span>{c.purpose}</span>")
            name.setWordWrap(True)
            state = QLabel("Installed" if st.installed else "Not installed")
            state.setToolTip(st.detail)
            theme.set_tone(state, "good" if st.installed else "")
            btn = QPushButton("Details" if st.installed else ("How to" if c.kind == "manual" else "Set up..."))
            btn.clicked.connect(lambda _=False, c=c: self.open(c))
            self.grid.addWidget(name, i, 0)
            self.grid.addWidget(state, i, 1)
            self.grid.addWidget(btn, i, 2)
        self.grid.setColumnStretch(0, 1)

    def open(self, c: Component) -> None:
        d = AddonDialog(c, log=self.log, parent=self)
        if d.exec():
            self.changed = True
        self.refresh()


def ensure(cid: str, reason: str, parent=None, log=print) -> bool:
    """True when the component is present, otherwise ask the user (returns True if they installed it)."""
    from ..addons import get

    c = get(cid)
    if not c.supported() or c.status().installed:
        return True
    return bool(AddonDialog(c, reason, log, parent).exec())
