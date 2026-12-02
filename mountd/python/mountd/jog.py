"""Jog the real mount by hand from the keyboard, inside cable limits, and poke the IMU and servo.

A quick first tool for the first hardware test (2026-11-02), not mountd's GPIO back-end (slice 7):
it drives the pins directly and keeps its own position file. Run it on the Pi over ssh:

    cd mountd/python && python3 -m mountd.jog          # real pins (needs RPi.GPIO)
    python3 -m mountd.jog --fake                       # no hardware: pins and IMU are pretend

The steppers have no encoders and the mount no endstops, so the position is dead reckoning: the
steps counted since home. The count is saved to a file during and after every move, so it
survives a restart, but it is only true while no step was missed and nobody turned an axis.

Before home is set, each axis may move at most UNHOMED_BUDGET from where the tool started.
Home = camera along the polar axis (Dec 90°) with the cables untwisted (RA 0°). After that the
README's cable limits apply: RA ±150° from home, Dec −35°…100°.

Python 3.9 on purpose: the Pi runs OctoPi on Bullseye.
"""
import argparse
import json
import os
import select
import sys
import termios
import time
import tty

from mountd.sky import HALF_STEPS_PER_TURN

STEPS_PER_DEGREE = HALF_STEPS_PER_TURN / 360          # ≈ 56.6 half-steps per degree of axis
PINS = {"ra": (6, 12, 13, 19), "dec": (16, 26, 20, 21)}   # BCM numbers = header pins 31 32 33 35 / 36 37 38 40
SERVO_PIN = 18
HALF_STEP = ((1, 0, 0, 0), (1, 1, 0, 0), (0, 1, 0, 0), (0, 1, 1, 0),
             (0, 0, 1, 0), (0, 0, 1, 1), (0, 0, 0, 1), (1, 0, 0, 1))
LIMITS = {"ra": (-150.0, 150.0), "dec": (-35.0, 100.0)}   # degrees, once homed (README, trade-off 8)
HOME = {"ra": 0.0, "dec": 90.0}
UNHOMED_BUDGET = 90.0                                  # ± degrees per axis from the start, before home
SIZES = {"1": 0.5, "2": 2.0, "3": 10.0, "4": 45.0}
SAVE_EVERY = 100                                       # steps (~1.8°) between saves during a move
STATE_FILE = os.path.expanduser("~/.tinyscope/jog.json")


class Axis:
    """One axis's step count and limits. sign = +1 when the motor's forward step moves the axis
    east (RA) or north (Dec); flip it if the readout goes the wrong way."""

    def __init__(self, name, steps=0, sign=1, phase=0):
        self.name, self.steps, self.sign, self.phase = name, steps, sign, phase

    def degrees(self, homed):
        """Where the axis is: on the sky once homed, otherwise degrees from the start."""
        moved = self.sign * self.steps / STEPS_PER_DEGREE
        return HOME[self.name] + moved if homed else moved

    def limits(self, homed):
        return LIMITS[self.name] if homed else (-UNHOMED_BUDGET, UNHOMED_BUDGET)

    def clamp(self, delta, homed):
        """How far a move of delta degrees may go before it would cross a limit (same sign, maybe 0)."""
        low, high = self.limits(homed)
        here = self.degrees(homed)
        return max(low - here, min(high - here, delta))

    def to_dict(self):
        return {"steps": self.steps, "sign": self.sign, "phase": self.phase}


class State:
    """Everything that must survive a restart, saved atomically to a JSON file."""

    def __init__(self, path=STATE_FILE):
        self.path = path
        self.axes = {"ra": Axis("ra"), "dec": Axis("dec")}
        self.homed = False
        self.moving = None              # while a move runs: {"axis", "degrees"}; set on disk too
        self.saved_at = None

    @classmethod
    def load(cls, path=STATE_FILE):
        state = cls(path)
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            return state
        for name in ("ra", "dec"):
            state.axes[name] = Axis(name, **data["axes"][name])
        state.homed = data["homed"]
        state.moving = data.get("moving")
        state.saved_at = data.get("saved_at")
        return state

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        data = {"axes": {n: a.to_dict() for n, a in self.axes.items()}, "homed": self.homed,
                "moving": self.moving, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)       # a power cut leaves the old file or the new one, never half

    def set_home(self):
        for axis in self.axes.values():
            axis.steps = 0
        self.homed = True
        self.save()

    def forget(self):
        """The mount may have moved: start again from 'here', unhomed. Signs and phases are kept."""
        for axis in self.axes.values():
            axis.steps = 0
        self.homed = False
        self.moving = None
        self.save()


class RealPins:
    """RPi.GPIO, BCM numbering. All eight step pins go low at once: GPIO6 has a boot pull-up.

    servo=False leaves the servo pin alone: mountd --gpio runs next to the INDI cap driver,
    which claims that pin for each move (with rpi-lgpio a pin claimed by one process is busy
    for every other)."""

    def __init__(self, servo=True):
        import RPi.GPIO as GPIO          # imported here so --fake runs on the Mac
        self.GPIO = GPIO
        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        for pins in PINS.values():
            GPIO.setup(list(pins), GPIO.OUT, initial=GPIO.LOW)
        if servo:
            GPIO.setup(SERVO_PIN, GPIO.OUT, initial=GPIO.LOW)

    def write(self, pins, levels):
        self.GPIO.output(list(pins), list(levels))

    def servo(self, angle, hold=0.8):
        """Software PWM (jittery, fine for a test), then stop pulsing so it doesn't hum."""
        pwm = self.GPIO.PWM(SERVO_PIN, 50)
        pulse_ms = 0.6 + 1.8 * angle / 180       # 0.6…2.4 ms; widen only if 180° falls short
        pwm.start(pulse_ms / 20 * 100)
        time.sleep(hold)
        pwm.stop()

    def close(self):
        for pins in PINS.values():
            self.write(pins, (0, 0, 0, 0))
        self.GPIO.cleanup()


class FakePins:
    def __init__(self):
        self.writes = []

    def write(self, pins, levels):
        self.writes.append((pins, tuple(levels)))

    def servo(self, angle, hold=0.8):
        self.writes.append(("servo", angle))

    def close(self):
        pass


def read_imu(fake=False, samples=20):
    """BMI160 accelerometer over I²C (stdlib only): the mean gravity vector in g, board axes."""
    if fake:
        return 0.0, 0.5, 0.866
    import fcntl
    I2C_SLAVE = 0x0703
    fd = os.open("/dev/i2c-1", os.O_RDWR)
    try:
        for address in (0x68, 0x69):
            fcntl.ioctl(fd, I2C_SLAVE, address)
            try:
                os.write(fd, bytes([0x00]))
                if os.read(fd, 1)[0] == 0xD1:        # CHIP_ID
                    break
            except OSError:
                continue
        else:
            raise OSError("no BMI160 at 0x68 or 0x69 (check wiring; CS to 3.3 V if i2cdetect is empty)")
        os.write(fd, bytes([0x7E, 0x11]))            # CMD: accelerometer to normal mode
        time.sleep(0.05)
        total = [0.0, 0.0, 0.0]
        for _ in range(samples):
            os.write(fd, bytes([0x12]))              # DATA_ACC_X low byte; X, Y, Z follow
            raw = os.read(fd, 6)
            for i in range(3):
                total[i] += int.from_bytes(raw[2 * i:2 * i + 2], "little", signed=True) / 16384  # ±2 g
            time.sleep(0.01)
        return tuple(v / samples for v in total)
    finally:
        os.close(fd)


class Jogger:
    def __init__(self, state, pins, delay=0.002, stop_requested=lambda: False):
        self.state, self.pins, self.delay = state, pins, delay
        self.stop_requested = stop_requested

    def move(self, name, degrees):
        """Move one axis by up to `degrees`, clamped to its limits. Returns (degrees moved, note)."""
        axis = self.state.axes[name]
        allowed = axis.clamp(degrees, self.state.homed)
        note = "" if abs(allowed - degrees) < 1e-9 else "limit: clamped from %+.1f°" % degrees
        steps = round(abs(allowed) * STEPS_PER_DEGREE)
        if steps == 0:
            return 0.0, note or "nothing to do"
        forward = (allowed > 0) == (axis.sign > 0)      # motor direction for this sky direction
        start = axis.steps
        self.state.moving = {"axis": name, "degrees": round(allowed, 2)}
        self.state.save()
        try:
            for done in range(1, steps + 1):
                if self.stop_requested():
                    note = "stopped by a key"
                    break
                axis.phase = (axis.phase + (1 if forward else -1)) % 8
                axis.steps += 1 if forward else -1
                self.pins.write(PINS[name], HALF_STEP[axis.phase])
                time.sleep(self.delay)
                if done % SAVE_EVERY == 0:
                    self.state.save()
        finally:
            self.pins.write(PINS[name], (0, 0, 0, 0))   # coils off: the gearbox holds, nothing heats
            self.state.moving = None
            self.state.save()
        return axis.sign * (axis.steps - start) / STEPS_PER_DEGREE, note


HELP = """keys:  a/d  RA west/east     w/s  Dec north/south     1-4  step 0.5° 2° 10° 45°
       h    set home here (camera along the polar axis, cables untwisted)
       r    reverse an axis (if its readout goes the wrong way)
       i    IMU gravity      [ ] \\  servo 0° / 180° / 90°      ?  help     q  quit
       any key stops a move"""


def status(state, size):
    homed = state.homed
    parts = []
    for name in ("ra", "dec"):
        axis = state.axes[name]
        low, high = axis.limits(homed)
        here = axis.degrees(homed)
        parts.append("%s %+7.2f° (room %+.0f/%+.0f)" % (name.upper(), here, low - here, high - here))
    where = "homed" if homed else "NOT homed, degrees from start"
    return "  ".join(parts) + "   step %g°   [%s]" % (size, where)


class Keys:
    """Single key presses from the terminal, without Enter."""

    def __enter__(self):
        self.fd = sys.stdin.fileno()
        self.old = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)
        return self

    def __exit__(self, *exc):
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def get(self):
        return sys.stdin.read(1)

    def pressed(self):
        """A key waiting? Consumes it."""
        if select.select([sys.stdin], [], [], 0)[0]:
            sys.stdin.read(1)
            return True
        return False


def ask(keys, question):
    print(question + " [y/N] ", end="", flush=True)
    answer = keys.get()
    print(answer)
    return answer.lower() == "y"


def startup(state, keys):
    """Decide whether the saved position can be trusted."""
    if state.saved_at is None:
        print("No saved position: starting unhomed, ±%g° per axis from here." % UNHOMED_BUDGET)
        state.save()
        return
    if state.moving:
        print("The last session ended DURING a move (%s %+g°). The count was saved every %d steps,"
              % (state.moving["axis"], state.moving["degrees"], SAVE_EVERY))
        print("so it may be up to ~%.1f° short of where the axis really stopped."
              % (SAVE_EVERY / STEPS_PER_DEGREE))
        state.moving = None
    print("Saved position from %s:" % state.saved_at)
    print("  " + status(state, 0))
    if ask(keys, "Has anyone turned the mount since (or are you unsure)?"):
        state.forget()
        print("Forgotten: unhomed from here. Jog to home and press h.")
    else:
        state.save()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake", action="store_true", help="no hardware: pretend pins and IMU")
    parser.add_argument("--delay", type=float, default=0.002,
                        help="seconds per half-step (default 0.002 = 500/s ≈ 8.8°/s at the axis)")
    parser.add_argument("--state", default=STATE_FILE, help="position file (default %(default)s)")
    args = parser.parse_args(argv)

    pins = FakePins() if args.fake else RealPins()     # drives all step pins low first thing
    state = State.load(args.state)
    size = SIZES["2"]
    try:
        with Keys() as keys:
            startup(state, keys)
            jogger = Jogger(state, pins, args.delay, stop_requested=keys.pressed)
            print(HELP)
            print(status(state, size))
            moves = {"a": ("ra", -1), "d": ("ra", 1), "w": ("dec", 1), "s": ("dec", -1)}
            while True:
                key = keys.get()
                if key in moves:
                    name, direction = moves[key]
                    _, note = jogger.move(name, direction * size)
                    if note:
                        print("  " + note)
                elif key in SIZES:
                    size = SIZES[key]
                elif key == "h":
                    if ask(keys, "Camera along the polar axis and cables untwisted: set home here?"):
                        state.set_home()
                elif key == "r":
                    print("reverse which axis? a = RA, w = Dec ", end="", flush=True)
                    which = {"a": "ra", "w": "dec"}.get(keys.get())
                    print()
                    if which:
                        axis = state.axes[which]
                        axis.sign = -axis.sign      # the count is the motor's truth; only its meaning flips
                        state.save()
                        print("  %s reversed" % which.upper())
                elif key == "i":
                    try:
                        x, y, z = read_imu(args.fake)
                        print("  IMU g: x %+.3f  y %+.3f  z %+.3f  |g| %.3f" % (x, y, z, (x*x + y*y + z*z) ** 0.5))
                    except OSError as e:
                        print("  IMU: %s" % e)
                elif key in "[]\\":
                    angle = {"[": 0, "]": 180, "\\": 90}[key]
                    pins.servo(angle)
                    print("  servo %d°" % angle)
                elif key == "?":
                    print(HELP)
                elif key == "q":
                    break
                else:
                    continue
                print(status(state, size))
    finally:
        pins.close()
        state.save()


if __name__ == "__main__":
    main()
