# Hardware and drivers

> **Status:** tested on real hardware so far (camera only, on a desk, not yet on a telescope):
>
> | Device | Computer | Result |
> |---|---|---|
> | ZWO ASI120MC (native ZWO driver) | macOS, Apple silicon, through a USB hub | Works: connect, exposure 1 ms to 1 s, gain, offset, 2x2 binning, RAW8/RAW16, region of interest. Full frames about 31 fps with full USB bandwidth and high-speed mode (now the default). |
> | Altair Hypercam 178M (native Altair driver) | macOS, Apple silicon, USB 2 through a hub | Detected and opened, but no frames arrive yet. Being worked on. |
>
> Everything else (ASCOM, Alpaca, INDI, LX200, motor focusers) has only been tested with the simulator
> and fake test servers. Please report your results in an issue: [docs/FIRST_NIGHT.md](FIRST_NIGHT.md) has a short test checklist,
> and **Menu > Save diagnostics** puts everything needed in one zip to attach.

## Drivers (no commands needed)

Open **Menu → Drivers** to see what is installed. When you pick a camera or mount whose driver is
missing, OpenCollimator asks first. It shows what the driver is, who publishes it, its size and licence.
Nothing downloads until you agree, and it only downloads from the vendor's own site (or, for Altair on
macOS and Linux, from the INDI project's published copy, checked against a known checksum).

| Driver | Needed for | What the app does |
|---|---|---|
| ZWO camera SDK | ZWO cameras, native fast mode | Downloads ZWO's SDK (MIT licence, about 115 MB for all platforms) from zwoastro.com. It keeps only the library for your computer, in your user folder, with ZWO's licence file. |
| ZWO USB driver | ZWO cameras on Windows | Downloads ZWO's installer and starts it. Windows asks for administrator permission. |
| Altair camera SDK | Altair cameras (Hypercam, GPCAM), native fast mode | macOS and Linux: downloads Altair's library (Creative Commons Attribution 3.0, Copyright Altair Astro Limited) from the INDI project's GitHub at a fixed version and checks its SHA-256 (about 9 MB on macOS). Windows: Altair asks for a free sign-in on altairastro.help, so you download *Altair Camera SDK* yourself; the app finds the zip in your Downloads folder by itself, or you choose it. |
| ZWO USB permissions | ZWO cameras on Linux | Adds ZWO's udev rule after one system password prompt. |
| ASCOM Platform | ASCOM cameras and mounts on Windows | Downloads the official installer from the ASCOM Initiative's GitHub releases and starts it. Install your camera or mount's own ASCOM driver from its maker afterwards. |
| INDI server | INDI mounts | Explains and links. It comes with KStars/Ekos, StellarMate or Astroberry. |

*I'll install it myself* opens the vendor's page. For the ZWO SDK you can then pick the zip you
downloaded, or the library file itself. Alpaca, LX200/OnStep, webcams, the watch folder and the
simulator need no drivers.

On macOS the app includes [libusb](https://libusb.info) (LGPL-2.1, from the `libusb` Python package),
which ZWO's library loads from its own folder.

OpenCollimator talks to real equipment through standard astronomy interfaces. The simulator is
only for practice and automated tests.

## Cameras

| Choice in CAMERA | Platforms | Notes |
|---|---|---|
| **ZWO: \<model\>** | Windows, Linux, macOS | Native ZWO ASI SDK in video mode, the fastest option for ZWO cameras. Needs ZWO's camera SDK: choose *ZWO camera (set up driver)...* in the camera list or use Menu → Drivers (see above). Advanced: `ZWO_ASI_LIB` can point at a library you already have. RAW8/RAW16, binning, ROI, offset, USB bandwidth and high-speed mode are available. It starts at full USB bandwidth with high-speed mode on, and drops to ZWO's safe 40 % by itself if frames stop arriving. Offset is kept inside the camera's range. |
| **Altair: \<model\>** | Windows, Linux, macOS | Native Altair driver (our own binding of Altair's library) in RAW video mode. Choose *Altair camera (set up driver)...* in the camera list the first time. RAW8/RAW16 (12-bit models scaled to full 16-bit), binning 1-4, ROI, gain, black level. Advanced: `ALTAIRCAM_LIB` can point at a library you already have. Linux needs `99-altaircam.rules` in /etc/udev/rules.d (the app saves a copy next to the library). |
| **ASCOM camera...** | Windows | Any camera with an ASCOM driver (ZWO, QHY, ToupTek/Altair/Omegon/RisingCam, Player One, SVBony, Atik, Moravian, SBIG...). Opens the ASCOM Chooser. Requires the [ASCOM Platform](https://ascom-standards.org) and `pywin32`. ASCOM transfers are slower than native video mode; use a small region of interest for speed. |
| **ASCOM Alpaca camera...** | any | Network ASCOM. Works with ASCOM Remote, the ASCOM Alpaca Simulators, NINA's Alpaca server, INDIGO and vendor Alpaca drivers. Enter `host:port` and the device number. Uses the fast ImageBytes transfer when the server supports it. |
| **Webcam / UVC device N** | any | Webcams and UVC planetary cameras (many SVBony, Celestron NexImage, modified webcams). Exposure control depends on the camera. |
| **Watch folder...** | any | Analyses images another program saves: see [COMPANION.md](COMPANION.md). Use this when another app already owns the camera (only one program can drive a camera at a time). |
| **Menu → Open video** | any | SER (8/16-bit), AVI, MP4, MOV, MKV replay. |

INDI cameras on Linux: use the watch-folder source with Ekos saving frames, or run an
INDI-to-Alpaca bridge (for example INDIGO's Alpaca server) and use the Alpaca camera choice.

### Camera tips
* Aim for a peak of 50-80 % of full scale. The bar under the histogram shows the star peak; *Auto Exposure* keeps the star at about 60 %.
* RAW16 gives more headroom on bright stars; RAW8 is faster.
* A small pixel scale (0.1-0.3″/px) is ideal for in-focus checks. Defocused measurements work at any scale.

## Mounts

Recentring and calibration use **pulse guiding**, the same command autoguiders use. It is
supported by almost every computerised mount.

| Choice | Platforms | Notes |
|---|---|---|
| **ASCOM** | Windows | Any ASCOM telescope driver with `CanPulseGuide` (EQMOD, GSServer, iOptron, Celestron, Sky-Watcher SynScan, 10Micron, Losmandy Gemini, Avalon...). To share the mount with another program at the same time, use a hub such as ASCOM Device Hub. |
| **ASCOM Alpaca** | any | `host:port` of an Alpaca server (ASCOM Remote, GSServer, NINA, INDIGO, OnStepX with Alpaca...). *Discover* finds servers on your network. |
| **INDI** | any (usually Linux/Raspberry Pi) | `host:port` of an INDI server (KStars/Ekos, StellarMate, Astroberry), optionally followed by the device name; otherwise the first telescope with guiding is used. INDI servers accept several clients, so Ekos can stay connected. |
| **LX200 / OnStep** | any | Serial port (`COM3`, `/dev/ttyUSB0`) or WiFi `host:port` (OnStep default `192.168.0.1:9999`). Uses `:Mgdnnnn#` guide pulses and `:Q#` to stop. Needs `pyserial` for serial ports. |

The N/E/S/W buttons send one guide pulse when tapped. Held down, they move the mount at the *Hold speed*
until released, like a hand controller: ASCOM/Alpaca `MoveAxis` (needs `CanMoveAxis`), INDI
`TELESCOPE_MOTION_NS/WE` (the closest `TELESCOPE_SLEW_RATE` is selected), LX200/OnStep `:RG#/:RC#/:RM#/:RS#`
then `:Mn#` ... `:Qn#`. Drivers without continuous motion repeat 250 ms guide pulses while held.

*Find a star* also uses **GoTo** where the driver has it: ASCOM and Alpaca (`SlewToCoordinatesAsync`,
tracking switched on if needed, parked mounts are refused with a message), INDI (`EQUATORIAL_EOD_COORD`
with `ON_COORD_SET` = Track) and LX200/OnStep (`:Sr`, `:Sd`, `:MS#`, progress from `:D#`). The site
location is read from the mount (ASCOM/Alpaca `SiteLatitude/SiteLongitude`, INDI `GEOGRAPHIC_COORD`,
LX200 `:Gt#`/`:Gg#`) when it has one.

Set the mount's guide rate to 0.5× sidereal or more. Calibration lengthens its pulses
automatically when the star moves too little.

## Collimation motors (experimental)

See [MOTORISED.md](MOTORISED.md).

| Choice | Hardware |
|---|---|
| ASCOM focusers | Three ASCOM focusers, one per screw (Windows) |
| Alpaca focusers | Alpaca focuser devices by number on one server |
| INDI focusers | INDI focuser devices by name |
| OCMP serial/TCP | Arduino/ESP32/Pico boards running the [reference firmware](../firmware/) or any firmware speaking the protocol |
| Plug-in | Third-party Python packages registered under `opencollimator.collimators` |

## Telescopes

| Design | Defocused ring test | In-focus test | What to adjust |
|---|---|---|---|
| Newtonian (incl. Dobsonian on a tracking platform) | yes | yes | primary (and secondary) |
| Schmidt-Cassegrain, EdgeHD | yes | yes | secondary screws |
| Maksutov-Cassegrain | yes | yes | primary cell push-pull |
| Ritchey-Chrétien | yes | yes | secondary on axis, primary with off-axis stars |
| Dall-Kirkham, Cassegrain | yes | yes | secondary |
| Prime focus (RASA, Hyperstar, astrographs) | yes, if obstructed | yes | camera/corrector tilt |
| Refractor | no shadow (no obstruction) | yes | lens cell, if adjustable |
