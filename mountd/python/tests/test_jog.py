"""The jog tool's safety: limits before and after home, the position file, interrupted moves."""
import json
import os
import tempfile
import unittest

from mountd.jog import (HALF_STEP, PINS, SAVE_EVERY, STEPS_PER_DEGREE, UNHOMED_BUDGET, FakePins,
                        Jogger, State)


class JogTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "jog.json")
        self.state = State(self.path)
        self.pins = FakePins()
        self.jogger = Jogger(self.state, self.pins, delay=0)

    def tearDown(self):
        self.dir.cleanup()

    def test_unhomed_moves_stop_at_the_budget(self):
        moved, note = self.jogger.move("ra", 45)
        self.assertAlmostEqual(moved, 45, delta=0.02)
        moved, note = self.jogger.move("ra", 100)
        self.assertAlmostEqual(moved, UNHOMED_BUDGET - 45, delta=0.02)
        self.assertIn("limit", note)
        self.assertEqual(self.jogger.move("ra", 1)[0], 0.0)

    def test_homed_dec_limits_are_the_readmes(self):
        self.state.set_home()
        self.assertAlmostEqual(self.jogger.move("dec", 45)[0], 10, delta=0.02)      # 90 → 100
        self.assertAlmostEqual(self.jogger.move("dec", -200)[0], -135, delta=0.02)  # 100 → −35

    def test_homed_ra_limit_is_150_either_way(self):
        self.state.set_home()
        self.assertAlmostEqual(self.jogger.move("ra", -400)[0], -150, delta=0.02)

    def test_reversing_flips_the_meaning_not_the_count(self):
        self.jogger.move("dec", 10)
        steps = self.state.axes["dec"].steps
        self.state.axes["dec"].sign = -1
        self.assertEqual(self.state.axes["dec"].steps, steps)
        self.assertAlmostEqual(self.state.axes["dec"].degrees(False), -10, delta=0.02)
        self.assertAlmostEqual(self.jogger.move("dec", 5)[0], 5, delta=0.02)   # still obeys the key

    def test_the_position_survives_a_restart(self):
        self.state.set_home()
        self.jogger.move("ra", 30)
        again = State.load(self.path)
        self.assertTrue(again.homed)
        self.assertEqual(again.axes["ra"].steps, self.state.axes["ra"].steps)
        self.assertEqual(again.axes["ra"].phase, self.state.axes["ra"].phase)
        self.assertIsNone(again.moving)

    def test_a_stopped_move_keeps_the_steps_it_made(self):
        calls = iter(range(10**6))
        self.jogger.stop_requested = lambda: next(calls) >= 250
        moved, note = self.jogger.move("ra", 45)
        self.assertEqual(self.state.axes["ra"].steps, 250)
        self.assertAlmostEqual(moved, 250 / STEPS_PER_DEGREE)
        self.assertIn("stopped", note)

    def test_a_power_cut_mid_move_leaves_a_recent_count_and_a_flag(self):
        class PowerCut(Exception):
            pass
        made = []
        def pins_write(pins, levels):
            if any(levels):
                made.append(1)
                if len(made) == 2 * SAVE_EVERY + 30:
                    raise PowerCut
        self.pins.write = pins_write
        # A power cut skips the finally block too, so look at the file as the last save left it.
        saved = []
        real_save = self.state.save
        def save():
            real_save()
            with open(self.path) as f:
                saved.append(json.load(f))
        self.state.save = save
        with self.assertRaises(PowerCut):
            self.jogger.move("ra", 45)
        on_disk = saved[-2]                       # [-1] is the finally block's, which a cut skips
        self.assertEqual(on_disk["moving"], {"axis": "ra", "degrees": 45.0})
        self.assertEqual(on_disk["axes"]["ra"]["steps"], 2 * SAVE_EVERY)

    def test_coils_are_off_after_every_move(self):
        self.jogger.move("dec", 2)
        self.assertEqual(self.pins.writes[-1], (PINS["dec"], (0, 0, 0, 0)))
        self.assertIn(self.pins.writes[-2][1], HALF_STEP)


if __name__ == "__main__":
    unittest.main()
