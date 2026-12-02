"""Build the 20 progressive stacks that form the pecha kucha background.

Slide k shows, for each rig, the mean of its frames 1..k (one 20 s frame per
slide). One rig fills the slide; two to four rigs share it as 2 x 2 quadrants
(top left, top right, bottom left, bottom right, in the order given).

Per rig:
- Frames are read linear: the raw Bayer block raspistill appends to its JPEGs
  (IMX219, RAW10, BGGR), FITS from Ekos (Bayer by BAYERPAT, mono or RGB), or
  any other image Pillow reads (already processed, so less good). Bayer data
  is binned 2 x 2 into one RGB pixel ("superpixel"), which is plenty for a
  slide. Optional darks are averaged and subtracted.
- Hot pixels are found in the per-pixel median of all frames (stars drift, the
  hot pixels don't) and replaced before registration, so they don't smear.
- Registration: ~60 stars tracked frame to frame, a cubic polynomial fit per
  frame (an affine fit left up to 25 px on tinyscope: the 62 degree lens
  distorts the drifting field). Works for untracked frames too.
- Colour: background neutralised, then the channels scaled so the median star
  is white (the raw sensor is green-heavy).
- Stretch: one white point and one asinh curve from the full stack, but the
  black point follows each stack's own noise. The sky stays equally dark;
  what changes is that the grain fades and fainter stars appear.

Needs numpy, pillow, scipy (and astropy for FITS):
    python make_stack.py bg --rig tinyscope \\
        '../images/images/tracked_0[1-9].jpg,../images/images/tracked_1?.jpg,../images/images/tracked_20.jpg' \\
        --crop tinyscope 0.02,0.16,0.83,0.62
    python make_stack.py bg --rig tinyscope 'tiny/*.fits' --darks tinyscope 'tiny/dark*.fits' \\
        --rig kamera 'cam/*.fits' --rig eq5 'eq5/*.fits' --rig lx200 'lx/*.fits'
"""
import argparse
import glob
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

SLIDES = 20
OUT = (1920, 1080)
BLACK_SIGMA = 1.5     # black point in units of each stack's own sky noise
MAX_W = 1640          # working width cap (IMX219 binned is 1640 x 1232)


# ---------- reading ----------

def bin_bayer(raw, pattern):
    """2 x 2 superpixel debayer: RGGB/BGGR/GRBG/GBRG -> half-size RGB."""
    h, w = raw.shape[0] // 2 * 2, raw.shape[1] // 2 * 2
    raw = raw[:h, :w].astype(np.float32)
    pos = [(0, 0), (0, 1), (1, 0), (1, 1)]
    chans = {"R": [], "G": [], "B": []}
    for ch, (y, x) in zip(pattern, pos):
        chans[ch].append(raw[y::2, x::2])
    return np.stack([np.mean(chans[c], axis=0) for c in "RGB"], -1)


def read_rpi_raw(path):
    """Raw block raspistill --raw appends to the JPEG: 'BRCM' + 32 KiB header,
    then RAW10 rows (4 px in 5 bytes) padded to 4128 bytes, 2480 rows."""
    d = Path(path).read_bytes()
    i = d.rfind(b"BRCM")
    if i < 0 or b"imx219" not in d[i:i + 64]:
        return None
    a = np.frombuffer(d[i + 32768:], np.uint8)
    a = a[: 4128 * 2480].reshape(2480, 4128)[:2464, :4100].astype(np.uint16).reshape(2464, 820, 5)
    px = np.empty((2464, 820, 4), np.uint16)
    for k in range(4):
        px[..., k] = (a[..., k] << 2) | ((a[..., 4] >> (2 * k)) & 3)
    raw = px.reshape(2464, 3280).astype(np.float32) - 64        # black level
    return bin_bayer(raw, "BGGR") / (1023 - 64)


def read_fits(path):
    from astropy.io import fits
    with fits.open(path) as hdul:
        hdu = next(h for h in hdul if h.data is not None)
        data, hdr = hdu.data.astype(np.float32), hdu.header
    if data.ndim == 3:                                           # (3, h, w)
        return np.moveaxis(data, 0, -1) / (255 if data.max() <= 255 else 65535)
    pat = str(hdr.get("BAYERPAT", "")).strip().upper()
    data = data / (1023 if data.max() <= 1023 else 4095 if data.max() <= 4095 else 65535)
    if pat in ("RGGB", "BGGR", "GRBG", "GBRG"):
        return bin_bayer(data, pat)
    return np.repeat(data[..., None], 3, -1)


def read_frame(path):
    p = str(path).lower()
    if p.endswith((".fit", ".fits", ".fts")):
        img = read_fits(path)
    else:
        img = read_rpi_raw(path) if p.endswith((".jpg", ".jpeg")) else None
        if img is None:
            img = np.asarray(Image.open(path).convert("RGB"), np.float32) / 255
    if img.shape[1] > MAX_W:                                     # area average down
        f = int(np.ceil(img.shape[1] / MAX_W))
        h, w = img.shape[0] // f * f, img.shape[1] // f * f
        img = img[:h, :w].reshape(h // f, f, w // f, f, 3).mean((1, 3))
    return img


# ---------- registration ----------

def starmap(lum, fixed):
    """Stars only: the per-pixel median of all frames holds sky, glow and hot
    pixels but not the (drifting) stars; subtract it and smooth."""
    return ndimage.gaussian_filter(np.clip(lum - fixed, 0, None), 1.5)


def pick_stars(sm, fixed, n=60, margin=40):
    """The n brightest peaks, away from the edges and from glow (where the
    sky itself is bright, faint fixed structure fools the tracker)."""
    peaks = sm == ndimage.maximum_filter(sm, 31)
    peaks[:margin] = peaks[-margin:] = False
    peaks[:, :margin] = peaks[:, -margin:] = False
    sky = ndimage.uniform_filter(fixed, 51)
    peaks &= sky < np.median(sky) + 3 * np.median(np.abs(sky - np.median(sky))) * 1.4826
    ys, xs = np.nonzero(peaks & (sm > 0))
    order = np.argsort(sm[ys, xs])[::-1][:n]
    return [(ys[i], xs[i]) for i in order]


def follow(sm, stars, prev, win=10):
    """Predict each star from its last step, then centroid near the guess."""
    out = []
    for (y, x), (py, px) in zip(stars, prev):
        if np.isnan(y):
            out.append((np.nan, np.nan))
            continue
        gy, gx = int(round(2 * y - py)), int(round(2 * x - px))
        y0, x0 = max(gy - win, 0), max(gx - win, 0)
        patch = sm[y0:gy + win + 1, x0:gx + win + 1]
        if patch.size == 0 or patch.max() <= 0:
            out.append((np.nan, np.nan))
            continue
        my, mx = np.unravel_index(np.argmax(patch), patch.shape)
        sub = patch[max(my - 2, 0):my + 3, max(mx - 2, 0):mx + 3]
        sy, sx = np.mgrid[: sub.shape[0], : sub.shape[1]]
        w = sub.sum() + 1e-12
        out.append((y0 + max(my - 2, 0) + (sy * sub).sum() / w,
                    x0 + max(mx - 2, 0) + (sx * sub).sum() / w))
    return out


def poly_terms(pts, scale, cubic):
    y, x = (pts / scale).T
    t = [np.ones_like(x), y, x]
    if cubic:
        t += [y * y, x * y, x * x, y**3, y * y * x, y * x * x, x**3]
    return np.stack(t, -1)


def warp_onto(img, ref_pts, pts):
    """Polynomial fit from reference pixels to this frame's pixels (cubic with
    enough stars, else affine), then resample onto the reference grid."""
    cubic = len(pts) >= 25
    scale = max(img.shape[:2])
    A = poly_terms(ref_pts, scale, cubic)
    keep = np.ones(len(pts), bool)
    for _ in range(2):
        C, *_ = np.linalg.lstsq(A[keep], pts[keep], rcond=None)
        resid = np.linalg.norm(A @ C - pts, axis=1)
        keep = resid < max(3 * np.median(resid[keep]), 1.5)
    yy, xx = np.mgrid[: img.shape[0], : img.shape[1]].astype(np.float32)
    coords = (poly_terms(np.c_[yy.ravel(), xx.ravel()], scale, cubic) @ C).T.reshape(2, *img.shape[:2])
    out = np.stack([ndimage.map_coordinates(img[..., c], coords, order=1, cval=np.nan)
                    for c in range(3)], -1)
    return out, resid[keep]


# ---------- calibration and stretch ----------

def background(img):
    """Smooth sky per channel (gradient, glow), ignoring stars."""
    f = 16
    small = img[::f, ::f]
    bg = np.stack([ndimage.median_filter(np.nan_to_num(small[..., c], nan=np.nanmedian(small[..., c])), 9)
                   for c in range(3)], -1)
    bg = ndimage.gaussian_filter(bg, (2, 2, 0))
    return ndimage.zoom(bg, (img.shape[0] / bg.shape[0], img.shape[1] / bg.shape[1], 1), order=1)


def star_gains(flat, n=150):
    """Channel gains that make the median star white."""
    lum = flat.mean(-1)
    sm = ndimage.gaussian_filter(np.nan_to_num(lum), 1.5)
    noise = np.nanmedian(np.abs(lum - np.nanmedian(lum))) * 1.4826
    peaks = (sm == ndimage.maximum_filter(sm, 15)) & (sm > 8 * noise)
    ys, xs = np.nonzero(peaks)
    ys, xs = ys[(ys > 5) & (ys < lum.shape[0] - 5)], xs[(ys > 5) & (ys < lum.shape[0] - 5)]
    sel = (xs > 5) & (xs < lum.shape[1] - 5)
    ys, xs = ys[sel], xs[sel]
    order = np.argsort(sm[ys, xs])[::-1][5:5 + n]               # skip the brightest (clipped)
    flux = np.array([np.nansum(flat[y - 3:y + 4, x - 3:x + 4], axis=(0, 1)) for y, x in zip(ys[order], xs[order])])
    flux = flux[(flux > 0).all(1)]
    ratios = np.median(flux / flux[:, 1:2], axis=0)             # R/G, 1, B/G
    print(f"  {len(flux)} stars, R/G {ratios[0]:.2f}  B/G {ratios[2]:.2f}")
    return 1 / ratios


def stack_rig(name, pattern, darks, crop, tile):
    paths = sorted({p for part in pattern.split(',') for p in glob.glob(part)})
    if not paths:
        raise SystemExit(f"{name}: no frames match {pattern}")
    n = len(paths)
    marks = {max(1, round(k * n / SLIDES)) for k in range(1, SLIDES + 1)}
    print(f"{name}: {n} frames")
    dark = np.mean([read_frame(p) for p in sorted(glob.glob(darks))], 0) if darks else 0

    # two passes, so 40+ frames fit in memory: luminance only for the median
    fixed = np.median([(read_frame(p) - dark).mean(-1) for p in paths], 0)
    hot = (fixed - ndimage.median_filter(fixed, 5)) > 6 * np.median(np.abs(np.diff(fixed, axis=1)))
    print(f"  {hot.sum()} hot pixels")

    first = prev = stars = None
    total, sums, counts = None, {}, None
    for j, p in enumerate(paths, 1):
        fr = read_frame(p) - dark
        for c in range(3):                                        # patch hot pixels
            fr[..., c][hot] = ndimage.median_filter(fr[..., c], 3)[hot]
        sm = starmap(fr.mean(-1), np.where(hot, fr.mean(-1), fixed))
        if first is None:
            first = prev = stars = pick_stars(sm, fixed)
            warped, resid = fr, np.zeros(1)
        else:
            new = np.array(follow(sm, stars, prev), float)
            step = new - np.array(stars, float)
            off = np.linalg.norm(step - np.nanmedian(step, 0), axis=1)
            new[~(off < 3)] = np.nan                              # lost or jumped to a neighbour
            prev, stars = stars, [tuple(v) for v in new]
            ok = ~np.isnan(np.array(stars, float)).any(1)
            warped, resid = warp_onto(fr, np.array(first, float)[ok], np.array(stars, float)[ok])
        print(f"  {Path(p).name}: residual median {np.median(resid):.1f} px, worst {resid.max():.1f}", flush=True)
        valid = ~np.isnan(warped)
        total = np.where(valid, warped, 0) if total is None else total + np.where(valid, warped, 0)
        counts = valid.astype(np.float32) if counts is None else counts + valid
        if j in marks:
            sums[j] = (total.copy(), counts.copy())

    full = total / np.maximum(counts, 1)
    full[counts < n] = np.nan                                     # edges not covered by every frame
    bg = background(full)
    gains = star_gains(full - bg)
    flat = (full - bg) * gains
    white = np.nanpercentile(flat.mean(-1), 99.95)

    h, w = full.shape[:2]
    if crop:
        fx, fy, fw, fh = crop
        x0, y0, cw, ch = int(fx * w), int(fy * h), int(fw * w), int(fh * h)
    else:                                                         # centre 16:9, 90% of what fits
        cw = int(min(w, h * tile[0] / tile[1]) * 0.9)
        ch = int(cw * tile[1] / tile[0])
        x0, y0 = (w - cw) // 2, (h - ch) // 2

    # slide k uses frames 1..m(k): 40 x 10 s gives two frames (20 s) per slide
    tiles = []
    for k in range(1, SLIDES + 1):
        s, c = sums[max(1, round(k * n / SLIDES))]
        d = (s / np.maximum(c, 1) - bg) * gains
        lum = d.mean(-1)
        # colour noise: the gains amplify R and B grain, so smooth the colour
        # (difference from luminance) but keep the luminance sharp
        chroma = np.nan_to_num(d - lum[..., None])
        d = lum[..., None] + ndimage.gaussian_filter(chroma, (2, 2, 0))
        # this stack's own noise, measured locally: glow and vignetting make
        # some parts of the frame noisier than others
        dev = np.abs(np.nan_to_num(lum - np.nanmedian(lum)))
        sigma = ndimage.gaussian_filter(np.minimum(dev, 5 * np.median(dev)), 40) * 1.25
        black = (BLACK_SIGMA * sigma)[..., None]
        x = np.clip((d - black) / (white - black), 0, 1)
        x = np.arcsinh(x * 60) / np.arcsinh(60)
        x = np.nan_to_num(x[y0:y0 + ch, x0:x0 + cw])
        tiles.append(Image.fromarray((x * 255).astype(np.uint8)).resize(tile, Image.LANCZOS))
    return tiles


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--rig", nargs=2, action="append", metavar=("NAME", "GLOBS"), required=True,
                    help="frames: one or more globs separated by commas, sorted by name; any number, spread over the 20 slides")
    ap.add_argument("--darks", nargs=2, action="append", metavar=("NAME", "GLOB"), default=[])
    ap.add_argument("--crop", nargs=2, action="append", metavar=("NAME", "X,Y,W,H"), default=[],
                    help="crop as fractions of the frame (default: centred 16:9)")
    a = ap.parse_args()
    if len(a.rig) > 4:
        raise SystemExit("at most four rigs")
    darks, crops = dict(a.darks), {k: tuple(map(float, v.split(","))) for k, v in a.crop}
    single = len(a.rig) == 1
    tile = OUT if single else (OUT[0] // 2, OUT[1] // 2)
    per_rig = [stack_rig(n, g, darks.get(n), crops.get(n), tile) for n, g in a.rig]

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    gap = 0 if single else 4
    for k in range(SLIDES):
        slide = Image.new("RGB", OUT, (0, 0, 0))
        for q, tiles in enumerate(per_rig):
            x, y = (0, 0) if single else ((q % 2) * tile[0], (q // 2) * tile[1])
            t = tiles[k] if single else tiles[k].crop((gap // 2, gap // 2, tile[0] - gap // 2, tile[1] - gap // 2))
            slide.paste(t, (x + (0 if single else gap // 2), y + (0 if single else gap // 2)))
        slide.save(out / f"stack{k + 1:02d}.jpg", quality=84)
    print("wrote", out)


if __name__ == "__main__":
    main()
