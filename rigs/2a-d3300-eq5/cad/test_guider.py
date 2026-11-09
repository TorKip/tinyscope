"""Checks for guider.py.   /workspaces/state/venvs/cad/bin/python rigs/2a-d3300-eq5/cad/test_guider.py"""
import math
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bd_warehouse.thread import IsoThread  # noqa: E402
from build123d import Pos  # noqa: E402
import guider as g  # noqa: E402

PARTS = g.parts()
CREST = 1.0825 * g.PITCH            # ISO: internal crest Ø = major − 1.0825 P
ENGAGE = 0.1                        # least thread overlap per side that still holds


def every_ring_is_one_valid_solid():
    bad = [n for n, s in PARTS.items() if not s.is_valid or len(s.solids()) != 1]
    assert not bad, bad


def rings_lie_flat():
    """Bottom at z 0 with a full face there: male = flange, female = the nut's end."""
    bad = [n for n, s in PARTS.items() if abs(s.bounding_box().min.Z) > 1e-6
           or max(f.area for f in s.faces() if abs(f.center().Z) < 1e-6 and f.normal_at().Z < -0.99) < 200]
    assert not bad, bad


def no_overhang_past_the_thread_flanks():
    """Nothing faces down more steeply than the ISO flanks (60° from vertical), bar the bed face.
    Faces under 0.5 mm² are ignored: the internal thread leaves ~0.05 mm² slivers where its root
    meets the bore, one per turn."""
    bad = []
    for n, shp in PARTS.items():
        for f in shp.faces():
            c = f.center()
            if c.Z > 0.01 and f.area > 0.5 and f.normal_at(c).Z < -0.87:
                bad.append(f"{n}: face at z {c.Z:.2f}, {f.area:.1f} mm², normal z {f.normal_at(c).Z:.2f}")
    assert not bad, "\n      ".join(bad[:10])


def check_catches_a_ledge():
    ledge = g.male_ring(29.5) + g.cyl(g.RING_OD / 2, 5, 6)      # a lip in mid-air over the thread
    bad = [f for f in ledge.faces() if f.center().Z > 0.01 and f.area > 0.5 and f.normal_at(f.center()).Z < -0.87]
    assert bad, "a flat ledge at z 5 passed"


def male_rings_fit_the_measured_tube():
    """Crests reach past the tube's crests (they engage), roots stay inside them (they go in).
    No margin on the root on purpose: the largest size is the tight end of the set."""
    bad = []
    for d in g.MALE_SIZES:
        root = 2 * IsoThread(major_diameter=d, pitch=g.PITCH, length=1, external=True).min_radius
        if (d - g.TUBE_CREST) / 2 < ENGAGE or root >= g.TUBE_CREST:
            bad.append(f"male {d}: engages {(d - g.TUBE_CREST) / 2:.2f}/side, root {root:.2f} vs tube crest {g.TUBE_CREST}")
    assert not bad, bad


def female_rings_fit_the_measured_eyepiece():
    """Crests reach inside the eyepiece's crests (engage), major clears them (it goes on)."""
    bad = []
    for d in g.FEMALE_SIZES:
        crest = d - CREST
        if (g.EYEPIECE_MAJOR - crest) / 2 < ENGAGE or d <= g.EYEPIECE_MAJOR:
            bad.append(f"female {d}: engages {(g.EYEPIECE_MAJOR - crest) / 2:.2f}/side, major vs eyepiece {g.EYEPIECE_MAJOR}")
    assert not bad, bad


def every_ring_carries_its_label():
    """The engraving cuts something, and stays on the flat annulus: 0.3 clear of the thread's
    major Ø and of the ring's outside."""
    bad = []
    for kind, mk, sizes in (("male", g.male_ring, g.MALE_SIZES), ("female", g.female_ring, g.FEMALE_SIZES)):
        for d in sizes:
            cut = mk(d, labelled=False).volume - PARTS[f"{kind}_{d:.1f}"].volume
            if not 0.3 < cut < 20:
                bad.append(f"{kind} {d}: label cuts {cut:.2f} mm³")
            rs = [math.hypot(v.X, v.Y) for v in g.label(f"{d:.1f}", g.label_radius(d), 0).vertices()]
            if min(rs) < d / 2 + 0.3 or max(rs) > g.RING_OD / 2 - 0.3:
                bad.append(f"{kind} {d}: label spans r {min(rs):.2f}–{max(rs):.2f}, "
                           f"annulus {d / 2:.2f}–{g.RING_OD / 2:.2f}")
    assert not bad, bad


def mesh(male, female):
    """Least overlap (mm³) of the male thread in the female ring over one pitch of turn."""
    return min((male & Pos(0, 0, g.FLANGE + k * g.PITCH / 8) * female).volume for k in range(8))


def printed_pair_meshes():
    """The modelled threads screw together at 0.4 mm on the diameter (male 29.6 in female 30.0)."""
    m = g.male_ring(29.6)
    f = g.female_ring(30.0)
    v = mesh(m, f)
    assert v < 0.01, f"overlap {v:.2f} mm³ at best phase"


def check_catches_a_too_big_male():
    v = mesh(g.male_ring(30.6), g.female_ring(30.0))
    assert v > 1, f"male 30.6 in female 30.0 passed ({v:.2f} mm³)"


CHECKS = [every_ring_is_one_valid_solid, rings_lie_flat, every_ring_carries_its_label,
          no_overhang_past_the_thread_flanks, check_catches_a_ledge, male_rings_fit_the_measured_tube,
          female_rings_fit_the_measured_eyepiece, printed_pair_meshes, check_catches_a_too_big_male]

if __name__ == "__main__":
    failed = 0
    for c in CHECKS:
        name = c.__name__.replace("_", " ")
        try:
            c()
            print(f"ok   {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}\n      {e}" if isinstance(e, AssertionError) else f"FAIL {name}\n{traceback.format_exc()}")
    sys.exit(1 if failed else 0)
