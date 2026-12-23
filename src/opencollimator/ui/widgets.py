"""Custom widgets: image views with overlays, histogram, section headers."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import theme


def section(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("section")
    return lab


def panel() -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    return f


def gray_qimage(img8: np.ndarray) -> QImage:
    a = np.ascontiguousarray(img8)
    h, w = a.shape
    if theme.RED_ONLY:  # night mode: no green or blue light at all
        rgb = np.zeros((h, w, 3), np.uint8)
        rgb[:, :, 0] = a
        q = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
    else:
        q = QImage(a.data, w, h, w, QImage.Format_Grayscale8)
    return q.copy()  # detach from the numpy buffer


class ImageView(QWidget):
    """Displays an 8-bit image scaled to fit, with collimation overlays.

    Overlay data is given in image pixel coordinates.
    """

    clicked = Signal(float, float)  # image coordinates

    def __init__(self, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 160)
        self._img: QImage | None = None
        self._size = (1, 1)
        self.placeholder = placeholder
        self.badge = ""
        self.outer = None  # (x, y, r)
        self.inner = None
        self.reference = None  # ((x, y, r), (x, y, r)) from the stored ring outline
        self.arrow = None  # (x0, y0, angle_deg, length_px_in_image, label)
        self.goal = None  # (x, y, r, ok): where the shadow centre should go; green when reached
        self.banner = None  # (text, ok): big message at the top of the view
        self.crosshair = None  # (x, y)
        self.target = None  # (x, y)
        self.marker = None  # (x, y) small reticle on the star centre
        self.footer = ""
        self.setMouseTracking(True)

    def set_image(self, img8: np.ndarray | None) -> None:
        if img8 is None:
            self._img = None
        else:
            self._img = gray_qimage(img8)
            self._size = (img8.shape[1], img8.shape[0])
        self.update()

    def clear_overlays(self) -> None:
        self.outer = self.inner = self.arrow = self.crosshair = self.target = self.marker = None
        self.goal = self.banner = None

    def _geometry(self) -> tuple[float, float, float]:
        w, h = self._size
        s = min(self.width() / w, self.height() / h)
        ox = (self.width() - w * s) / 2
        oy = (self.height() - h * s) / 2
        return s, ox, oy

    def mousePressEvent(self, e):
        if self._img is None:
            return
        s, ox, oy = self._geometry()
        x = (e.position().x() - ox) / s
        y = (e.position().y() - oy) / s
        if 0 <= x < self._size[0] and 0 <= y < self._size[1]:
            self.clicked.emit(x, y)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        p.setRenderHint(QPainter.Antialiasing)
        if self._img is None:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, self.placeholder)
            self._draw_badge(p)
            return
        s, ox, oy = self._geometry()
        w, h = self._size
        p.setRenderHint(QPainter.SmoothPixmapTransform, s < 1)
        p.drawImage(QRectF(ox, oy, w * s, h * s), self._img)

        def pt(x, y):
            return QPointF(ox + x * s, oy + y * s)

        if self.reference:
            p.setPen(QPen(QColor(theme.MUTED), 1.2, Qt.DotLine))
            for c in self.reference:
                if c:
                    p.drawEllipse(pt(c[0], c[1]), c[2] * s, c[2] * s)
        if self.outer:
            col = QColor(theme.TEXT if theme.RED_ONLY else "#ece9e1")  # the star image is always dark
            col.setAlpha(190)
            p.setPen(QPen(col, 1.2))
            x, y, r = self.outer
            c, rr = pt(x, y), r * s
            p.drawEllipse(c, rr, rr)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):  # four short ticks across the ring
                p.drawLine(c + QPointF(dx * (rr - 5), dy * (rr - 5)), c + QPointF(dx * (rr + 5), dy * (rr + 5)))
        if self.inner:
            p.setPen(QPen(QColor(theme.ACCENT), 1.4))
            x, y, r = self.inner
            c = pt(x, y)
            p.drawEllipse(c, r * s, r * s)
            p.setBrush(QColor(theme.ACCENT))
            p.drawPolygon(QPolygonF([c + QPointF(0, -4), c + QPointF(4, 0), c + QPointF(0, 4), c + QPointF(-4, 0)]))
            p.setBrush(Qt.NoBrush)
            if self.outer:  # thin link from the ring centre to the shadow centre
                p.setPen(QPen(QColor(theme.ACCENT), 1, Qt.DashLine))
                p.drawLine(pt(self.outer[0], self.outer[1]), c)
        if self.crosshair:
            p.setPen(QPen(QColor(theme.MUTED), 1, Qt.DotLine))
            x, y = self.crosshair
            p.drawLine(pt(x, 0), pt(x, h))
            p.drawLine(pt(0, y), pt(w, y))
        if self.target:
            p.setPen(QPen(QColor(theme.GOOD), 1.2))
            x, y = self.target
            c = pt(x, y)
            p.drawEllipse(c, 9, 9)
            p.drawLine(c + QPointF(-14, 0), c + QPointF(-5, 0))
            p.drawLine(c + QPointF(14, 0), c + QPointF(5, 0))
        if self.marker:
            c = pt(*self.marker)
            p.setPen(QPen(QColor(theme.ACCENT), 1.3))
            p.drawEllipse(c, 4, 4)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                p.drawLine(c + QPointF(dx * 6, dy * 6), c + QPointF(dx * 10, dy * 10))
        if self.goal:
            x, y, r, ok = self.goal
            col = QColor(theme.GOOD if ok else theme.TEXT)
            pen = QPen(col, 2.0 if ok else 1.2, Qt.SolidLine if ok else Qt.DashLine)
            p.setPen(pen)
            rr = max(r * s, 8.0)
            p.drawEllipse(pt(x, y), rr, rr)
        if self.arrow:
            self._draw_arrow(p, pt, s)
        if self.banner:
            self._draw_banner(p)
        self._draw_badge(p)
        if self.footer:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect().adjusted(6, 0, -6, -4), Qt.AlignLeft | Qt.AlignBottom, self.footer)

    def _draw_badge(self, p: QPainter) -> None:
        if not self.badge:
            return
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.85))
        else:
            f.setPixelSize(max(9, round(f.pixelSize() * 0.85)))
        p.setFont(f)
        r = QRectF(p.fontMetrics().boundingRect(self.badge).adjusted(-10, -4, 10, 4))
        r.moveBottomRight(QPointF(self.width() - 10, self.height() - 10))
        bg = QColor(theme.PANEL)
        bg.setAlpha(210)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor(theme.MUTED))
        p.drawText(r, Qt.AlignCenter, self.badge)

    def _draw_banner(self, p: QPainter) -> None:
        text, ok = self.banner
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * 1.25)
        else:  # the style sheet gave a pixel size
            f.setPixelSize(max(8, round(f.pixelSize() * 1.25)))
        f.setBold(True)
        p.setFont(f)
        r = QRectF(p.fontMetrics().boundingRect(text).adjusted(-16, -7, 16, 7))
        r.moveCenter(QPointF(self.width() / 2, r.height() / 2 + 12))
        p.setBrush(QColor(theme.PANEL))
        p.setPen(QPen(QColor(theme.GOOD if ok else theme.WARN), 1.5))
        p.drawRoundedRect(r, 8, 8)
        p.setBrush(Qt.NoBrush)
        p.drawText(r, Qt.AlignCenter, text)
        p.setFont(self.font())

    def _draw_arrow(self, p: QPainter, pt, s: float) -> None:
        x0, y0, ang, length, label = self.arrow
        a = math.radians(ang)
        start = pt(x0, y0)
        L = min(length * s, min(self.width(), self.height()) * 0.35)  # shrinks as the goal gets closer
        if L < 4:
            return
        u = QPointF(math.cos(a), math.sin(a))
        n = QPointF(-u.y(), u.x())
        end = start + u * L
        col = QColor(theme.GOOD)
        shaft = QColor(col)
        shaft.setAlpha(140)
        p.setPen(QPen(shaft, 1.5, Qt.DashLine))
        p.drawLine(start, end)
        pen = QPen(col, 2.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        size = min(7.0, L * 0.25)
        for frac in (0.45, 0.72, 1.0):  # chevrons along the way, the last one at the goal
            tip = start + u * (L * frac)
            p.drawPolyline(QPolygonF([tip - u * size + n * size, tip, tip - u * size - n * size]))
        if label:
            p.drawText(end + QPointF(6, -6), label)


class HistogramWidget(QWidget):
    """Levels control: brightness distribution as bars, with draggable black and white handles.

    The bars use a fourth-root scale so faint tails stay visible. Everything outside the
    chosen black..white range is dimmed, and the display curve (linear or soft) is drawn
    over the range so the effect of the stretch can be seen.
    """

    levels_changed = Signal(float, float)
    BARS = 64

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(110)
        self.counts: np.ndarray | None = None
        self.max_adu = 255.0
        self.black = 0.0
        self.white = 255.0
        self.median = None
        self.curve = "asinh"  # display mapping drawn over the range: linear | asinh
        self._drag = None

    def set_data(self, counts: np.ndarray, max_adu: float, median: float | None = None) -> None:
        self.counts = counts
        self.max_adu = max_adu
        self.median = median
        self.update()

    def set_levels(self, black: float, white: float) -> None:
        self.black, self.white = black, white
        self.update()

    def set_curve(self, mode: str) -> None:
        self.curve = mode
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(10, 6, self.width() - 20, self.height() - 30)

    def _x(self, v: float) -> float:
        r = self._plot_rect()
        return r.left() + r.width() * v / max(self.max_adu, 1)

    def _v(self, x: float) -> float:
        r = self._plot_rect()
        return float(np.clip((x - r.left()) / r.width(), 0, 1) * self.max_adu)

    def mousePressEvent(self, e):
        x = e.position().x()
        self._drag = "black" if abs(x - self._x(self.black)) < abs(x - self._x(self.white)) else "white"
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        if not self._drag:
            return
        v = self._v(e.position().x())
        if self._drag == "black":
            self.black = min(v, self.white - 1)
        else:
            self.white = max(v, self.black + 1)
        self.levels_changed.emit(self.black, self.white)
        self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.update()

    def _bars(self) -> np.ndarray | None:
        if self.counts is None or self.counts.sum() <= 0:
            return None
        c = np.asarray(self.counts, dtype=float)
        n = self.BARS
        edges = np.linspace(0, len(c), n + 1).astype(int)
        b = np.array([c[edges[i]:max(edges[i + 1], edges[i] + 1)].sum() for i in range(n)])
        b = b ** 0.25  # fourth root: the background peak does not flatten the star tail
        return b / max(b.max(), 1e-9)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._plot_rect()
        p.fillRect(self.rect(), QColor(theme.PANEL))
        xb, xw = self._x(self.black), self._x(self.white)
        bars = self._bars()
        if bars is not None:
            n = len(bars)
            bw = r.width() / n
            fill = QColor(theme.TEXT)
            fill.setAlpha(150)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            for i, v in enumerate(bars):
                if v <= 0:
                    continue
                h = max(1.5, v * r.height())
                p.drawRoundedRect(QRectF(r.left() + i * bw + 0.5, r.bottom() - h, max(bw - 1.0, 1.0), h), 1.5, 1.5)
        # dim what lies outside the chosen range
        shade = QColor(theme.PANEL)
        shade.setAlpha(170)
        p.setPen(Qt.NoPen)
        p.setBrush(shade)
        p.drawRect(QRectF(r.left() - 2, r.top() - 2, max(xb - r.left() + 2, 0), r.height() + 2))
        p.drawRect(QRectF(xw, r.top() - 2, max(r.right() + 2 - xw, 0), r.height() + 2))
        # display curve across the range
        if xw - xb > 2:
            pen = QPen(QColor(theme.ACCENT), 1.5)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(xb, r.bottom()))
            for k in range(1, 41):
                t = k / 40
                y = math.asinh(t * 10.0) / math.asinh(10.0) if self.curve == "asinh" else t
                path.lineTo(QPointF(xb + (xw - xb) * t, r.bottom() - y * r.height()))
            p.drawPath(path)
        # baseline, median dot
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(QPointF(r.left(), r.bottom() + 0.5), QPointF(r.right(), r.bottom() + 0.5))
        if self.median is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.WARN))
            p.drawEllipse(QPointF(self._x(self.median), r.bottom() + 0.5), 2.5, 2.5)
        # pill handles under the baseline
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(max(7.0, f.pointSizeF() * 0.8))
        else:
            f.setPixelSize(max(9, round(f.pixelSize() * 0.8)))
        p.setFont(f)
        for name, x in (("black", xb), ("white", xw)):
            hr = QRectF(x - 5, r.bottom() + 4, 10, 14)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.ACCENT))
            p.drawRoundedRect(hr, 4, 4)
            if self._drag == name:
                v = self.black if name == "black" else self.white
                p.setPen(QColor(theme.TEXT))
                p.drawText(QRectF(x - 40, r.top(), 80, 14), Qt.AlignCenter, f"{v:.0f}")
        p.setBrush(Qt.NoBrush)


class HeadroomBar(QWidget):
    """Thin bar showing how close the star peak is to the camera's full scale."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self.frac = 0.0

    def set_fraction(self, frac: float) -> None:
        self.frac = float(np.clip(frac, 0.0, 1.0))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.FIELD))
        p.drawRoundedRect(r, 3, 3)
        col = theme.GOOD if self.frac < 0.8 else theme.WARN if self.frac < 0.95 else theme.BAD
        p.setBrush(QColor(col))
        p.drawRoundedRect(QRectF(r.left(), r.top(), max(r.width() * self.frac, r.height()), r.height()), 3, 3)


class EnlargedView(QWidget):
    """Floating window that mirrors an ImageView at a larger size."""

    def __init__(self, title: str, source: ImageView):
        super().__init__(None, Qt.Window)
        self.setWindowTitle(title)
        self.view = ImageView()
        self.source = source
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view)
        self.resize(720, 720)

    def sync(self) -> None:
        v, s = self.view, self.source
        v._img, v._size = s._img, s._size
        for k in ("outer", "inner", "reference", "arrow", "crosshair", "target", "marker", "badge", "footer"):
            setattr(v, k, getattr(s, k))
        v.update()


class SliderRow(QWidget):
    """Label + slider + number box, the way capture programs lay out camera controls.

    ``log=True`` spaces the slider logarithmically (exposure covers 0.05 ms to seconds).
    """

    value_changed = Signal(float)

    def __init__(self, label: str, lo: float, hi: float, value: float, decimals: int = 0,
                 suffix: str = "", log: bool = False, tip: str = "", parent=None):
        from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QSlider

        super().__init__(parent)
        self.setObjectName("plain")
        self.lo, self.hi, self.log = lo, hi, log
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(1)
        self.label = QLabel(label)
        self.box = QDoubleSpinBox()
        self.box.setDecimals(decimals)
        self.box.setRange(lo, hi)
        self.box.setSuffix(suffix)
        self.box.setKeyboardTracking(False)
        self.box.setMinimumWidth(96)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        g.addWidget(self.label, 0, 0)
        g.addWidget(self.box, 0, 1, Qt.AlignRight)
        g.addWidget(self.slider, 1, 0, 1, 2)
        if tip:
            self.setToolTip(tip)
        self._busy = False
        self.slider.valueChanged.connect(self._from_slider)
        self.box.valueChanged.connect(self._from_box)
        self.setValue(value)

    def _to_pos(self, v: float) -> int:
        v = min(max(v, self.lo), self.hi)
        if self.log:
            frac = (math.log(v) - math.log(self.lo)) / (math.log(self.hi) - math.log(self.lo))
        else:
            frac = (v - self.lo) / max(self.hi - self.lo, 1e-12)
        return int(round(frac * 1000))

    def _from_pos(self, p: int) -> float:
        frac = p / 1000.0
        if self.log:
            return math.exp(math.log(self.lo) + frac * (math.log(self.hi) - math.log(self.lo)))
        return self.lo + frac * (self.hi - self.lo)

    def _from_slider(self, p: int) -> None:
        if self._busy:
            return
        self._busy = True
        v = self._from_pos(p)
        if self.box.decimals() == 0:
            v = round(v)
        elif v > 10:
            v = round(v, 1)
        self.box.setValue(v)
        self._busy = False
        self.value_changed.emit(self.box.value())

    def _from_box(self, v: float) -> None:
        if self._busy:
            return
        self._busy = True
        self.slider.setValue(self._to_pos(v))
        self._busy = False
        self.value_changed.emit(v)

    def value(self) -> float:
        return self.box.value()

    def setValue(self, v: float) -> None:
        old = self.box.value()
        self._busy = True
        self.box.setValue(v)
        self.slider.setValue(self._to_pos(v))
        self._busy = False
        if self.box.value() != old:
            self.value_changed.emit(self.box.value())

    def setRange(self, lo: float, hi: float) -> None:
        self.lo, self.hi = lo, max(hi, lo + 1e-9)
        v = self.value()
        self.box.setRange(lo, self.hi)
        self.setValue(min(max(v, lo), self.hi))


class Collapsible(QFrame):
    """Card with a clickable title that folds its contents away."""

    def __init__(self, title: str, expanded: bool = True, parent=None):
        from PySide6.QtWidgets import QToolButton

        super().__init__(parent)
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(6)
        self.head = QToolButton()
        self.head.setObjectName("cardhead")
        self.head.setText(title)
        self.head.setCheckable(True)
        self.head.setChecked(expanded)
        self.head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.head.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.head.toggled.connect(self._toggle)
        lay.addWidget(self.head)
        self.body = QWidget()
        self.body.setObjectName("plain")
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(6)
        lay.addWidget(self.body)
        self.body.setVisible(expanded)

    def _toggle(self, on: bool) -> None:
        self.head.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)


class ElidedLabel(QLabel):
    """One-line label that shortens long text with … instead of widening the window.

    The full text stays available as the tooltip.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full = text
        # Preferred: takes the room the full text needs when there is some, shrinks (never grows the window)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.setMinimumWidth(20)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt name
        self._full = text
        self.setToolTip(text if len(text) > 40 else "")
        self.updateGeometry()
        self._elide()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(10, self.width()))
        QLabel.setText(self, shown)

    def sizeHint(self):  # noqa: N802
        h = super().sizeHint()
        h.setWidth(self.fontMetrics().horizontalAdvance(self._full) + 4)
        return h

    def minimumSizeHint(self):  # noqa: N802
        h = super().minimumSizeHint()
        h.setWidth(20)
        return h
