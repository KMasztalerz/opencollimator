# First night with real hardware: a test checklist

OpenCollimator has only been tested a little on real equipment. If you try it, this page helps you
collect results that can be used to fix problems. One evening of testing with this list is a great
contribution, even if nothing works.

## Before dark (indoors is fine)

1. Connect the camera and choose it in the camera list. Note the name the app shows.
2. Try exposure 1 ms, 10 ms, 100 ms and 1 s. Does the image change brightness each time?
3. Try gain at low, middle and high values, and offset if your camera has it.
4. Try RAW8 and RAW16, binning 1 and 2, and draw a region of interest.
5. Note the frame rate in the top bar for a full frame and for a small region.
6. If you have a mount: connect it, press N/E/S/W briefly and hold one for two seconds.

## At the telescope

1. **Find a star**: Menu > Find a star, or point at a bright star (magnitude 1 to 3, high in the sky).
2. Focus on it, then defocus until the focus hint says the ring is the right size.
3. Click the star. Does the arrow appear, and does it point the same way as the offset you see?
4. Turn one collimation screw a little. Does the arrow and the offset follow?
5. Turn on **Stacked** under the view. Is the stacked ring steadier than the live one?
6. If you use motors: start with **Dry run** on in Menu > Motorised collimation, and keep a hand near
   **Stop** (Esc).

## When something goes wrong, or at the end

Choose **Menu > Save diagnostics...** right away. It saves one zip with:

- the log and the settings (your observing site is removed),
- the app's current reading and state,
- versions of the app, Python and libraries, and which drivers are installed,
- the last raw camera frames (FITS) and a short SER clip of them.

Home-folder paths are shortened to `~`. Open an issue at
https://github.com/KMasztalerz/opencollimator/issues, attach the zip, and write in a few lines:
telescope, camera, mount, computer, what you did, what you expected and what happened.
