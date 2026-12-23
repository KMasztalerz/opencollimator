# How the measurements work

All analysis is in `src/opencollimator/analysis/`. It is plain NumPy/OpenCV, runs every frame,
and is covered by tests against the synthetic star model in `simulation.py` and against independent,
physically simulated star images with known truth (see [Synthetic tests](#synthetic-tests-toolssynthstarpy-toolsstress_testpy)).

## Background and star detection (`star.py`)
* Optional frame averaging (*Image → Average frames*): the mean of the last N frames is analysed.
  Noise falls by about √N.
* Background level and noise: sigma-clipped median and standard deviation of a subsampled frame.
* Star: the frame is box-smoothed (so a defocused ring with a dark centre counts as one object), the
  brightest blob above the star threshold (default 5σ, *Detection → Star threshold*) is taken, and its intensity-weighted centroid is the star position.
* When you click a star, only a window around it is searched, and the window follows the star.

* 8-bit frames at low gain put the whole sky on one or two numbers. The level is then the mean of the sky
  pixels, and the noise is taken as at least 0.3 of a step.
* A smooth sky gradient is removed with a quadratic surface fitted to the sky. Light that leaks in from the
  border and fades slowly (amplifier glow) is taken out before the search is repeated.
* Hot pixels and small groups of them are told from a sharp star by the pixels right beside them: star
  light is always spread a little, so they are lit; next to a defect they are dark.

## Defocused ring (`donut.py`)
1. Gaussian blur, then threshold at 30 % of the bright ring level (*Detection → Ring edge*) (or 5σ above background).
2. The largest connected component is the ring. Its outer contour gives the **outer edge**; the
   biggest hole inside it is the **secondary shadow**.
3. Both are fitted with ellipses; the centres are area centroids of the contours.
4. **Offset** = shadow centre − outer centre (pixels). **ΔR** = its length.
5. **Circularity** = minor/major axis of the outer edge (1 = perfect circle).
6. **Score** = 100 × (0.75 × concentricity + 0.25 × roundness), where concentricity
   falls linearly from 1 to 0 as ΔR grows from 0 to 15 % of the outer radius, and roundness from
   1 to 0 as circularity drops from 1.0 to 0.8. It is shown only when a shadow is found
   in the ring.
7. **Direction**: the shadow sits towards the thin side of the ring. The arrow points that way: move
   the star in that direction with the collimation screw, then recentre.
8. A ring-thickness profile (36 angles) is in *Details*.

### Poor seeing, and when it says "Collimated" (`pipeline.py`)
* Turbulence tears a short exposure into speckles, and the gaps between them can pass for the shadow. When
  the last single frames disagree by more than 3 % of the radius, or often show no ring, the ring is
  measured on the mean of the crops of the last 1.2 s (up to 16 frames).
* **Collimated** needs at least 5 readings over at least half a second, their mean within the tolerance, and
  an uncertainty of that mean below 0.4 × the tolerance. One lucky frame is not enough.
* A blurred disc without a readable shadow is told from a wide focused star by how its light is spread
  (`spread_index`), and the status asks for more defocus instead of showing a FWHM.
* The shadow and the brighter side must point the same way, as coma makes them. If they clearly disagree the
  air is to blame (warm currents in the tube) and the reading is not used.
* When no ring can be trusted, the last good values stay for 5 s and are then removed.
* A ring closer to focus than about 5.5 waves (radius 22 λ/D) reads 10-50 % too small an offset, because
  diffraction fills the shadow, so it is never called collimated.
  From about 8 waves on, the simulated readings follow the true offset.

## In-focus star (`psf.py`)
* Pixels above 5 % of the peak (and 3σ of noise), connected to the core, are used.
* **FWHM** from intensity-weighted second moments (geometric mean of the principal axes, corrected
  for the 5 % cut), converted to arcseconds with the plate scale.
* **HFD**: diameter containing half the flux. **Ellipticity**: 1 − minor/major.
* A peak at 98 % of full scale is flagged "Star is overexposed" and not used; the last valid value stays on screen.

## Plate scale (`config.py`)
`arcsec/px = 206.265 × pixel size [µm] × binning / (native focal length × Barlow [mm])`.

## Live stack (`stack.py`)
Each star crop is shifted with sub-pixel accuracy so its centroid is in the middle and added to a
rolling mean of 50 frames.

## Smoothing (`vibration.py`)
Exponential moving average with a half-life H in seconds: `α = 1 − 0.5^(Δt / H)`. Being time
based, it behaves the same at any frame rate. **Stability** = standard deviation / mean of the raw
values over the last 10 seconds (for ΔR the mean is taken as at least 2 px, so a well-collimated
star does not look unstable).

## Mount calibration and recentring (`control/recenter.py`)
* Calibration pulses East then West, North then South, measuring the star's motion after each
  pulse has settled. This gives a 2×2 matrix (pixels per ms for each axis). Pulses are lengthened
  automatically if the star moves too little.
* Recentring solves the matrix for the pulse lengths that bring the star back to its reference,
  applies 70 % of the correction on one axis per cycle, and waits for the mount to settle.

## Focus hint (`analysis/focus.py`)

Lower ring radius: the larger of 2 × seeing FWHM / obstruction (a resolved shadow; obstruction is taken
as at least 0.25 for refractors) and 22 λ/D (about 5.5 waves of defocus, below which
the offset reads too small). Upper
radius: 1.6 × the lower one, capped at 35 % of the frame's short side. The hint compares the smoothed
outer ring radius with that band.

## Find a star (`astro.py`, `control/finder.py`)

Catalogue positions (J2000, Yale BSC5, V ≤ 4.5) get proper motion, then IAU 1976 precession to the
equinox of the date, then altitude/azimuth from the IAU 1982 sidereal time. Checked against astropy to
better than 0.1″. Stars with another catalogue star within 60″ and less than 4 magnitudes fainter are
marked as doubles. The search slews to the target, waits for the mount to stop and settle, and needs
2 frames with a star to stop; after 3 frames without one it moves to the next field of a square spiral
with a step of 0.7 × the short side of the field.

## Motorised collimation (`control/autocollim.py`)
See [MOTORISED.md](MOTORISED.md#how-it-works).

## Practice simulator (`simulation.py`, `optics_sim.py`)
* *Fast model*: a drawn pupil image (disc, offset shadow, faint Fresnel rings) blurred by a Gaussian for
  seeing. It is drawn once per optics change and reused.
* *High-quality model*: scalar Fourier optics every frame,
  PSF(λ) = |FFT{P · exp(i2π(W + φ)/λ)}|², for five wavelengths from 460 to 640 nm, each rescaled to
  its own diffraction scale. P is the annular pupil with a 4-vane spider. W holds Zernike defocus
  (sized so the ring has the requested radius at the current image scale: radius = 4·W_pv λ/D) and
  coma (a tilted mirror). φ is a window of a large Kolmogorov phase screen (Lane et al. 1992) that
  drifts like wind, with tilt removed; up to four positions are averaged within one exposure. The pupil
  is sampled with at least 12 points per wave of defocus to avoid aliasing. OpenCV's FFT keeps this at
  about 3-10 ms per star for normal ring sizes.
* Collimation error maps to coma by ray optics on Z4 + Z8: the shadow (inner edge, ρ = ε) moves relative
  to the outer edge by 12√8 (1 − ε²) c in λ/D, against a ring radius of 8√3 a4, so the measured offset
  matches the fast model's setting within about 10 % (less at very small rings, where diffraction blurs
  the edges, as on a real telescope).

## Synthetic tests (`tools/synthstar.py`, `tools/stress_test.py`)
* `synthstar.py` makes star images from the wavefront: aperture, obstruction, vanes and mirror clips,
  defocus, coma, astigmatism, spherical aberration and trefoil, two moving layers of von Karman turbulence,
  warm air in the tube, three wavelengths and the exposure time. A camera model adds photon and read noise,
  hot pixels, clusters and columns, row banding, amplifier glow, dust, vignetting, a colour mosaic, cosmic
  rays and rounding to 8-16 bit. It shares no code with the practice simulator or the analysis.
* The true shadow offset follows from ray optics: coma × (1 − obstruction²) / defocus.
* `python tools/stress_test.py -v` analyses random telescopes and nights in ten groups and lists each answer
  that is wrong. It needs the `dev` extra. `tests/test_synthetic.py` holds a small, fast part of it.
* Not covered: real optics with a rough or turned-down edge, wind shake, dew, and driver behaviour.
