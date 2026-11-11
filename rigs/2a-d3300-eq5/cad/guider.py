"""Rig 2a guider: the Vimicro webcam behind a 50/180 finder. So far only the M29.5×0.75 test rings.

    /workspaces/state/venvs/cad/bin/python rigs/2a-d3300-eq5/cad/guider.py   # → cad/out/stl/

The finder's eyepiece has a male thread (29.4 over the crests) that screws into the tube (28.8
over the crests inside). The finder is a Synta-type 9×50, whose eyepiece thread adapter makers
list as M29.5×0.75: nominal 29.5 over the male crests, 28.69 over the internal crests, and
~0.7 pitch by calipers. (The first rings were M30×1; the two diameters overlap too little for
a 1.0 pitch, see `pitch_not_too_coarse` in the tests, and the prints bound after a turn.)
Printed threads come out fat on the outside and tight on the inside, so each ring set steps the
size; print them, try them, and set the sizes below from the one that fits.

- male rings (`male_29.1` …): screw into the finder tube, for the camera housing's nose.
- female rings (`female_29.6` …): screw onto the eyepiece's thread, for its storage cap.

Every ring's size is engraved on its top. Print flat, 0.08–0.12 mm layers: a 0.75 pitch is only
6–9 layers per turn. The thread flanks overhang 60° from vertical (ISO profile).
"""
import sys
from pathlib import Path

from bd_warehouse.thread import IsoThread
from build123d import Align, Cylinder, Pos, Text, export_stl, extrude

OUT = Path(__file__).parent / "out"

# measured on the finder (2026-11-07, calipers)
TUBE_CREST = 28.8                      # tube's internal thread, over its crests
EYEPIECE_MAJOR = 29.4                  # eyepiece's external thread, over its crests (plastic)

PITCH = 0.75
# The M30×1 prints (2026-11-09): male 29.2 in female 29.7 screwed together best of the three
# pairs, i.e. this printer wants ≥ 0.5 on the diameter between a printed male and female.
MALE_SIZES = (29.1, 29.3, 29.5)        # major Ø of the printed external thread (nominal 29.5);
                                       # 29.1 is the loose end: it engages the tube's crests by 0.15/side
FEMALE_SIZES = (29.6, 29.8, 30.0)      # major Ø of the printed internal thread (crest = major − 0.81);
                                       # 30.0 is the loose end: its crests engage the eyepiece by 0.1/side
THREAD_LEN = 6.0                       # the eyepiece's thread is ~4 mm long; the tube's depth is unmeasured,
                                       # so a male ring that stops before its flange seats may just be too long
RING_OD = 36.0                         # female rings' outside, and the male rings' grip flange
FLANGE = 2.0                           # male rings: flange thickness under the thread
BORE = 24.0                            # male rings: light path through the nose
LABEL_DEPTH = 0.6


def cyl(r, z0, z1):
    return Pos(0, 0, z0) * Cylinder(r, z1 - z0, align=(Align.CENTER, Align.CENTER, Align.MIN))


def label(text, r_mid, z_top):
    """Size engraved in the ring's top face, centred on the ring's wall at +y."""
    t = Text(text, font_size=2.4, align=(Align.CENTER, Align.CENTER))
    return Pos(0, r_mid, z_top - LABEL_DEPTH) * extrude(t, LABEL_DEPTH + 0.1)


def label_radius(major):
    """Middle of the flat annulus between the thread's major Ø and the ring's outside."""
    return (RING_OD / 2 + major / 2) / 2


def male_ring(major, labelled=True):
    """Flange (grip, label) at z 0…FLANGE, external thread above it, hollow for the light path."""
    th = IsoThread(major_diameter=major, pitch=PITCH, length=THREAD_LEN, external=True,
                   end_finishes=("fade", "fade"))
    body = cyl(RING_OD / 2, 0, FLANGE) + cyl(th.min_radius + 0.01, FLANGE - 0.01, FLANGE + THREAD_LEN)
    body += Pos(0, 0, FLANGE) * th
    body -= cyl(BORE / 2, -1, FLANGE + THREAD_LEN + 1)
    return body - label(f"{major:.1f}", label_radius(major), FLANGE) if labelled else body


def female_ring(major, labelled=True):
    """A nut: OD RING_OD, internal thread through its whole height."""
    th = IsoThread(major_diameter=major, pitch=PITCH, length=THREAD_LEN, external=False,
                   end_finishes=("fade", "fade"))
    body = cyl(RING_OD / 2, 0, THREAD_LEN) - cyl(major / 2, -1, THREAD_LEN + 1)
    body += th
    return body - label(f"{major:.1f}", label_radius(major), THREAD_LEN) if labelled else body


def parts():
    p = {f"male_{d:.1f}": male_ring(d) for d in MALE_SIZES}
    p.update({f"female_{d:.1f}": female_ring(d) for d in FEMALE_SIZES})
    return p


def main():
    (OUT / "stl").mkdir(parents=True, exist_ok=True)
    for old in [*(OUT / "stl").glob("male_*.stl"), *(OUT / "stl").glob("female_*.stl")]:
        old.unlink()                           # earlier ring sizes would linger next to the new ones
    for name, shp in parts().items():
        export_stl(shp, str(OUT / "stl" / f"{name}.stl"))
        print(f"{name}: {shp.volume / 1000:.1f} cm³")


if __name__ == "__main__" and "--no-export" not in sys.argv:
    main()
