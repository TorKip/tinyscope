"""The lens cap: its state file, the command line, and the INDI dust-cap conversation Ekos has."""
import io
import json
import os
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET

from mountd import cap as capmod
from mountd.cap import CLOSED_DEG, OPEN_DEG, Cap, FakeServo
from mountd.indi_cap import DUSTCAP_INTERFACE, Driver, run


def parse(text):
    """The driver's output as a list of elements."""
    return list(ET.fromstring("<stream>%s</stream>" % text))


def switches(e):
    return {s.get("name"): s.text for s in e}


class CapTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "cap.json")
        self.servo = FakeServo()
        self.cap = Cap(self.servo, self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_unknown_until_first_command(self):
        self.assertEqual(self.cap.state, "unknown")

    def test_close_and_open_move_to_the_ends(self):
        self.cap.move("closed")
        self.cap.move("open")
        self.assertEqual(self.servo.angles, [CLOSED_DEG, OPEN_DEG])
        self.assertEqual(self.cap.state, "open")

    def test_moves_even_when_the_file_says_it_is_there(self):
        self.cap.move("closed")
        self.cap.move("closed")
        self.assertEqual(len(self.servo.angles), 2)

    def test_angles_come_from_the_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            json.dump({"state": "open", "closed_deg": 7, "open_deg": 175}, f)
        self.cap.move("closed")
        self.assertEqual(self.servo.angles, [7])
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"state": "closed", "closed_deg": 7, "open_deg": 175})

    def test_a_move_cut_short_leaves_moving(self):
        class Unplugged(FakeServo):
            def move(self, angle, seconds=0):
                raise OSError("power cut")
        cap = Cap(Unplugged(), self.path)
        with self.assertRaises(OSError):
            cap.move("open")
        self.assertEqual(cap.state, "moving")

    def test_rejects_other_states(self):
        with self.assertRaises(ValueError):
            self.cap.move("ajar")

    def test_command_line(self):
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            capmod.main(["close", "--fake", "--state", self.path])
        self.assertIn("cap closed", out.getvalue())
        self.assertEqual(self.cap.state, "closed")


class DriverTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "cap.json")
        self.servo = FakeServo()
        self.cap = Cap(self.servo, self.path)
        self.out = io.StringIO()
        self.driver = Driver(self.cap, self.out)

    def tearDown(self):
        self.dir.cleanup()

    def say(self, text):
        """Send one element from 'Ekos' and return what the driver answered."""
        self.out.seek(0)
        self.out.truncate()
        self.driver.handle(ET.fromstring(text))
        return parse(self.out.getvalue())

    def connect(self):
        return self.say('<newSwitchVector device="tinyscope Cap" name="CONNECTION">'
                        '<oneSwitch name="CONNECT">On</oneSwitch></newSwitchVector>')

    def park(self, which):
        return self.say('<newSwitchVector device="tinyscope Cap" name="CAP_PARK">'
                        '<oneSwitch name="%s">On</oneSwitch></newSwitchVector>' % which)

    def test_get_properties_announces_a_dust_cap(self):
        out = self.say('<getProperties version="1.7"/>')
        names = [e.get("name") for e in out]
        self.assertEqual(names, ["CONNECTION", "DRIVER_INFO"])     # CAP_PARK waits for connect
        info = {t.get("name"): t.text for t in out[1]}
        self.assertEqual(int(info["DRIVER_INTERFACE"]), DUSTCAP_INTERFACE)

    def test_other_devices_are_ignored(self):
        self.assertEqual(self.say('<getProperties version="1.7" device="pylibcamera Main"/>'), [])

    def test_connect_defines_cap_park(self):
        out = self.connect()
        self.assertEqual(out[0].tag, "setSwitchVector")
        self.assertEqual(switches(out[0])["CONNECT"], "On")
        park = [e for e in out if e.tag == "defSwitchVector"][0]
        self.assertEqual(park.get("name"), "CAP_PARK")
        self.assertEqual(park.get("state"), "Idle")                # never commanded = unknown

    def test_park_closes_busy_then_ok(self):
        self.connect()
        out = [e for e in self.park("PARK") if e.tag == "setSwitchVector"]
        self.assertEqual([e.get("state") for e in out], ["Busy", "Ok"])
        self.assertEqual(switches(out[-1]), {"PARK": "On", "UNPARK": "Off"})   # = parked for Ekos
        self.assertEqual(self.servo.angles, [CLOSED_DEG])
        self.assertEqual(self.cap.state, "closed")

    def test_unpark_opens(self):
        self.connect()
        out = [e for e in self.park("UNPARK") if e.tag == "setSwitchVector"]
        self.assertEqual(switches(out[-1]), {"PARK": "Off", "UNPARK": "On"})
        self.assertEqual(self.servo.angles, [OPEN_DEG])

    def test_no_moves_before_connect(self):
        self.park("PARK")
        self.assertEqual(self.servo.angles, [])

    def test_a_failed_move_is_alert(self):
        def broken(angle, seconds=0):
            raise OSError("GPIO busy")
        self.servo.move = broken
        self.connect()
        with self.assertLogs("indi_cap", "ERROR"):
            out = [e for e in self.park("PARK") if e.tag == "setSwitchVector"]
        self.assertEqual(out[-1].get("state"), "Alert")

    def test_disconnect_removes_cap_park(self):
        self.connect()
        out = self.say('<newSwitchVector device="tinyscope Cap" name="CONNECTION">'
                       '<oneSwitch name="DISCONNECT">On</oneSwitch></newSwitchVector>')
        self.assertIn("delProperty", [e.tag for e in out])

    def test_a_command_line_change_reaches_ekos(self):
        self.connect()
        Cap(FakeServo(), self.path).move("open")                   # python3 -m mountd.cap open
        self.out.seek(0)
        self.out.truncate()
        self.driver.poll()
        out = [e for e in parse(self.out.getvalue()) if e.tag == "setSwitchVector"]
        self.assertEqual(switches(out[0]), {"PARK": "Off", "UNPARK": "On"})
        self.out.seek(0)
        self.out.truncate()
        self.driver.poll()
        self.assertEqual(self.out.getvalue(), "")                  # once, not every second


class StreamTest(unittest.TestCase):
    """The way indiserver really talks: bare elements on stdin, split anywhere."""

    def test_elements_split_across_reads(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            driver = Driver(Cap(FakeServo(), os.path.join(d, "cap.json")), out)
            r, w = os.pipe()
            reader = os.fdopen(r)
            t = threading.Thread(target=run, args=(driver, reader))
            t.start()
            msg = ('<getProperties version="1.7"/>\n<newSwitchVector device="tinyscope Cap" '
                   'name="CONNECTION"><oneSwitch name="CONNECT">On</oneSwitch></newSwitchVector>\n'
                   '<newSwitchVector device="tinyscope Cap" name="CAP_PARK">'
                   '<oneSwitch name="PARK">On</oneSwitch></newSwitchVector>')
            for i in range(0, len(msg), 7):
                os.write(w, msg[i:i + 7].encode())
            os.close(w)
            t.join(5)
            reader.close()
            self.assertFalse(t.is_alive())
            out_elements = parse(out.getvalue())
            last = [e for e in out_elements if e.get("name") == "CAP_PARK"][-1]
            self.assertEqual((last.get("state"), switches(last)["PARK"]), ("Ok", "On"))


if __name__ == "__main__":
    unittest.main()
