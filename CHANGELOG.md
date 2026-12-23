# Changelog

## 1.6.1 - 2026-12-24

* Reworded status messages for overexposure, end of video, camera stop and emergency stop.
* The JSON API and the CSV log call the 0-100 figure `score`. Scripts that read the old field name need updating.

## 1.6.0 - 2026-12-21

Fixes from synthetic star images with known truth (diffraction, turbulence, aberrations, camera noise and
defects; `tools/stress_test.py`):

* **No "Collimated" from a lucky frame.** In poor seeing a telescope that was 8-17 % off could turn green for
  a moment. It now takes several readings that agree, with a small enough uncertainty.
* In poor seeing the ring is measured on the average of the last second or so, instead of on single frames
  torn into speckles.
* An empty sky no longer shows a star made of hot pixel groups, 8-bit rounding, a sky gradient or amplifier glow.
* Sharp stars on big pixels are no longer taken for hot pixels, and keep their peak (FWHM read too wide).
* A blurred ring without a clear shadow says *defocus more, or average more frames* instead of showing a FWHM.
* A very large error that folds the ring into a fan still gives a direction. Coarse and real offsets are
  never averaged together.
* Values held on screen while no ring can be trusted disappear after 5 seconds.
* The focus hint asks for at least 5.5 waves of defocus (was 2): closer to focus the offset reads
  too small, so a smaller ring is never called collimated.
* Motorised auto-collimation: a refused move (travel limit) stops the run with a message instead of raising an
  error; larger learning moves when the air hides the small ones; it stops when it makes no progress or the
  star is lost for 30 s, and then asks for a rough alignment by hand.
* *Min star size* now defaults to 1.0 px (was 1.5).

Fixes from a scripted test run of 152 scenarios on a Mac:

* Saving a snapshot, stacked image, SER recording or CSV log to a folder that cannot be written no longer
  crashes or claims "Saved": the log says what went wrong and the menu item is unticked.
* Changing binning while Auto-centre runs rescales the reference and calibration instead of seeing a huge
  false error and sending long pulses. Errors larger than about a third of the frame pause Auto-centre.
* A faint, strongly defocused ring is measured as a ring (it was called "In focus" with a FWHM of 67″).
  FWHM is not shown for blobs wider than 15″ or narrower than 1 pixel (noise picked up by a low threshold).
* Offset and Score show "—" when the star is lost, instead of their last values. A click on empty sky
  keeps the current star. Mount calibration stops after 20 s without a star.
* An overexposed frame says so, and auto exposure steps down quickly from a clipped star.
* Long status text is shortened (full text in the tooltip) instead of widening the window.
* Start after Stop resumes the same camera. A failed camera connection clears the old picture and gives
  a readable message. Watch folder says when it skips a file it cannot read.
* Numbers use a decimal point everywhere, whatever the region setting.
* Releasing Stop leaves Auto-centre switched off and shown as Manual.
* Fast Start/Stop clicks no longer leave a capture running in the background or raise an error.

Works with PHD2 (optional, *Menu → Work with other apps*): PHD2's guiding is paused while Auto-centre,
Find a star or the emergency Stop moves or holds the mount, and resumed afterwards. A pause you made in
PHD2 yourself is left alone.

Find a star with plate solving (optional):

* *Plate solve first* in Find a star: after the GoTo, one frame is solved with Skyshot or ASTAP (programs
  and star data that you install; the app ships no star data). The mount is synced to where it really
  points and the GoTo is repeated, so the star lands in the small field without a spiral search. Mounts
  that cannot sync get a corrected GoTo target instead. If the solve fails, the spiral search runs as before.
* Sync support in the ASCOM, Alpaca, INDI, LX200 and simulator mount drivers.
* The downloadable apps include the Skyshot solver program (Apache 2.0, built from source). Its star data
  (non-commercial use only, under the data author's terms) is downloaded from skyshot.app only when you
  ask, after you confirm the terms, with Skyshot's own checksum-verified downloader.

Cameras, from the first tests on real hardware (ZWO ASI120MC and Altair Hypercam 178M on a Mac):

* Altair cameras (Hypercam, GPCAM) natively on Windows, macOS and Linux: pick *Altair camera (set up
  driver)...* in the camera list. On macOS and Linux the app downloads Altair's library itself (from the
  INDI project's GitHub, checksum checked); on Windows it finds Altair's SDK zip in your Downloads folder.
* Driver setup fixes for macOS: ZWO SDK files with a version in the name (libASICamera2.dylib.1.42) are
  found, Apple silicon Macs get the arm64 build linked to the bundled libusb, and stalled downloads resume.
* ZWO cameras start at full USB bandwidth with high-speed mode (an ASI120MC went from 7 to 31 fps full
  frame) and fall back to 40 % by themselves if frames stop arriving. Offset stays within the camera's range.

* **Menu > Save diagnostics**: one zip with the log, settings (observing site removed), current state,
  versions, installed drivers and the last raw frames (FITS and a short SER clip), ready to attach to an
  issue. A first-night test checklist is in docs/FIRST_NIGHT.md.

Simulator:

* Simulator: real background stars. When the practice telescope points at a star (Find a star, or Vega at
  start), the stars around it come from the Gaia DR3 catalogue (downloaded once per target from CDS
  VizieR and kept; only the target's position is sent), over the view plus a 20 % border. Offline, a
  random field with realistic star counts. They are drawn cheaply (no diffraction or turbulence), with the
  same focus as the main star, and appear in longer exposures as on a real night. *Background stars* in
  the practice panel turns them off.
* Simulator: high-quality optics are on by default again (an old automatic fallback could leave them
  off). Nothing switches by itself any more: when this computer draws them below 24 fps, the app asks
  whether to use simple optics or drop live turbulence, with a "Don't ask again" option
  (and *Ask when it runs below 24 fps* in the practice panel to turn it back on).

New look:

* Refreshed look: borderless rounded cards, sentence-case headings with an accent bar, segmented choices
  and toggle switches. Same Navy, Night (red) and Light colours.
* New histogram: brightness bars with handles under them, the display curve drawn over the chosen range,
  *Auto*/*Hold*, *Soft*/*Linear* and a star-peak headroom bar. It now sits in the left column.
* Offset, Score and FWHM moved to a *Measurements* card on the right.
* Smoothing is now *Response*: Fast / Normal / Calm.
* The emergency **■ Stop** (Esc) moved to the left of the top bar. New overlay shapes: ring ticks, a
  shadow-centre diamond, a chevron arrow and a reticle on the stack. Focal ratio and plate scale moved to
  the status line.

Fixes from the first test on real recordings (FreeCol ASI2600MC donuts, Vanderbei's Arcturus/Spica AVIs,
public-domain Sirius videos; see `tests/data/README.md`):

* **Opening some uncompressed AVI files crashed the app** (OpenCV's FFmpeg segfaults on them). Uncompressed
  AVIs, the format SharpCap, FireCapture and Genika save, are now read by OpenCollimator itself, bit for bit,
  including OpenDML files over 1 GB. Compressed files still go through OpenCV.
* A big defocused star that fills much of the view (a small ROI) was lost right after you clicked it, or read
  as a saturated in-focus star. The background noise estimate now uses the median absolute deviation and the
  frame border, so it no longer includes the star.
* The first readings after the click no longer come from a 64 px patch of a big donut (they made ΔR start
  far off and drift in for several seconds).
* Spider vanes no longer cut the ring into pieces that hide the secondary shadow.
* No more fake shadows and random arrows on a refractor's (unobstructed) disc: a shadow must be round,
  nearly black and seen in most recent frames. Such a disc now says *No central shadow* instead of showing
  its size as a FWHM.
* Under bad seeing, rings whose size jumps by more than 15 % are not fed into the smoothing, and the crop
  size follows the median star size instead of every frame's.
* A ring cut off by the edge of the view is no longer measured (its edge fit looked like a collimation
  error): the status says *Star touches the edge of the view*.
* A ring that is not round (a hand or screwdriver in front of the corrector, or seeing tearing the ring)
  no longer moves the arrow: the last good reading is kept and the status says *Ring not round*.
* Big donuts are analysed about 3 times faster (a 223 px ring: ~100 ms to ~35 ms per frame).
* Background estimate also works when a glow or haze covers most of the view (found on a C8
  artificial-star video), using the darkest quarter of a grid of tiles.
* **A big collimation error no longer reads as "collimated".** Coma piles the light into a bright crescent
  on one side; the ring edge was cut at 30 % of that crescent, the dim side vanished and the offset fell back
  towards zero (simulated 30 % error read as 3 %). The edge threshold now follows the typical brightness of
  the disc, the star box grows when a lopsided ring does not fit in it, and when the ring is too distorted to
  fit, the arrow steers by which side is brighter. The status then says *Large collimation error: coarse
  reading from the bright side*. A hand or a caption in the way is not mistaken for this.
* Motorised auto-collimation copes with a large error: while the ring is too lopsided for a shadow fit it
  steers by the bright side with half-size moves (and never calls that "collimated"), then learns the motor
  response again once the shadow is readable and finishes on the real offset.
* *Collimated within* now defaults to 5 % (was 2 %). Well-collimated real telescopes in the test videos
  measured 3-4 %, so the green ✓ never appeared. If you never changed it, it moves to 5 % by itself; a value
  you set yourself is kept.

## 1.5.0 - 2026-12-21

* Live stack is now a true running average of the last N frames (*Average last*, under the stack, default
  50), so collimation changes show up after N frames and nothing older lingers.
* The stack is measured on its own: rings, centre, arrow and a ✓ Collimated banner are drawn on the stacked
  star, with its own ΔR under it. Steady even when the live frame is a mess of seeing and noise.
* N/E/S/W buttons work like a hand controller: tap for one guide pulse, hold to move at the *Hold speed*
  (0.5× to 128× sidereal) until you let go. Uses MoveAxis on ASCOM/Alpaca, TELESCOPE_MOTION on INDI and
  :Mn#/:Qn# on LX200/OnStep; drivers without it repeat guide pulses while held. STOP ends any move.
* Practice telescope mount (on by default): a simulated mount with tracking drift and periodic error is
  connected with the simulator, the star is calibrated and auto-centred while you turn the screws, as on a
  real guided telescope. Both can be switched off in the panel.
* Automatic collimation also stops when ΔR is within *Collimated within* of the ring radius, instead of
  chasing a fixed 0.6 px that can be below the noise on big or faint rings.
* Practice telescope realism:
  * Longer exposures average out the seeing: the star moves less from frame to frame but is a little wider,
    and the ring boils less.
  * The star's light is conserved, so a focused star is much brighter per pixel than a ring: long in-focus
    exposures show a saturated core with the spider's four diffraction spikes, as on a real telescope,
    instead of a white screen. The sky glow is darker and a fixed camera offset is added.
  * No visible box around the star any more: the star image fades out at its edge and its extra noise only
    comes from the star's own light.
* *Stacked* (under the star view) shows the stacked star in the main view, with the big readouts and the
  focus hint taken from the stack.

## 1.4.0 - 2026-12-20

* **Find a star** (Mount card or Menu): lists bright single stars high above you from a built-in catalogue
  (no internet needed), slews a GoTo mount to the one you pick and spiral searches around it until it is in
  the small collimation field. *Centre it* then calibrates if needed and moves the star to the frame centre.
* GoTo and site location for ASCOM, Alpaca, INDI and LX200/OnStep mounts; the simulator mount practises
  GoTo with a realistic pointing error.
* Practice telescope: the high-quality star is now steady by default. The diffraction pattern is computed
  once per screw setting and the air is drawn as blur and gentle boiling, so the reading jumps 4-30 times
  less from frame to frame (it was unusable on slower computers). The old speckled view is still there as
  *Live turbulence (hard)*.
* Focus hint under the star view: *Defocus more*, *Defocus less* or *Focus OK for collimating*, from the
  aperture, obstruction, image scale and seeing (the last in-focus FWHM, 2.5″ until measured).
* Practice telescope: *Best focus for collimating* sets the ring to that size; *In focus* focuses the star.
* The star is locked automatically when the practice telescope starts and when Find a star finds it, so
  the view zooms in at once.

## 1.3.0 - 2026-12-20

* High-quality practice telescope: the simulator now computes the star live from diffraction (obstruction,
  spider vanes, five colours) with moving air, the same physics as the website's star images. On by
  default; it switches itself off on computers that are too slow for it.
* Practice telescope panel appears automatically with the simulator: the mirror as the camera sees it,
  − / + at each of the three screws (hold to repeat), step size, focus, seeing, quality, miscollimate.
* The live stack no longer restarts when seeing makes the measured star size flicker.

## 1.2.0 - 2026-12-20

Fixes from the first hands-on test:

* Hot pixels are no longer tracked as the star: new *Min star size* (Detection) and *Remove hot pixels*
  (Image, on by default).
* *⤺ Full view* button under the star view releases a tracked star.
* A faint star now fades into the noise when you lower the exposure, instead of the view jumping away.
* The arrow now starts at the shadow and points to where it has to go, and shrinks as you get closer.
  The target circle turns green and **✓ Collimated** (offset in px and arcseconds) appears within the
  tolerance (*Detection → Collimated within*, default 2 % of the ring radius).
* macOS: the app asks for camera access before opening a webcam (opening one without access made macOS
  close the app), and the app bundle declares camera use.
* The view is only redrawn for new frames, which saves CPU.

## 1.1.0 - 2026-12-20

* Driver setup without commands: Menu → Drivers shows what is installed. A missing driver opens a prompt
  that says what it is, who publishes it, its size and licence, and downloads it from the vendor's own
  site only after you agree (HTTPS, official hosts only, SHA-256 logged). "I'll install it myself" opens
  the vendor page and accepts the file you download.
  * ZWO camera SDK (MIT): fetched from zwoastro.com, only the library for your computer is kept, in your
    user folder (no admin rights). On macOS the app ships libusb (LGPL-2.1), which ZWO's library needs.
  * ZWO USB driver and ASCOM Platform on Windows: the official installers are downloaded and started.
  * ZWO USB permissions on Linux: one password prompt instead of a sudo command.
  * INDI: explained, with links (it belongs to KStars/Ekos or your astro computer).
* zwoasi, pyserial and pywin32 are now regular dependencies, so pip installs need no extras.

* Camera controls as slider + number rows (logarithmic exposure, gain, offset/black level for ZWO, ASCOM,
  Alpaca and the simulator), in foldable groups.
* Image group: display gain and gamma (screen only), frame averaging for faint stars.
* Detection group: adjustable star detection threshold and ring edge level.
* Larger text; the left column scrolls on small screens.

## 1.0.0 — 2026-12-20

First release.

* Real-time defocused ring analysis: centre offset ΔR, 0-100 score, circularity, thin-side direction arrow.
* In-focus PSF: FWHM (arcsec), HFD, ellipticity, saturation detection with last-valid hold.
* Live stack, raw log histogram with auto stretch, ring boost, stored-reference overlay.
* Smoothing with adjustable half-life and a stability figure.
* Cameras: ZWO native, ASCOM, Alpaca, UVC, SER/AVI/MP4 replay, watch folder.
* Mounts: ASCOM, Alpaca, INDI, LX200/OnStep; manual pulses, calibration, automatic recentring.
* Emergency stop for mount and motors.
* Experimental motorised collimation: ASCOM/Alpaca/INDI focusers as screw motors, OCMP DIY protocol
  with Arduino firmware, plug-in drivers, closed loop, dry run, travel limits, return to start, move log.
* Companion mode: localhost JSON API, CSV logging.
* SER recording, FITS/PNG snapshots, practice simulator.
* Builds for Windows, macOS and Linux via GitHub Actions.
