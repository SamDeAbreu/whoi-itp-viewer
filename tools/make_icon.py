"""Draw the ITP Viewer icon: an ice floe with a tethered profiler above banded ocean layers.

    python tools/make_icon.py

Writes icon/itp_viewer.png (1024 px), icon/itp_viewer.ico (16-256 px, for the .exe), and assets/favicon.ico
(browser tab). Drawn at 4x and downsampled for smooth edges.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
S = 1024          # output size of the master PNG
K = 4             # supersampling factor
N = S * K


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(len(a)))


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# cmocean "haline"-like ramp (fresh, dark blue at the surface -> salty, yellow-green at depth): the same
# colour story as the app's salinity sections
HALINE = [hexrgb(c) for c in ("#2a186c", "#14439c", "#0f6b9a", "#2a8f8a", "#4caf6f", "#94c955", "#d6e05a")]


def ramp(t):
    t = min(max(t, 0.0), 1.0) * (len(HALINE) - 1)
    i = min(int(t), len(HALINE) - 2)
    return lerp(HALINE[i], HALINE[i + 1], t - i)


def draw_master(bold: float = 1.0) -> Image.Image:
    """bold > 1 thickens the tether, profiler and buoy so they survive at 16-48 px."""
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    mask = Image.new("L", (N, N), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, N - 1, N - 1], radius=int(0.22 * N), fill=255)

    art = Image.new("RGBA", (N, N), (0, 0, 0, 255))
    d = ImageDraw.Draw(art)

    # Polar night sky: vertical gradient
    sky_top, sky_bot = hexrgb("#0b1220"), hexrgb("#1b3150")
    horizon = int(0.36 * N)
    for y in range(horizon):
        d.line([(0, y), (N, y)], fill=lerp(sky_top, sky_bot, y / horizon))

    # Ocean: wavy contour bands, like a filled time-depth section
    bands = 7
    water_top = int(0.355 * N)
    for x in range(0, N, 2):
        for y in range(water_top, N, 2):
            depth = (y - water_top) / (N - water_top)
            wave = 0.035 * math.sin(2 * math.pi * (x / N) * 1.6 + depth * 5.0) + 0.02 * math.sin(2 * math.pi * x / N * 3.3)
            level = min(max(depth ** 0.8 + wave, 0), 0.999)
            band = math.floor(level * bands) / (bands - 1)
            d.rectangle([x, y, x + 1, y + 1], fill=ramp(band))

    # Soft dark gap between bands for crispness at large sizes
    art = art.filter(ImageFilter.GaussianBlur(radius=K * 0.6))
    d = ImageDraw.Draw(art)

    # Ice floe: a slab with a lit top edge and a submerged keel
    cx = N // 2
    top = int(0.285 * N)
    floe = [(int(0.15 * N), top + int(0.03 * N)), (int(0.27 * N), top), (int(0.73 * N), top + int(0.006 * N)),
            (int(0.86 * N), top + int(0.035 * N)), (int(0.84 * N), top + int(0.085 * N)),
            (int(0.17 * N), top + int(0.088 * N))]
    keel = [(int(0.30 * N), top + int(0.085 * N)), (int(0.70 * N), top + int(0.085 * N)),
            (int(0.62 * N), top + int(0.125 * N)), (int(0.38 * N), top + int(0.125 * N))]
    d.polygon(keel, fill=hexrgb("#9cc3df"))
    d.polygon(floe, fill=hexrgb("#e9f4fc"))
    d.line(floe[:4], fill=(255, 255, 255), width=int(0.012 * N))

    # Surface buoy on the floe
    d.rounded_rectangle([cx - int(0.04 * N), top - int(0.075 * N), cx + int(0.04 * N), top + int(0.01 * N)],
                        radius=int(0.02 * N), fill=hexrgb("#ffd43b"), outline=hexrgb("#0b1220"), width=int(0.008 * N * bold))

    # Tether and profiler
    tether_bottom = int(0.90 * N)
    d.line([(cx, top + int(0.09 * N)), (cx, tether_bottom)], fill=(240, 246, 252), width=int(0.014 * N * bold))
    py = int(0.62 * N)
    pw, ph = int(0.075 * N * min(bold, 1.8)), int(0.17 * N * min(bold, 1.4))
    d.rounded_rectangle([cx - pw // 2, py - ph // 2, cx + pw // 2, py + ph // 2], radius=pw // 2,
                        fill=hexrgb("#ff8c3a"), outline=hexrgb("#0b1220"), width=int(0.012 * N))
    d.line([(cx - pw // 2 + int(0.012 * N), py), (cx + pw // 2 - int(0.012 * N), py)],
           fill=hexrgb("#0b1220"), width=int(0.008 * N))
    # Anchor weight at the end of the tether
    d.ellipse([cx - int(0.025 * N), tether_bottom - int(0.025 * N), cx + int(0.025 * N), tether_bottom + int(0.025 * N)],
              fill=(240, 246, 252))

    img.paste(art, (0, 0), mask)
    # Thin rim so the icon reads on dark and light taskbars
    ImageDraw.Draw(img).rounded_rectangle([K, K, N - 1 - K, N - 1 - K], radius=int(0.22 * N),
                                          outline=(255, 255, 255, 40), width=int(0.008 * N))
    return img.resize((S, S), Image.LANCZOS)


def small(master: Image.Image, size: int) -> Image.Image:
    """Tiny sizes: drop the rim/detail softness by sharpening after the downscale."""
    im = master.resize((size, size), Image.LANCZOS)
    if size <= 48:
        im = im.filter(ImageFilter.UnsharpMask(radius=1, percent=80, threshold=2))
    return im


def main():
    master = draw_master()
    bold = draw_master(bold=2.4)
    out = ROOT / "icon"
    out.mkdir(exist_ok=True)
    master.save(out / "itp_viewer.png")
    master.resize((256, 256), Image.LANCZOS).save(out / "itp_viewer_256.png")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [small(bold if s <= 48 else master, s) for s in sizes]
    frames[-1].save(out / "itp_viewer.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    frames[-1].save(ROOT / "assets" / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)],
                    append_images=frames[:3])
    print("wrote", out / "itp_viewer.png", out / "itp_viewer.ico", ROOT / "assets" / "favicon.ico")


if __name__ == "__main__":
    main()
