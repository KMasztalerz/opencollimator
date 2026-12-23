# Real test images

| File | What it is | Source and license |
|---|---|---|
| `freecol-donut-vanes.png` | Real defocused star, ASI2600MC, 10 s, gain 400, Newtonian with 4 spider vanes, radius ≈ 90 px | `docs/anleitung/bilder/donut-gut.png` from [FreeCol](https://github.com/Catweazle74/freecol-collimation), MIT License, Copyright (c) 2026 Marc Brüning |
| `freecol-donut-small.png` | The same telescope closer to focus (saturated, radius ≈ 33 px) | `docs/anleitung/bilder/donut-zu-klein.png` from the same repository and license |

The MIT license text of FreeCol is in `LICENSE-FreeCol.txt` next to these files.

These images found three bugs in 1.3.0 (background estimate, star lost after the click, false
"in focus" reading). `tests/test_real_data.py` keeps them fixed.
