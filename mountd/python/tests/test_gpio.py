"""GpioMount on fake pins, a fake clock and a fake sky: GoTo, tracking, limits, sync, moves."""
import tempfile
import unittest

from mountd import jog
from mountd.gpio import GpioMount, NotReady, SPD


class FakeSite:
    def __init__(self):
        self.t = 0.0                       # LST in hours

    def lst(self):
        return self.t


def homed_state():
    state = jog.State(tempfile.mktemp(suffix=".json"))
    state.homed = True
    return state


def mount(state=None, site=None):
    return GpioMount(site or FakeSite(), pins=jog.FakePins(), state=state or homed_state(), start=False)


def run(m, passes=100000):
    for _ in range(passes):
        if not m.step_once():
            return
    raise AssertionError("never arrived")


class GpioMountTest(unittest.TestCase):
    def test_refuses_unhomed(self):
        state = jog.State(tempfile.mktemp())
        with self.assertRaises(NotReady):
            GpioMount(FakeSite(), pins=jog.FakePins(), state=state, start=False)

    def test_starts_at_the_pole_and_holds_still(self):
        m = mount()
        self.assertAlmostEqual(m.position()[1], 90.0)
        self.assertFalse(m.step_once())

    def test_goto_arrives_within_a_step(self):
        m = mount()
        self.assertIsNone(m.slew(22.0, 45.0))              # hour angle +2 h: west
        self.assertTrue(m.is_slewing())
        run(m)
        ra, dec = m.position()
        self.assertAlmostEqual(ra, 22.0, delta=1.5 / SPD / 15)
        self.assertAlmostEqual(dec, 45.0, delta=1.5 / SPD)
        self.assertFalse(m.is_slewing())
        self.assertIsNone(m.state.moving)

    def test_tracking_moves_ra_west_one_step_per_sidereal_step(self):
        site = FakeSite()
        m = mount(site=site)
        m.slew(0.0, 30.0)
        run(m)
        before = m.state.axes["ra"].steps
        site.t += 1.0                                      # one sidereal hour: 15°
        run(m)
        self.assertAlmostEqual(abs(m.state.axes["ra"].steps - before), 15 * SPD, delta=1)
        self.assertAlmostEqual(m.position()[0], 0.0, delta=1.5 / SPD / 15)

    def test_goto_outside_limits_is_refused(self):
        m = mount()
        self.assertIsNotNone(m.slew(0.0, -50.0))           # below Dec −35
        self.assertIsNotNone(m.slew(13.0, 0.0))            # hour angle −11 h: past RA −150°
        self.assertFalse(m.step_once())

    def test_sync_redefines_the_sky_and_tracks_there(self):
        m = mount()
        m.slew(23.0, 40.0)
        run(m)
        m.sync(23.5, 41.0)
        ra, dec = m.position()
        self.assertAlmostEqual(ra, 23.5, places=6)
        self.assertAlmostEqual(dec, 41.0, places=6)
        self.assertFalse(m.step_once())                    # already there

    def test_arrow_moves_dec_north(self):
        t = [0.0]
        m = GpioMount(FakeSite(), pins=jog.FakePins(), state=homed_state(), start=False, clock=lambda: t[0])
        m.slew(0.0, 30.0)
        run(m)
        m.set_rate("find")                                 # 1°/s
        m.move("dec", 1)
        t[0] += 2.0
        run(m)
        m.stop("dec")
        self.assertAlmostEqual(m.position()[1], 32.0, delta=2 / SPD)

    def test_position_survives_in_the_state_file(self):
        state = homed_state()
        m = mount(state=state)
        m.slew(1.0, 20.0)
        run(m)
        again = jog.State.load(state.path)
        self.assertEqual(again.axes["dec"].steps, state.axes["dec"].steps)
        self.assertIsNone(again.moving)


if __name__ == "__main__":
    unittest.main()
