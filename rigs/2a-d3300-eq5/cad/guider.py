"""Rig 2a guider: the Vimicro webcam behind a 50/180 finder. So far only the M30×1 test rings.

    /workspaces/state/venvs/cad/bin/python rigs/2a-d3300-eq5/cad/guider.py   # → cad/out/stl/

The finder's eyepiece has a male thread (29.4 over the crests, 1.0 pitch) that screws into the
tube (28.8 over the crests inside). Both fit M30×1: an internal M30×1 thread measures ~28.9 at
its crests. Printed threads come out fat on the outside and tight on the inside, so each ring
set steps the size; print them, try them, and set the sizes below from the one that fits.

- male rings (`male_29.2` …): screw into the finder tube, for the camera housing's nose.
- female rings (`female_29.7` …): screw onto the eyepiece's thread, for its storage cap.

Every ring's size is engraved on its top. Print flat, 0.12–0.16 mm layers. The thread flanks
overhang 60° from vertical (ISO profile); 1 mm pitch threads print fine like that.
"""
import sys
from pathlib import Path

from bd_warehouse.thread import IsoThread
from build123d import Align, Cylinder, Pos, Text, export_stl, extrude

OUT = Path(__file__).parent / "out"

# measured on the finder (2026-11-07, calipers)
TUBE_CREST = 28.8                      # tube's internal thread, over its crests
EYEPIECE_MAJOR = 29.4                  # eyepiece's external thread, over its crests (plastic)

PITCH = 1.0
MALE_SIZES = (29.2, 29.5, 29.8)        # major Ø of the printed external thread (nominal 30);
                                       # 29.8 is the tight end: its root clears the tube crest by 0.04/side
FEMALE_SIZES = (29.7, 29.9, 30.1)      # major Ø of the printed internal thread (crest = major − 1.08)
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
    for name, shp in parts().items():
        export_stl(shp, str(OUT / "stl" / f"{name}.stl"))
        print(f"{name}: {shp.volume / 1000:.1f} cm³")


if __name__ == "__main__" and "--no-export" not in sys.argv:
    main()
