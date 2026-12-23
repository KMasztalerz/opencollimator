# User guide

![Main window](images/main-navy.png)

## The window

| Area | What it does |
|---|---|
| **Top bar** | **■ Stop** on the left (emergency stop, also the Esc key; click again to release), the camera list, *Start/Stop*, frame rate and the **☰ Menu**. |
| **Camera** | Slider and number box for exposure (logarithmic slider), gain and offset (black level, shown when the camera has one), plus auto exposure. Format, binning and driver options are under *Menu → Camera*. Click a group title to fold it away. |
| **Image** | *Display gain* (1-16×) and *Gamma* brighten faint rings on screen only: the measurements always use the raw data. *Average frames* (1-16) averages the last frames before analysis, which lowers noise on faint stars but responds more slowly. *Remove hot pixels* (on by default) replaces single bright pixels with their neighbours. |
| **Detection** | *Star threshold* (σ above the background noise, default 5): lower it for faint stars, raise it if noise gets picked up. *Ring edge* (% of the ring brightness, default 30): where the outer edge and shadow are drawn. *Min star size* (default 1.0 px radius of the bright core): smaller objects such as hot pixels are never tracked. *Collimated within* (default 5 %): when the green ✓ Collimated appears. Folded by default. |
| **Mount** | Driver choice and *Connect*. *Manual* or *Auto-centre* (the mount keeps the star in place while you turn screws; it calibrates itself the first time). N/E/W/S nudge the mount by the pulse length in the middle. |
| **Histogram** | Which part of the brightness range is shown, as bars with the display curve drawn over them. Drag the handles under the bars to set black and white (this switches to *Hold*), or use *Auto* to follow the star. *Soft* lifts faint rings, *Linear* shows brightness as measured. The bar below shows the star peak as a share of full scale and turns red when it clips. |
| **Response** | How calm the readings are: *Fast* follows screw turns quickly, *Calm* is steadier in wind or poor seeing. *Stability* turns amber above 10 % and red above 20 %: wait for steadier air. |
| **Centre** | The tracked star with its ring, shadow and the green arrow from the shadow to where it has to go. *⤺ Full view* releases the tracked star. Under the image: *Arrow*, *Stacked* (show the stack here), *Reference* (keep the current outline as a dotted overlay) and *Rings+* (bring out faint rings). |
| **Measurements** | The three numbers that matter: **Offset** (ring centre to shadow centre, aim for 0), **Score** (0-100) and **FWHM** (in-focus star size). |
| **Stack** | Rolling average of the star to beat seeing, with *Reset*. |
| **Status line** | What the app is doing, with your focal ratio and plate scale on the right. *Menu → Log* shows the full history; *Menu → Measurements* every number. |

### Menu
Open video and loop, measurements, log, mount calibration, recentre to frame centre, release the
selected star, reset stack, snapshots, stacked image, SER recording, optics, camera options /
format / binning, **Appearance**, motorised collimation, practice telescope, working with other
apps, instructions and about.

### Appearance
*Menu → Appearance* switches between three themes:

* **Navy** (default) for indoor and general use.
* **Night (red)** for the telescope: every colour, including the star images, is red, which keeps
  your dark adaptation. Also turn your screen brightness down.
* **Light** for daytime and bright rooms.

*Accent colour...* changes the highlight colour of Navy and Light.

## Collimating step by step

### 1. Prepare
* Let the optics reach outside temperature (30-60 min for large SCTs and Newtonians).
* Choose a bright star (magnitude 1-3) high in the sky. Low stars suffer from turbulence.
  With a GoTo mount, *Find a star* does this for you (see below).
* Use a high magnification: native focal length × 2-3 with a Barlow is typical.
* Enter your optics with *Menu → Optics...*.

### 2. Connect the camera
Pick it in the camera list and press *Start*. Start with 5-20 ms exposure and moderate gain. Keep the star peak bar
under the histogram out of the red. Click the star to track it.

### Focus hint
The line under the star view says *Defocus more*, *Defocus less* or *Focus OK for collimating*, with the
ring radius to aim for. The ring must be big enough that the secondary shadow stays clear through the
seeing (shadow radius at least 2 × the seeing FWHM, and at least 5.5 waves of defocus), but not much bigger,
because a bigger ring makes the same miscollimation a smaller share of the ring. The seeing comes from
your last in-focus FWHM (2.5″ until you have one), so the hint gets better after a quick focus check.
In the practice telescope, *Best focus for collimating* sets the ring to that size.

### 3. Rough collimation, defocused
Defocus until the star becomes a ring of 20-60 pixels radius with a clear dark centre. The ring
must be completely inside the view.

* The green arrow starts at the shadow centre and points to where the shadow has to go (the ring
  centre). It gets shorter as you get closer.
* Turn **one** screw a small amount and watch the arrow. Shorter: keep going. Longer: turn the
  other way or try another screw.
* The star drifts off centre when you turn a screw. With *Auto-centre* the mount brings it back;
  in *Manual* use the N/E/W/S buttons. The measurement is only valid near the centre of the field.
* When the offset is within the tolerance (*Detection → Collimated within*, default 5 % of the ring
  radius) and the readings are steady, the target circle turns green and **✓ Collimated** appears
  with the offset in pixels and arcseconds.

Which screws to turn:

* **Newtonian** — the primary mirror screws (secondary first with a laser or Cheshire if it is far off).
* **SCT / EdgeHD** — the three secondary screws. Never loosen one fully.
* **Maksutov-Cassegrain** — usually the push-pull screws at the back cell.
* **Ritchey-Chrétien / Dall-Kirkham** — the secondary for on-axis concentricity. The primary tilt
  needs off-axis stars: check star shapes in the field corners.
* **Prime focus systems** — tilt the camera/corrector assembly.

### 4. Fine collimation, in focus
Focus the star. Check *FWHM*, the ellipticity in *Menu → Measurements* and the stacked image. A
well-collimated star is round with any flare symmetric. Turn on *Reference* before you
refocus to keep the last ring outline on screen for comparison.

### 5. Verify
Look slightly inside and outside focus. Both should look the same apart from being mirrored.

## Find a star

A collimation camera at long focal length sees a very small patch of sky (often 5-15′), so a GoTo
usually lands next to the star, not on it. *Find a star* (Mount card, or Menu) handles that:

1. Start the camera and connect the mount.
2. Your location is read from the mount when it reports one; otherwise type latitude and longitude
   (east positive). It is saved.
3. The list shows bright single stars above the minimum altitude (45° by default), sorted by distance
   from where the telescope points, with the direction and the side of the meridian. Stay on one side
   to avoid a meridian flip in the middle of collimating. Double stars are hidden unless you ask for them.
4. *Go and search* slews to the star. If it is not in the frame after the mount settles, the mount steps
   around it in a square spiral of overlapping fields (3 rings = 7 × 7 fields) until the star appears.
   *Go to only* slews without searching. *Stop* (or the emergency Stop button) aborts at once.
5. *Centre it* calibrates the mount if needed and moves the star to the middle of the frame, then
   Auto-centre keeps it there while you collimate.

The field size comes from *Optics* and the camera, so enter your focal length and pixel size first.
Mounts that take J2000 coordinates (ASCOM/Alpaca `EquatorialSystem` = J2000) get J2000; all others get
coordinates of the date. Positions include proper motion and precession and are good to about 1″.

### Plate solve first (optional)

With *Plate solve first* set to Skyshot or ASTAP, the first frame after the GoTo is solved to find where
the telescope really points. If it missed, the mount is synced to that position (mounts that cannot sync
get a corrected target instead) and the GoTo is repeated, so the star usually lands in the field with no
spiral search. If the solve fails, the spiral search runs as before.

* **Skyshot**: the downloadable apps include the program. *Set up... → Download star data* fetches the
  star data from skyshot.app after you confirm its terms (non-commercial use only). Take *Full + DEEP*
  (about 4.9 GB) for collimation fields under 0.3°.
* **ASTAP**: install ASTAP and a star database (D50 or D80 for narrow fields) from hnsky.org, then point
  *Set up...* at the program if it is not found by itself.

A solve needs stars, so use a frame that is in focus or only slightly defocused, with an exposure long
enough to show faint stars (a second or more). In the simulator, plate solving works with no setup.

## Mount recentring

1. Connect the mount (it must support pulse guiding: nearly all GoTo mounts do through ASCOM,
   Alpaca, INDI or LX200/OnStep).
2. *Menu → Mount calibration...* → *Start calibration*, or just press *Auto-centre*. The mount moves the star
   east/west and north/south to learn the camera orientation. Recalibrate if you rotate the camera.
3. In *Auto-centre* the reference position is where the star was when you switched on. *Menu →
   Recentre to frame centre* changes it to the middle of the sensor.

## Saving and recording
*Menu → Save snapshot* writes FITS (with exposure, gain and optics in the header) or PNG.
*Record SER video* records the raw stream. *Save stacked image* stores the live stack.

## Practice without a telescope
Pick *Simulator* at the end of the camera list (or *Menu → Practice telescope*), and *Simulator* as the
mount. The **Practice telescope** panel appears at the top left:

* The mirror as the camera sees it, with the three screws where they sit. Press **−** or **+** at a screw
  (hold to keep turning) and watch the arrow shrink. The number by each screw counts your turns.
* *Step*: Fine, Normal or Coarse turns per press.
* *Focus* (ring radius) and *Seeing*.
* *High-quality optics* (on by default): the star is computed from the telescope's diffraction
  (obstruction, spider vanes, several colours), the same physics as the website's star images, with
  steady air that blurs and boils gently, like a good collimation night.
* *Live turbulence (hard)*: recomputes the air every frame, so the ring breaks into speckles like short
  exposures on a poor night. Use it to practise with smoothing and the live stack. If a computer is too
  slow for it, high quality switches itself off and the fast drawing is used.
* The star is locked automatically, so the view zooms in; *⤺ Full view* shows the whole frame.
* *Simulated mount* (on): a mount with tracking drift and periodic error is connected with the simulator,
  so N/E/S/W (tap or hold), Find a star and Auto-centre all work. *Auto-centre the star* (on) calibrates
  it and keeps the star centred while you turn the screws.
* *Miscollimate* sets a random error to practise on.

## Keyboard
* **Esc** — emergency stop / release

## Settings
Settings are saved when you close the app, in `%APPDATA%\OpenCollimator\settings.json` on
Windows and `~/.config/OpenCollimator/settings.json` elsewhere.
