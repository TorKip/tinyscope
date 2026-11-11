# Rig 2a: D3300 + 70–300 on the EQ5

*2026-11-07. A step between rig 1 (tinyscope) and rig 2 (Z6) on the
[rig ladder](../../docs/rig-ladder.md): a camera I rarely use, so the EQ5, its control and
guiding can be tried without tying up the Z6.*

| | |
|---|---|
| Camera | Nikon D3300: APS-C, 3.9 µm pixels, 12-bit raw, 30 s max without Bulb |
| Lens | 70–300 zoom; at 300 mm f/5.6: 53 mm aperture, 2.7″/px, field 4.5 × 3.0° |
| Mount | EQ5 GoTo: INDI EQMod, over the SynScan WiFi adapter (UDP 11880) or an EQDIR cable |
| Shutter | wired shutter cable (have one); INDI gphoto's external shutter port for subs > 30 s |
| Guider | old Vimicro webcam (0ac8:3420, 640×480) without its lens, behind a 50 mm / 180 mm finder |

## Hypotheses

**Unguided first.** Typical EQ5 periodic error (±15″ over the ~10 min worm turn) drifts at
most ~0.16″/s, so a star stays within one pixel for ~25 s at 200 mm and ~17 s at 300 mm.
*Prediction:* round stars in ≤ 20 s subs at 300 mm, worse in a few at the worm's steep part;
no Bulb needed (≤ 30 s, USB only). *Test:* drift and PE from the mount benchmarks.

**Then guided.** *Prediction:* the webcam guider (est. 4.3–6.4″/px, 1.6–2.4× the imaging
scale) holds ~1–2″ RMS on bright stars, and subs of minutes work. Its exposure may not
reach past ~1/15 s (the camera only offers 15/30 fps), so the open question is how faint
a guide star it can find. *Test:* limiting magnitude of the guider; guide RMS from Ekos.

## CAD

    /workspaces/state/venvs/cad/bin/python rigs/2a-d3300-eq5/cad/guider.py        # → cad/out/stl/
    /workspaces/state/venvs/cad/bin/python rigs/2a-d3300-eq5/cad/test_guider.py   # ~45 s

The finder belongs to someone else, so nothing printed may damage it: PLA is softer than
the metal, and every fit is tried on a test print first.

| Part | Qty | Print as | Notes |
|---|---|---|---|
| `male_29.1`, `male_29.3`, `male_29.5` | 1 each | flange down, 0.08–0.12 mm layers | M29.5×0.75 test: screw into the finder tube by hand |
| `female_29.6`, `female_29.8`, `female_30.0` | 1 each | flat, same | M29.5×0.75 test: screw onto the eyepiece's thread by hand |

The ring that screws in smoothly without wobble sets the size for the camera housing
(male) and the eyepiece cap (female). Size engraved on each ring's top.

Still to come: the camera housing (M29.5×0.75 nose, body for the Ø27.5 sensor board and the
main board, cable slot with a lid) and the eyepiece cap.

## Measurements

Finder (2026-11-07): 50 mm aperture, 180 mm focal length; crosshair in the eyepiece.
Eyepiece male thread 29.4 over the crests; tube's internal thread 28.8 over its crests.
Pitch ~0.7 by calipers (2026-11-09). Taken as M29.5×0.75, which adapter makers list for the
Sky-Watcher 9×50 finder (nominal 29.5 over the male crests, 28.69 over the internal ones).

The first test rings were M30×1, and none fit: the printed threads looked coarser than the
finder's and bound after about a turn. The two diameters had already ruled it out: a male
thread and its nut's crests overlap by 1.08 × pitch on the diameter, 1.08 for a 1.0 pitch,
but 29.4 − 28.8 is only 0.6. `test_guider.py` now checks this; it rules out pitches above
~0.8 but can't tell 0.75 from 0.7 or 0.6, which the crest count has to settle. Of those prints, male 29.2 in
female 29.7 screwed together best (all bound in the end), so this printer wants ≥ 0.5 between
a printed male and female on the diameter.

Webcam: lens M12 (11.9 over the crests; pitch not measured, 0.5 is the standard) in a standard holder (base 13.2 × 13.2 × 4, screws 18 mm apart),
sensor package 11.5 × 11.5, sensor board round Ø27.5, at right angles on the main board
(two oblong holes 20 mm apart). USB wires soldered to pads 5V, D−, D+, GND.

Owed: pitch over 11 crests, i.e. 10 pitches (7.5 mm if 0.75, 7.0 if 0.7), depth of the tube's internal thread (the test rings have 6 mm; if one stops before
its flange seats, the thread may just be too long, not the wrong size), main board width and length behind the sensor board (with the cable), where the
sensor board's flat edge is, holder face → sensor depth (lens out), focal plane depth in
the finder with the eyepiece out (paper screen, daylight, never the Sun), the eyepiece's
body for the cap.
