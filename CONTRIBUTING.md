# Contributing

Contributions are welcome: bug reports, test videos of real stars, new drivers, translations,
documentation and code.

## Setup

```bash
git clone https://github.com/KMasztalerz/opencollimator
cd opencollimator
pip install -e ".[all,dev]"
pytest
ruff check src tests
```

The tests need no hardware: they use the synthetic telescope in `src/opencollimator/simulation.py`
and fake servers for Alpaca, INDI, LX200 and OCMP.

## Layout

```
src/opencollimator/
  analysis/      star finding, ring and PSF measurements, stacking, histogram, smoothing
  control/       mount recentring, motorised collimation loop, mount thread proxy
  drivers/
    camera/      simulator, video files, SER, ASCOM, Alpaca, ZWO, webcam, watch folder
    mount/       simulator, ASCOM, Alpaca, INDI, LX200/OnStep
    collimator/  motor drivers, safety layer, plug-in registry
  companion/     local JSON API, CSV log
  ui/            Qt interface
firmware/        OCMP reference firmware for Arduino-compatible boards
docs/            user and developer documentation
```

## Adding a driver
Subclass the base class in `drivers/camera/base.py`, `drivers/mount/base.py` or
`drivers/collimator/base.py`. Drivers that need a vendor SDK should import it lazily, so the app
still starts without it. Add a test with a fake device where possible.

## Real-sky data
Short SER clips of defocused and focused stars (with your telescope type, focal length, camera and
pixel size) are very useful for testing. Please open an issue to share them.

## Code of conduct
Be kind and constructive. This is a hobby project by and for amateur astronomers.

By contributing you agree that your contribution is licensed under the GPL-3.0-or-later.
