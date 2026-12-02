#!/usr/bin/env python3
"""Focus aid for the Pi camera: a sharpness score for the middle of the frame, over and over.

Run it on the Pi with the camera aimed at something far away (more than ~50 m is infinity for the
3 mm lens) and full of edges: a roof line, a mast, a treeline against the sky. Turn the focus knob
a tick or two between readings and stop where the score peaks. The score is relative: it only
compares turns with the same scene and light.

    python3 tools/focus.py                 # every ~2 s until Ctrl-C
    python3 tools/focus.py --frames 3      # average 3 frames per reading (steadier, slower)
    python3 tools/focus.py --shutter 2000  # fixed 2 ms exposure, gain 1: no exposure drift

Nothing else may hold the camera: stop webcamd (OctoPi) or indiserver first.
Standard library only, like mountd. Uses rpicam-still / libcamera-still (Bookworm/Bullseye
libcamera stack) or raspiyuv (legacy stack), whichever is installed. It grabs a 640 × 480 crop
from the centre of the sensor at its native resolution, luma only, so no image library is needed.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

W, H = 640, 480                    # multiples of 64 and 16: no row padding in the raw output
SENSOR = (3280, 2464)              # IMX219 (camera v2.1)


def roi():
    """Normalised x, y, w, h of a native-resolution crop in the middle of the sensor."""
    w, h = W / SENSOR[0], H / SENSOR[1]
    return f"{(1 - w) / 2:.4f},{(1 - h) / 2:.4f},{w:.4f},{h:.4f}"


def command(out, shutter=None, settle=1.0):
    for tool in ("rpicam-still", "libcamera-still"):
        if shutil.which(tool):
            # --mode: the full-resolution sensor mode, so the crop is native pixels (libcamera
            # would otherwise pick a 2x2 binned mode for a 640 x 480 output and halve the detail).
            # Each reading is a new process: with automatic exposure, give it time to settle;
            # with a fixed shutter (µs) and gain 1 every frame is exposed alike and can be immediate.
            exp = (["--shutter", str(shutter), "--gain", "1", "--immediate"] if shutter
                   else ["-t", str(int(settle * 1000))])
            return [tool, "-n", "--mode", f"{SENSOR[0]}:{SENSOR[1]}", *exp, "--encoding", "yuv420",
                    "--roi", roi(), "--width", str(W), "--height", str(H), "-o", out]
    if shutil.which("raspiyuv"):
        return ["raspiyuv", "-n", "-t", "800", "-y", "-roi", roi(), "-w", str(W), "-h", str(H), "-o", out]
    sys.exit("no rpicam-still, libcamera-still or raspiyuv found")


def grab(cmd, out):
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        sys.exit(f"{cmd[0]} failed:\n{r.stderr.decode(errors='replace')[-800:]}")
    with open(out, "rb") as f:
        y = f.read(W * H)                                  # the luma plane comes first
    if len(y) < W * H:
        sys.exit(f"{cmd[0]} wrote {len(y)} bytes, expected at least {W * H}")
    return y


def sharpness(y):
    """Variance of the Laplacian over the crop, divided by the mean brightness squared so a change
    in exposure doesn't look like a change in focus."""
    n, s, s2, total = 0, 0.0, 0.0, 0
    for r in range(1, H - 1):
        up, row, dn = y[(r - 1) * W:r * W], y[r * W:(r + 1) * W], y[(r + 1) * W:(r + 2) * W]
        total += sum(row)
        for c in range(1, W - 1):
            v = 4 * row[c] - row[c - 1] - row[c + 1] - up[c] - dn[c]
            s += v
            s2 += v * v
            n += 1
    mean = total / ((H - 2) * W)
    if mean < 5:
        return 0.0, mean
    var = s2 / n - (s / n) ** 2
    return var / (mean * mean) * 1000, mean


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--frames", type=int, default=1, help="frames averaged per reading")
    ap.add_argument("--shutter", type=int, help="fixed exposure in µs at gain 1 (e.g. 2000 in daylight); "
                    "steadier scores than automatic exposure")
    ap.add_argument("--settle", type=float, default=1.0, help="seconds of automatic exposure before each frame")
    a = ap.parse_args()
    fd, out = tempfile.mkstemp(suffix=".yuv", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    os.close(fd)
    cmd = command(out, a.shutter, a.settle)
    print(f"using {cmd[0]}; Ctrl-C to stop. Turn the knob between readings.\n")
    best = 0.0
    try:
        while True:
            t = time.monotonic()
            scores = [sharpness(grab(cmd, out)) for _ in range(a.frames)]
            score = sum(s for s, _ in scores) / len(scores)
            mean = scores[-1][1]
            best = max(best, score)
            bar = "#" * int(40 * score / best) if best else ""
            note = "  too dark" if mean < 5 else "  clipping?" if mean > 230 else ""
            print(f"{score:8.2f}  best {best:8.2f}  {bar:<40s}  ({time.monotonic() - t:.1f} s){note}", flush=True)
    except KeyboardInterrupt:
        print()
    finally:
        os.unlink(out)


if __name__ == "__main__":
    main()
