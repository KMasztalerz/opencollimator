"""Optical setup and persistent settings."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

TELESCOPE_TYPES = [
    "Newtonian",
    "Schmidt-Cassegrain (SCT)",
    "Maksutov-Cassegrain",
    "Ritchey-Chrétien (RC)",
    "Dall-Kirkham",
    "Prime focus",
    "Refractor",
]


@dataclass
class Optics:
    telescope_type: str = "Newtonian"
    aperture_mm: float = 200.0
    native_focal_mm: float = 1000.0
    barlow: float = 1.0
    pixel_um: float = 2.9
    binning: int = 1
    central_obstruction_pct: float = 25.0
    nominal: bool = True  # True until the plate scale is measured on the sky

    @property
    def total_focal_mm(self) -> float:
        return self.native_focal_mm * self.barlow

    @property
    def arcsec_per_px(self) -> float:
        return 206.265 * self.pixel_um * self.binning / max(self.total_focal_mm, 1e-6)

    @property
    def focal_ratio(self) -> float:
        return self.total_focal_mm / max(self.aperture_mm, 1e-6)

    @property
    def airy_diameter_arcsec(self) -> float:
        """First dark ring diameter at 550 nm."""
        return 2 * 1.22 * 550e-9 / (self.aperture_mm / 1000) * 206265

    def summary(self) -> str:
        how = "estimated" if self.nominal else "measured on the sky"
        return (f"{self.aperture_mm:.0f} mm f/{self.focal_ratio:.1f} {self.telescope_type} · "
                f"{self.pixel_um:g} µm pixels → {self.arcsec_per_px:.2f}″ per pixel ({how})")


@dataclass
class Settings:
    optics: Optics = field(default_factory=Optics)
    exposure_ms: float = 10.0
    gain: int = 100
    offset: int = 0
    display_gain: float = 1.0  # brightens the picture only, the analysis sees raw data
    gamma: float = 1.0
    average_frames: int = 1
    star_sigma: float = 5.0  # detection threshold above the background noise
    ring_fraction: float = 0.30  # ring edge, as a fraction of the ring brightness
    min_star_px: float = 1.0  # half-brightness radius below which an object is not a star (hot pixels)
    hot_pixel_filter: bool = True
    # simulator star model: True = high quality (diffraction). A new name, so older settings files that
    # stored "simple" after an automatic fallback start in high quality again.
    sim_hq: bool = True
    sim_slow_prompt: bool = True  # ask before switching to simple optics when high quality is below 24 fps
    sim_turbulence: bool = False  # high quality: live turbulent phase screen (speckle) instead of steady air
    sim_stars: bool = True  # practice telescope: faint background stars around the target
    sim_stars_online: bool = True  # take them from Gaia DR3 (CDS VizieR, cached); random field when offline
    sim_mount: bool = True  # practice telescope: connect a simulated mount with drift and periodic error
    sim_autocentre: bool = True  # practice telescope: keep the star centred with the simulated mount
    stack_frames: int = 50  # running average length of the live stack
    main_view_stacked: bool = False  # main star view shows the stack instead of the live frame
    focus_hint: bool = True  # show "defocus more / less" under the star view
    # shadow offset (% of ring radius) that counts as collimated. Real well-collimated scopes measure 3-4 %
    # (seeing, tube currents, camera tilt), so the old 2 % default was never reached
    collimated_pct: float = 5.0
    auto_exposure: bool = False
    half_life_s: float = 2.0
    pulse_ms: int = 50
    hold_rate: float = 8.0  # sidereal multiples while a direction button is held
    ring_enhance: bool = False
    direction_arrow: bool = True
    stretch_mode: str = "linear"
    last_camera: str = ""
    last_mount: str = "ASCOM" if os.name == "nt" else "INDI"
    ascom_camera_id: str = ""
    ascom_mount_id: str = ""
    alpaca_address: str = "127.0.0.1:11111"
    lx200_port: str = ""
    indi_address: str = "localhost:7624"
    recenter_tolerance_px: float = 8.0
    site_lat: float | None = None  # observing site, for Find a star (east longitude positive)
    site_lon: float | None = None
    finder_min_alt: float = 45.0
    finder_mag_min: float = 0.5
    finder_mag_max: float = 3.5
    finder_doubles: bool = False
    finder_rings: int = 3
    plate_solver: str = "Off"  # "Off", "Skyshot" or "ASTAP": solve after a GoTo, sync, GoTo again
    solver_program: str = ""  # path to the solver program; empty = look in the usual places
    solver_data: str = ""  # star index / database folder; empty = the solver's default
    phd2: bool = False  # work with PHD2: pause its guiding while OpenCollimator moves the mount
    phd2_host: str = "127.0.0.1"
    phd2_instance: int = 1
    calibration: dict | None = None
    language: str = "en"
    theme: str = "Navy"
    accent: str = ""  # empty = the theme's own accent colour
    settings_version: int = 3  # 1 = files saved before the 5 % default (no field in the file)
    #                           2 = before the smaller star size limit

    @staticmethod
    def path() -> Path:
        base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return Path(base) / "OpenCollimator" / "settings.json"

    @classmethod
    def load(cls) -> Settings:
        p = cls.path()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        optics = Optics(**{k: v for k, v in data.pop("optics", {}).items() if k in Optics.__dataclass_fields__})
        version = data.pop("settings_version", 1)
        s = cls(optics=optics, **{k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "optics"})
        if version < 2 and s.collimated_pct == 2.0:
            s.collimated_pct = 5.0  # the old default, never chosen by the user: move to the new one
        if version < 3 and s.min_star_px == 1.5:
            s.min_star_px = 1.0  # 1.5 px hid sharp stars on big pixels; hot pixels are now told apart by shape
        return s

    def save(self) -> None:
        p = self.path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
