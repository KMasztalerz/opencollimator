# Working with other apps

OpenCollimator works fully on its own. It can also run beside the software you already use for
capture, guiding and sequencing. All companion features are **off until you turn them on**.

## 1. Watch folder: analyse images another program takes

Only one program can drive a camera at a time. If NINA, SharpCap, FireCapture, ASIStudio,
KStars/Ekos, APT or another program is already using the camera, let it keep the camera and
let OpenCollimator analyse what it saves:

1. In the other program, save frames or snapshots to a folder (FITS, TIFF, PNG, JPEG, or SER video).
   For example SharpCap's *Snapshot* with a repeat, NINA's *Framing/Imaging* with save enabled, or
   Ekos' *Capture* with a short loop.
2. In OpenCollimator choose **the camera list → Watch folder (images from another app)...** and pick that folder.
3. Every new file is analysed as soon as it has finished writing. Files already in the folder
   are ignored, and if many arrive at once only the newest is used, so the display stays live.

## 2. Sharing the mount

* **Windows / ASCOM:** connect both programs to a hub driver (ASCOM Device Hub, or the mount's own
  hub such as GSServer or EQMOD) so both can send commands at once.
* **Alpaca / INDI:** servers accept several clients; connect OpenCollimator to the same server.
* Do not run OpenCollimator's recentring while another program is guiding the same mount (with PHD2, see 2b:
  OpenCollimator can pause it for you).

## 2b. PHD2

If PHD2 guides the same mount, *Menu → Work with other apps → PHD2: pause guiding while OpenCollimator
moves the mount* connects to PHD2's server (in PHD2: *Tools → Enable Server*; port 4400 for the first
PHD2 instance). Then:

* switching *Auto-centre* on pauses PHD2's guide pulses (it keeps looping exposures), and switching it
  off resumes them;
* *Find a star* pauses PHD2 before the slew. After a slew PHD2's guide star is gone, so select a new one
  in PHD2 and start guiding again;
* the emergency *Stop* pauses PHD2 too, and it is never resumed by itself after that.

Only a pause that OpenCollimator made is ever resumed: if you paused PHD2 yourself, it stays paused.
The companion API status includes PHD2's state and its recent guiding error.

## 3. Local JSON API

*Menu → Companion API on localhost:8765* starts a small web service on your own computer
(`127.0.0.1` only, not visible on the network).

| Request | Returns |
|---|---|
| `GET /api/v1/status` | JSON with camera, mount, guiding state, emergency stop, motors, star position, ΔR, offset, `score`, circularity, FWHM, stability, stack size |
| `GET /api/v1/frame.png` | the latest frame, stretched as on screen |
| `GET /api/v1/stack.png` | the live stack |
| `POST /api/v1/reset_stack` | clear the stack |
| `POST /api/v1/stop` | press STOP (emergency stop) |

Example:

```bash
curl http://127.0.0.1:8765/api/v1/status
```

```json
{"app": "OpenCollimator", "defocused": true, "delta_r_px": 0.42, "score": 97.1,
 "fwhm_arcsec": 1.86, "stability_pct": 6.3, "guiding": "guiding", "...": "..."}
```

Uses: a sequencer step that waits until ΔR is small, a dashboard on a second screen, a
Node-RED flow, or your own scripts.

## 4. CSV log

*Menu → Log measurements to CSV...* writes one row per frame (time, star position, ΔR, offset,
score, circularity, FWHM, stability, notes) for spreadsheets or comparing nights.
The motorised collimation dialog has its own *Save move log...* with every motor move and the
measurement that caused it.

## 5. Plug-ins

Third-party packages can add collimation-motor drivers through Python entry points without
changing OpenCollimator (camera and mount plug-ins are planned). See [MOTORISED.md](MOTORISED.md#plug-in-drivers).
