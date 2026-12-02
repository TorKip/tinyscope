"""INDI dust-cap driver for the lens cap, so Ekos closes it for darks and opens it for lights.

indiserver starts a driver as a program and talks INDI XML with it over stdin/stdout; this is
that program, stdlib only. tools/pi-setup.sh installs a wrapper called `indi_tinyscope_cap`:

    indiserver -v indi_pylibcamera indi_tinyscope_cap

What Ekos needs (KStars capture/sequencejobstate.cpp, INDI indidustcapinterface.cpp):
- DRIVER_INFO with DRIVER_INTERFACE 512 (DUSTCAP_INTERFACE), so Ekos files it as a dust cap;
- CONNECTION, which Ekos switches on by itself;
- CAP_PARK with PARK/UNPARK. Parked = PARK on and state Ok. Before darks or bias Ekos parks the
  cap if it isn't parked; before lights it unparks it. Busy while moving, Alert on failure.

The cap's state lives in ~/.tinyscope/cap.json (mountd.cap), so `python3 -m mountd.cap open`
on the command line is noticed within POLL_S and passed on to Ekos.

    python3 -m mountd.indi_cap --fake     # try it by hand: type <getProperties version="1.7"/>
"""
import argparse
import logging
import os
import select
import sys
import time
import xml.etree.ElementTree as ET

from mountd.cap import STATE_FILE, Cap, FakeServo, RealServo

DEVICE = "tinyscope Cap"
DUSTCAP_INTERFACE = 1 << 9
POLL_S = 1.0
log = logging.getLogger("indi_cap")


def timestamp():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def xml(tag, children=(), text=None, **attrs):
    e = ET.Element(tag, {k: str(v) for k, v in attrs.items()})
    e.text = text
    e.extend(children)
    return e


class Driver:
    def __init__(self, cap, out, device=DEVICE):
        self.cap, self.out, self.device = cap, out, device
        self.connected = False
        self.shown = None              # cap state last sent to the client

    # -- output ------------------------------------------------------------------------------
    def send(self, element):
        self.out.write(ET.tostring(element, encoding="unicode") + "\n")
        self.out.flush()

    def message(self, text):
        self.send(xml("message", device=self.device, timestamp=timestamp(), message=text))

    def switches(self, kind, name, values, state, **attrs):
        """kind 'def' (with labels) or 'set'; values = [(element, label, on)]."""
        children = [xml(kind + "Switch", text="On" if on else "Off", name=n,
                        **({"label": label} if kind == "def" else {}))
                    for n, label, on in values]
        self.send(xml(kind + "SwitchVector", children, device=self.device, name=name, state=state,
                      timestamp=timestamp(), **attrs))

    def def_connection(self):
        self.switches("def", "CONNECTION", [("CONNECT", "Connect", self.connected),
                                            ("DISCONNECT", "Disconnect", not self.connected)],
                      "Ok" if self.connected else "Idle", label="Connection", group="Main Control",
                      perm="rw", rule="OneOfMany", timeout=60)

    def set_connection(self, state="Ok"):
        self.switches("set", "CONNECTION", [("CONNECT", "", self.connected),
                                            ("DISCONNECT", "", not self.connected)], state)

    def def_driver_info(self):
        texts = [("DRIVER_NAME", "Name", "tinyscope cap"), ("DRIVER_EXEC", "Exec", "indi_tinyscope_cap"),
                 ("DRIVER_VERSION", "Version", "1.0"), ("DRIVER_INTERFACE", "Interface", DUSTCAP_INTERFACE)]
        self.send(xml("defTextVector", [xml("defText", text=str(v), name=n, label=l) for n, l, v in texts],
                      device=self.device, name="DRIVER_INFO", label="Driver Info", group="General Info",
                      state="Idle", perm="ro", timeout=60, timestamp=timestamp()))

    def park_values(self, state):
        return [("PARK", "Park", state == "closed"), ("UNPARK", "Unpark", state == "open")]

    def park_state(self, state):
        return {"open": "Ok", "closed": "Ok", "moving": "Alert"}.get(state, "Idle")

    def def_park(self):
        state = self.cap.state
        self.switches("def", "CAP_PARK", self.park_values(state), self.park_state(state),
                      label="Dust Cover", group="Main Control", perm="rw", rule="OneOfMany", timeout=10)
        self.shown = state

    def set_park(self, state, vector_state=None):
        self.switches("set", "CAP_PARK", self.park_values(state), vector_state or self.park_state(state))
        self.shown = state

    # -- input -------------------------------------------------------------------------------
    def handle(self, e):
        if e.get("device") not in (None, self.device):
            return
        if e.tag == "getProperties":
            name = e.get("name")
            if name in (None, "CONNECTION"):
                self.def_connection()
            if name in (None, "DRIVER_INFO"):
                self.def_driver_info()
            if self.connected and name in (None, "CAP_PARK"):
                self.def_park()
        elif e.tag == "newSwitchVector":
            on = {s.get("name") for s in e if (s.text or "").strip() == "On"}
            if e.get("name") == "CONNECTION":
                self.connect("CONNECT" in on)
            elif e.get("name") == "CAP_PARK" and self.connected:
                if on & {"PARK", "UNPARK"}:
                    self.park("PARK" in on)

    def connect(self, on):
        if on == self.connected:
            self.set_connection()
            return
        self.connected = on
        self.set_connection()
        if on:
            self.def_park()
            self.message("cap is %s" % self.cap.state)
        else:
            self.send(xml("delProperty", device=self.device, name="CAP_PARK", timestamp=timestamp()))

    def park(self, close):
        target = "closed" if close else "open"
        self.set_park(target, "Busy")
        try:
            self.cap.move(target)
        except Exception as ex:          # the servo or the state file; Ekos stops on Alert
            log.exception("cap move failed")
            self.set_park(self.cap.state, "Alert")
            self.message("cap move failed: %s" % ex)
            return
        self.set_park(target)
        self.message("cap %s" % target)

    def poll(self):
        """Pass on a change made by `python3 -m mountd.cap` outside the driver."""
        if self.connected:
            state = self.cap.state
            if state != self.shown:
                self.set_park(state)
                self.message("cap is %s (changed outside Ekos)" % state)


def run(driver, stdin=sys.stdin):
    parser = ET.XMLPullParser(events=("start", "end"))
    parser.feed("<stream>")              # the server sends bare elements; give them one root
    depth, root = 0, None
    fd = stdin.fileno()
    while True:
        ready, _, _ = select.select([fd], [], [], POLL_S)
        if ready:
            data = os.read(fd, 4096)
            if not data:
                return                   # indiserver went away
            parser.feed(data.decode("utf-8", "replace"))
            for event, e in parser.read_events():
                if event == "start":
                    depth += 1
                    root = root if root is not None else e
                else:
                    depth -= 1
                    if depth == 1:       # a whole top-level element under <stream>
                        driver.handle(e)
                        root.remove(e)   # a night of commands mustn't pile up
        driver.poll()


def main(argv=None):
    p = argparse.ArgumentParser(prog="indi_tinyscope_cap", description=__doc__.splitlines()[0])
    p.add_argument("--fake", action="store_true", help="no servo: only the state file changes")
    p.add_argument("--state", default=STATE_FILE)
    args = p.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)   # stdout belongs to the protocol
    cap = Cap(FakeServo() if args.fake else RealServo(), args.state)
    run(Driver(cap, sys.stdout))


if __name__ == "__main__":
    main()
