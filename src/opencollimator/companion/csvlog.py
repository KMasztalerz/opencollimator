"""CSV log of measurements, for spreadsheets or comparing sessions."""
from __future__ import annotations

import csv
import datetime as _dt
import math
from pathlib import Path

FIELDS = ["time", "frame", "star_x", "star_y", "defocused", "delta_r_px", "offset_x_px", "offset_y_px",
          "score", "circularity", "fwhm_arcsec", "stability_pct", "notes"]


def _v(x, spec=".3f"):
    if x is None:
        return ""
    if isinstance(x, float) and not math.isfinite(x):
        return ""
    return format(x, spec) if isinstance(x, float) else x


class CsvLogger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        new = not self.path.exists()
        self._f = open(self.path, "a", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        if new:
            self._w.writerow(FIELDS)

    def write(self, m) -> None:
        d = m.donut
        self._w.writerow([
            _dt.datetime.now().isoformat(timespec="milliseconds"), m.frame_index,
            _v(m.star.x if m.star else None), _v(m.star.y if m.star else None), int(m.defocused),
            _v(m.delta_r), _v(m.offset_x), _v(m.offset_y), _v(m.centring_score),
            _v(d.circularity if d is not None else None), _v(m.fwhm_arcsec), _v(m.stability_pct),
            "; ".join(m.notes),
        ])

    def close(self) -> None:
        self._f.close()
