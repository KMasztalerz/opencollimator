<p align="center"><img src="docs/images/icon.png" width="96" alt="OpenCollimator icon"></p>

<h1 align="center">OpenCollimator</h1>

<p align="center"><b>Real-time star collimation for telescopes. Free and open source.</b><br>
Windows · macOS · Linux · GPL-3.0</p>

<p align="center">
<a href="../../releases/latest"><b>Download</b></a> ·
<a href="docs/USER_GUIDE.md">User guide</a> ·
<a href="https://kmasztalerz.github.io/opencollimator-website/">Website</a>
</p>

![OpenCollimator showing a collimated star](docs/images/main-collimated.png)

Point a camera at a bright star and defocus it. OpenCollimator measures how far the secondary
shadow is from the centre of the ring, draws an arrow showing which way to move it, and shows
**✓ Collimated** when you are within tolerance. Your mount can keep the star centred while you
turn the screws. In focus, it measures FWHM and shows a live stacked star.

> **How this was made.** OpenCollimator was built with Claude Opus 5.5 as a working proof of
> concept: it works, but it was not written by hand. Improvements and forks are welcome on GitHub.
>
> **Not yet tested on a telescope.** Tested so far: the built-in simulator, recorded star videos,
> and a ZWO ASI120MC on an Apple silicon Mac (camera only: connect, exposure, gain, offset, binning,
> RAW8/16, region of interest). An Altair Hypercam 178M is detected but does not deliver frames yet.
> If you try it with your hardware, please [open an issue](../../issues) and say what worked.

![Turning the screws in the practice simulator until the star is collimated](docs/images/demo.webp)

## Features

| | |
|---|---|
| **Star analysis** | Defocused ring: centre offset ΔR, circularity, score 0-100. In focus: FWHM in arcseconds, HFD, ellipticity. |
| **Guidance** | Arrow to the target, ring and shadow outlines, Reference overlay, Rings+ for faint rings. |
| **Live stack** | Rolling registered average of the star, to beat seeing. |
| **Camera controls** | Exposure, gain, offset, display gain, gamma, frame averaging, histogram with clipping warning. |
| **Response** | Fast, Normal or Calm smoothing, with a live stability figure. |
| **Find a star** | Built-in bright-star list. Slews a GoTo mount, searches in a spiral, centres the star. |
| **Auto-centre** | One-click mount calibration, then keeps the star in place while you adjust. |
| **Emergency stop** | One button or Esc stops the mount, motors and recentring. |
| **Driver setup** | *Menu → Drivers* downloads missing vendor drivers after you agree. No commands to type. |
| **Motorised collimation** *(experimental)* | Closed loop for focuser motors or [DIY Arduino boards](firmware/). Dry run, travel limits, return to start. |
| **Companion mode** *(off by default)* | Analyses images saved by NINA, SharpCap, FireCapture or Ekos. Local JSON API and CSV log. |
| **Recording** | SER video, FITS/PNG snapshots, replay of SER/AVI/MP4 files. |
| **Practice simulator** | Simulated telescope with three screws, seeing and a drifting mount. |
| **Themes** | Navy, red Night mode, Light. |

<p align="center"><img src="docs/images/main-night.png" width="49%" alt="Night mode"> <img src="docs/images/main-light.png" width="49%" alt="Light mode"></p>

## Supported equipment

| Type | Interfaces |
|---|---|
| Cameras | ZWO ASI and Altair (native), ASCOM (Windows), ASCOM Alpaca, webcams, SER/AVI/MP4 files, watch folder (FITS, TIFF, PNG, JPEG, SER) |
| Mounts | ASCOM (Windows), ASCOM Alpaca, INDI, LX200 serial or WiFi (OnStep, Meade and compatibles) |
| Collimation motors | ASCOM, Alpaca or INDI focusers (one per screw), OCMP serial/TCP boards, plug-ins |
| Telescopes | Newtonian, SCT, EdgeHD, Maksutov, RC, Dall-Kirkham, refractors (focused-star checks) |
| Systems | Windows 10/11 64-bit, macOS on Apple silicon, Linux x86-64. Intel Macs and Raspberry Pi via pip. |

Details per device: [docs/HARDWARE.md](docs/HARDWARE.md).

## Install

**App:** download the Windows, macOS or Linux build from [Releases](../../releases/latest).
The builds are not signed with paid certificates, so the first start shows a security prompt:
[docs/INSTALL.md](docs/INSTALL.md) shows how to get past it.

**Python 3.10 or newer:**

```bash
pip install "opencollimator @ git+https://github.com/KMasztalerz/opencollimator"
opencollimator              # start the app
opencollimator --simulator  # practise without a telescope
```

## Quick start

1. Cool the telescope. Centre a bright star high in the sky. Use a Barlow.
2. *Menu → Optics*: enter focal length, Barlow and pixel size.
3. Pick your camera, press **Start**, set exposure and gain so the star is not saturated.
4. Click the star. Defocus until you see a ring with a dark centre.
5. Turn a screw a little. A shorter arrow means keep going. Stop at **✓ Collimated**.
6. Optional: connect the mount and press **Auto-centre** so the star stays put.
7. Refocus and check **FWHM** and the stacked star.

## Documentation

* [User guide](docs/USER_GUIDE.md)
* [Installing the builds](docs/INSTALL.md)
* [Hardware and drivers](docs/HARDWARE.md)
* [First night with real hardware: a test checklist](docs/FIRST_NIGHT.md)
* [Working with other apps](docs/COMPANION.md)
* [Motorised collimation](docs/MOTORISED.md)
* [How the measurements work](docs/ALGORITHMS.md)
* [Changelog](CHANGELOG.md)
* [Contributing](CONTRIBUTING.md)

## Development

```bash
git clone https://github.com/KMasztalerz/opencollimator
cd opencollimator
pip install -e ".[all,dev]"
pytest                 # no hardware needed
ruff check src tests
```

## License

GNU General Public License v3.0 or later. See [LICENSE](LICENSE).

The bright-star list comes from the Yale Bright Star Catalogue, 5th revised edition (Hoffleit &
Warren 1991), NASA Astronomical Data Center and CDS (catalogue V/50).
