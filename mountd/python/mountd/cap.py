"""The lens cap on the SG90 servo: open and close it by hand. The INDI cap driver uses this too.

    cd mountd/python
    python3 -m mountd.cap close          # or: open, status
    python3 -m mountd.cap close --fake   # no hardware

Mounting the cap: run `close` first, then press the arm onto the spline so the cap covers the
hood. That makes CLOSED_DEG the closed end by construction; open is the other end of the 180°
swing (cad/tinyscope.py, lens_cap). If the cap goes on a few degrees off, move the numbers in
~/.tinyscope/cap.json instead of re-seating it.

Nothing reports where the servo is, and it isn't pulsed between moves (software PWM makes it
hum and jitter), so its gears alone hold it. The state is the last command, saved in
~/.tinyscope/cap.json; turning the cap by hand makes it wrong until the next command. The pin is
claimed only during a move, so this command and the INDI driver can run at the same time; the
driver notices the file change and tells Ekos.
"""
import argparse
import json
import os
import sys
import time

SERVO_PIN = 18                 # BCM 18 = header pin 12 (docs/wiring.md); same as mountd.jog
CLOSED_DEG, OPEN_DEG = 0, 180
SWING_S = 0.8                  # pulse this long per move: the SG90 needs ~0.3 s for 60°, 180° in 0.8
STATE_FILE = os.path.expanduser("~/.tinyscope/cap.json")
STATES = ("open", "closed")


def pulse_ms(angle):
    """0.6…2.4 ms over 0…180°, as in mountd.jog; widen only if the swing falls short."""
    return 0.6 + 1.8 * angle / 180


class RealServo:
    """RPi.GPIO software PWM on one pin, claimed for the move and released after it. Released,
    the pin is an input with the Pi's default pull-down on GPIO18, so the servo sees a low line."""

    def move(self, angle, seconds=SWING_S):
        import RPi.GPIO as GPIO          # imported here so --fake and the tests run on the Mac
        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(SERVO_PIN, GPIO.OUT, initial=GPIO.LOW)
        try:
            pwm = GPIO.PWM(SERVO_PIN, 50)
            pwm.start(pulse_ms(angle) / 20 * 100)
            time.sleep(seconds)
            pwm.stop()
        finally:
            GPIO.cleanup(SERVO_PIN)


class FakeServo:
    def __init__(self):
        self.angles = []

    def move(self, angle, seconds=SWING_S):
        self.angles.append(angle)


class Cap:
    """The last commanded state, in a file: 'open', 'closed', 'moving' (a move was cut short, so
    nobody knows) or 'unknown' (never commanded)."""

    def __init__(self, servo, path=STATE_FILE):
        self.servo, self.path = servo, path

    def read(self):
        try:
            with open(self.path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        return {"state": data.get("state", "unknown"),
                "closed_deg": data.get("closed_deg", CLOSED_DEG),
                "open_deg": data.get("open_deg", OPEN_DEG)}

    @property
    def state(self):
        return self.read()["state"]

    def _write(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def move(self, target):
        """Always pulses, even if the file says it is there already: the file may be wrong."""
        if target not in STATES:
            raise ValueError("cap state must be open or closed, not %r" % target)
        data = self.read()
        data["state"] = "moving"
        self._write(data)
        self.servo.move(data["%s_deg" % target])
        data["state"] = target
        self._write(data)


def main(argv=None):
    p = argparse.ArgumentParser(prog="mountd.cap", description="open or close tinyscope's lens cap")
    p.add_argument("command", choices=("open", "close", "status"))
    p.add_argument("--fake", action="store_true", help="no hardware: only the state file changes")
    p.add_argument("--state", default=STATE_FILE, help="state file (default %(default)s)")
    args = p.parse_args(argv)
    cap = Cap(FakeServo() if args.fake else RealServo(), args.state)
    if args.command != "status":
        cap.move({"open": "open", "close": "closed"}[args.command])
    data = cap.read()
    print("cap %s (closed %s°, open %s°)" % (data["state"], data["closed_deg"], data["open_deg"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
