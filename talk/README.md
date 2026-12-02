# Pecha kucha: tinyscope (20 × 20 s)

Open `index.html` in a browser (works offline; the fonts fall back to system
fonts without a network). Press **F** for full screen, **space** to start.
Every slide advances itself after 20 s; the background is the real stack of
the 13 Nov 2026 session, one more 20 s frame per slide.

Keys: space or click = start/pause · ← → = previous/next (restarts the 20 s)
· Home = back to slide 1 · N = speaker notes · F = full screen · `#7` in the
URL opens slide 7.

`bg/` is generated (not committed). One rig fills the slide; two to four
share it as 2 × 2 quadrants (top left, top right, bottom left, bottom right,
in the order given). Each rig: any number of frames, spread over the 20 slides
(40 × 10 s gives 20 s per slide), raw Bayer from raspistill JPEGs or FITS from Ekos, optional darks,
and a crop (fractions x,y,w,h of the frame) that keeps edges and glow out:

    python make_stack.py bg \
        --rig tinyscope '../images/images/tracked_0[1-9].jpg,../images/images/tracked_1?.jpg,../images/images/tracked_20.jpg' \
        --crop tinyscope 0.02,0.16,0.83,0.62

    python make_stack.py bg --rig tinyscope 'tiny/*.fits' --darks tinyscope 'tiny/darks/*.fits' \
        --rig kamera 'cam/*.fits' --rig eq5 'eq5/*.fits' --rig lx200 'lx/*.fits'

Needs numpy, pillow, scipy (and astropy for FITS). The log prints the star
residual per frame (should stay around 1 px) and the colour gains.
`BLACK_SIGMA` at the top sets how much grain shows: higher = darker sky.

Picture credits: [CREDITS.md](CREDITS.md).
