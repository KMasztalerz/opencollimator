"""Build src/opencollimator/resources/bright_stars.csv from the Yale Bright Star Catalogue.

Source: Yale Bright Star Catalogue, 5th revised edition (Hoffleit & Warren 1991),
distributed by the NASA Astronomical Data Center / CDS (catalogue V/50) as free
scientific data. This script reads the JSON conversion published at
https://github.com/brettonw/YaleBrightStarCatalog (bsc5.json, MIT licensed tooling)
and keeps the stars that are useful for collimation.

Usage: python tools/make_bright_stars.py path/to/bsc5.json
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

GREEK = {"Alp": "α", "Bet": "β", "Gam": "γ", "Del": "δ", "Eps": "ε", "Zet": "ζ", "Eta": "η", "The": "θ",
         "Iot": "ι", "Kap": "κ", "Lam": "λ", "Mu": "μ", "Nu": "ν", "Xi": "ξ", "Omi": "ο", "Pi": "π",
         "Rho": "ρ", "Sig": "σ", "Tau": "τ", "Ups": "υ", "Phi": "φ", "Chi": "χ", "Psi": "ψ", "Ome": "ω"}
MAX_MAG = 4.5


def sexa(text: str) -> float:
    parts = [float(p) for p in re.findall(r"[\d.]+", text)]
    v = parts[0] + parts[1] / 60 + parts[2] / 3600
    return -v if text.strip().startswith("-") else v


def designation(name: str) -> str:
    """'9Alp CMa' -> 'α CMa', '25Sig And' -> 'σ And', '33    Psc' -> '33 Psc'."""
    name = name.strip()
    m = re.match(r"^(\d*)\s*([A-Z][a-z]{1,2})?(\d?)\s*([A-Z][A-Za-z]{2})$", name)
    if not m:
        return " ".join(name.split())
    flam, bayer, idx, con = m.groups()
    if bayer in GREEK:
        sup = "⁰¹²³⁴⁵⁶⁷⁸⁹"[int(idx)] if idx else ""
        return f"{GREEK[bayer]}{sup} {con}"
    return f"{flam} {con}" if flam else con


def proper_name(star: dict) -> str:
    for n in star.get("Notes", []):
        if n.get("Category") == "Star names":
            first = re.split(r"[;,.(]", n.get("Remark", ""))[0].strip()
            if first.isupper() and 2 < len(first) < 20:
                return first.title()
    return ""


def neighbours(stars: list[dict]) -> set[str]:
    """HR numbers of stars with another catalogue star within 60\" and less than 4 mag fainter."""
    import math
    pos = []
    for s in stars:
        try:
            pos.append((s["HR"], sexa(s["RA"]) * 15, sexa(s["Dec"]), float(s["Vmag"])))
        except (KeyError, ValueError):
            continue
    pos.sort(key=lambda p: p[2])
    out = set()
    for i, (hr, ra, dec, mag) in enumerate(pos):
        for hr2, ra2, dec2, mag2 in pos[i + 1:]:
            if dec2 - dec > 60 / 3600:
                break
            dra = (ra2 - ra + 180) % 360 - 180
            if math.hypot(dra * math.cos(math.radians(dec)), dec2 - dec) * 3600 < 60:
                if mag2 - mag < 4:
                    out.add(hr)
                if mag - mag2 < 4:
                    out.add(hr2)
    return out


def main(src: str) -> None:
    rows = []
    stars = json.loads(Path(src).read_text(encoding="utf-8"))
    close = neighbours(stars)
    for s in stars:
        try:
            mag = float(s["Vmag"])
        except (KeyError, ValueError):
            continue
        if mag > MAX_MAG:
            continue
        sep = float(s.get("Sep") or 0)
        dmag = float(s.get("Dmag") or 99)
        # a companion close and bright enough to show up in a defocused star image
        double = (0 < sep < 60 and dmag < 4) or s["HR"] in close
        rows.append({
            "hr": s["HR"],
            "name": proper_name(s),
            "designation": designation(s.get("Name", "")) or f"HR {s['HR']}",
            "ra_deg": round(sexa(s["RA"]) * 15, 5),
            "dec_deg": round(sexa(s["Dec"]), 5),
            "vmag": mag,
            "pm_ra": float(s.get("pmRA") or 0),
            "pm_dec": float(s.get("pmDE") or 0),
            "double": int(double),
        })
    out = Path(__file__).resolve().parents[1] / "src/opencollimator/resources/bright_stars.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        f.write("# Yale Bright Star Catalogue 5th ed. (Hoffleit & Warren 1991), NASA ADC / CDS V/50.\n")
        f.write("# J2000 positions; proper motion in arcsec/yr (pm_ra includes cos dec); V <= 4.5.\n")
        f.write("# double = companion within 60\" and less than 4 mag fainter. Made by tools/make_bright_stars.py\n")
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} stars -> {out}")


if __name__ == "__main__":
    main(sys.argv[1])
