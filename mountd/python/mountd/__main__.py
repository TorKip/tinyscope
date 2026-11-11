"""python3 -m mountd --fake|--gpio [--host 127.0.0.1] [--port 4030] [--record session.txt] [-v]"""
import argparse
import asyncio
import logging

from .fake import FakeMount
from .server import Server
from .site import Site


def main():
    p = argparse.ArgumentParser(prog="mountd", description="tinyscope's mount daemon (LX200 over TCP)")
    p.add_argument("--fake", action="store_true", help="a simulated mount that moves instantly")
    p.add_argument("--gpio", action="store_true", help="the real steppers on the Pi (home with mountd.jog first)")
    p.add_argument("--delay", type=float, default=0.002, help="--gpio: seconds per half-step (0.002 ≈ 8.8°/s)")
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to accept clients from the network")
    p.add_argument("--port", type=int, default=4030, help="4030 is SkySafari's default for LX200 over Wi-Fi")
    p.add_argument("--record", metavar="FILE", help="append every exchange in the conversation-test format")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if args.fake == args.gpio:
        p.error("choose one: --fake or --gpio")
    site = Site()
    if args.gpio:
        from .gpio import GpioMount, NotReady
        try:
            mount = GpioMount(site, delay=args.delay)
        except NotReady as e:
            p.error(str(e))
    else:
        mount = FakeMount()
    record = open(args.record, "a") if args.record else None
    try:
        asyncio.run(Server(mount, record, site=site).serve(args.host, args.port))
    except KeyboardInterrupt:
        pass
    finally:
        if record:
            record.close()
        if args.gpio:
            mount.close()


if __name__ == "__main__":
    main()
