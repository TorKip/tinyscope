"""The real mount: two 28BYJ-48s on the Pi's GPIO, behind the same methods as FakeMount.

A first cut so KStars can drive the hardware (2026-11-11), ahead of the full slices 5 and 7.
One thread steps both axes towards a target, at most one half-step per axis every `delay`
seconds (0.002 s ≈ 8.8°/s, the jog tool's speed):

- after a GoTo or sync the target is fixed on the sky (RA, Dec), so the RA axis tracks at the
  sidereal rate as a side effect: one half-step every ~4.2 s;
- before that, and after park, the target is fixed to the mount (hour angle, Dec): no tracking;
- the arrow buttons move the target at the chosen rate.

Position comes from jog.py's state file (~/.tinyscope/jog.json): the steps since home, the
axis signs and the coil phases. So: home the mount with `python3 -m mountd.jog` first, quit
it, then start `python3 -m mountd --gpio`. Never run both at once.

Mechanical → sky: the RA axis at its home angle (0°) points at the hour angle `ha0`, which is
0 (the meridian) until the first sync sets it. Dec beyond 90° (allowed up to 100°) looks over
the pole: sky Dec = 180° − Dec, hour angle + 12 h. GoTos always pick the side with Dec ≤ 90°.

Python 3.9 (OctoPi on Bullseye).
"""
import logging
import threading
import time

from . import jog
from .fake import RATES
from .site import Site
from .sky import hour_angle

log = logging.getLogger("mountd.gpio")

SPD = jog.STEPS_PER_DEGREE
SLEW_THRESHOLD = 10          # half-steps behind the target that count as slewing, not tracking


class NotReady(Exception):
    """The saved position can't be trusted: home with the jog tool first."""


class GpioMount:
    def __init__(self, site=None, pins=None, state=None, delay=0.002,
                 sleep=time.sleep, clock=time.monotonic, start=True):
        self.site = site if site is not None else Site()
        self.state = state if state is not None else jog.State.load()
        if not self.state.homed:
            raise NotReady("not homed: run `python3 -m mountd.jog`, jog to home, press h, quit")
        if self.state.moving:
            raise NotReady("the last run stopped during a move: run `python3 -m mountd.jog` "
                           "to check the position")
        self.pins = pins if pins is not None else jog.RealPins(servo=False)   # the cap driver owns the servo
        self.delay, self.sleep, self.clock = delay, sleep, clock
        self.lock = threading.RLock()
        self.ha0, self.dec_off = 0.0, 0.0
        self.rate = RATES["centering"]
        self._moving = {"ra": 0, "dec": 0}
        self._last = clock()
        ra_deg, dec_mech = self._axis_degrees()
        self.target = ("ha", self.ha0 - ra_deg / 15, dec_mech + self.dec_off)   # hold still
        self._unsaved = 0
        self._coils_on = {"ra": False, "dec": False}
        self._running = True
        self.thread = None
        if start:
            self.thread = threading.Thread(target=self._run, name="steppers", daemon=True)
            self.thread.start()

    # --- geometry ---

    def _axis_degrees(self):
        a = self.state.axes
        return a["ra"].degrees(True), a["dec"].degrees(True)

    def _sky_from_axes(self, ra_deg, dec_mech):
        ha = self.ha0 - ra_deg / 15
        dec = dec_mech + self.dec_off
        if dec > 90:                                     # over the pole
            dec, ha = 180 - dec, ha + 12
        return (self.site.lst() - ha) % 24, dec

    def _axes_for(self, ha, dec):
        """(RA axis degrees, Dec axis degrees) that point at hour angle `ha`, Dec `dec`."""
        ha_rel = (ha - self.ha0 + 12) % 24 - 12
        return -ha_rel * 15, dec - self.dec_off

    def _target_axes(self):
        kind, a, dec = self.target
        ha = hour_angle(a, self.site.lst()) if kind == "ra" else a
        return self._axes_for(ha, dec)

    def _refusal(self, ra_deg, dec_mech):
        low, high = jog.LIMITS["ra"]
        if not low <= ra_deg <= high:
            return "Outside the RA cable limits"
        low, high = jog.LIMITS["dec"]
        if not low <= dec_mech <= high:
            return "Below the Dec limit"
        return None

    # --- the FakeMount interface ---

    def position(self):
        with self.lock:
            return self._sky_from_axes(*self._axis_degrees())

    def slew(self, ra, dec):
        with self.lock:
            self._moving = {"ra": 0, "dec": 0}
            reason = self._refusal(*self._axes_for(hour_angle(ra, self.site.lst()), dec))
            if reason:
                log.warning("GoTo %.4fh %+.3f° refused: %s", ra, dec, reason)
                return reason
            self.target = ("ra", ra, dec)
            log.info("GoTo %.4fh %+.3f°", ra, dec)
            return None

    def sync(self, ra, dec):
        """Make the current axes mean (ra, dec), then hold and track it."""
        with self.lock:
            ra_deg, dec_mech = self._axis_degrees()
            if dec_mech > 90:                            # synced over the pole: keep the geometry
                dec, ra = 180 - dec, (ra + 12) % 24
            self.ha0 = hour_angle(ra, self.site.lst()) + ra_deg / 15
            self.dec_off = dec - dec_mech
            self.target = ("ra", ra, dec)
            log.info("sync %.4fh %+.3f°: ha0 %+.4fh, dec offset %+.3f°", ra, dec, self.ha0, self.dec_off)

    def set_rate(self, name):
        with self.lock:
            self.rate = RATES[name]

    def move(self, axis, direction):
        with self.lock:
            self._settle_target()                        # start from where the mount really is
            self._moving[axis] = direction

    def stop(self, axis):
        with self.lock:
            self._moving[axis] = 0
            self._settle_target(axis)

    def abort(self):
        with self.lock:
            self._moving = {"ra": 0, "dec": 0}
            self._settle_target()

    def park(self):
        with self.lock:
            self._moving = {"ra": 0, "dec": 0}
            self.target = ("ha", self.ha0, 90.0 + self.dec_off)   # RA axis home, Dec 90: no tracking

    def is_slewing(self):
        with self.lock:
            return max(abs(d) for d in self._behind().values()) > SLEW_THRESHOLD

    def close(self):
        self._running = False
        if self.thread:
            self.thread.join(timeout=2)
        with self.lock:
            self.state.moving = None
            self.state.save()
        self.pins.close()

    # --- stepping ---

    def _settle_target(self, axis=None):
        """Put the target (one axis or both) where the mount is now, keeping its kind."""
        kind, a, dec = self.target
        ra, sky_dec = self.position()
        ra_deg, dec_mech = self._axis_degrees()
        here_ha = self.ha0 - ra_deg / 15
        if axis in (None, "ra"):
            a = ra if kind == "ra" else here_ha
        if axis in (None, "dec"):
            dec = dec_mech + self.dec_off
        self.target = (kind, a, dec)

    def _behind(self):
        """Half-steps each axis still has to go (in the motor's own count)."""
        want = dict(zip(("ra", "dec"), self._target_axes()))
        out = {}
        for name, degrees in want.items():
            axis = self.state.axes[name]
            low, high = jog.LIMITS[name]
            degrees = max(low, min(high, degrees))       # tracking into a limit stops there
            want_steps = round(axis.sign * (degrees - jog.HOME[name]) * SPD)
            out[name] = want_steps - axis.steps
        return out

    def _nudge_target(self):
        """The arrow buttons: move the target at the current rate."""
        now = self.clock()
        dt, self._last = now - self._last, now
        if not any(self._moving.values()):
            return
        kind, a, dec = self.target
        degrees = self.rate * dt
        if self._moving["ra"]:                           # east = smaller hour angle = larger RA
            a += self._moving["ra"] * degrees / 15 * (1 if kind == "ra" else -1)
            if kind == "ra":
                a %= 24
        dec += self._moving["dec"] * degrees
        self.target = (kind, a, dec)

    def step_once(self):
        """One pass of the loop: at most one half-step per axis. Returns True if any axis moved."""
        with self.lock:
            self._nudge_target()
            behind = self._behind()
            moved = False
            for name, diff in behind.items():
                axis = self.state.axes[name]
                if diff == 0:
                    if self._coils_on[name]:
                        self.pins.write(jog.PINS[name], (0, 0, 0, 0))   # the gearbox holds
                        self._coils_on[name] = False
                    continue
                forward = diff > 0
                axis.phase = (axis.phase + (1 if forward else -1)) % 8
                axis.steps += 1 if forward else -1
                self.pins.write(jog.PINS[name], jog.HALF_STEP[axis.phase])
                self._coils_on[name] = True
                self._unsaved += 1
                moved = True
            slewing = max(abs(d) for d in behind.values()) > SLEW_THRESHOLD
            self.state.moving = {"axis": "both", "degrees": 0} if slewing else None
            if self._unsaved >= jog.SAVE_EVERY or (self._unsaved and not moved):
                self.state.save()
                self._unsaved = 0
            return moved

    def _run(self):
        while self._running:
            try:
                moved = self.step_once()
            except Exception:                            # keep the motors safe, say why
                log.exception("stepper loop failed; coils off")
                for pins in jog.PINS.values():
                    self.pins.write(pins, (0, 0, 0, 0))
                self._running = False
                return
            self.sleep(self.delay if moved else 0.05)
