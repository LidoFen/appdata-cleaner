"""Draws the app icon (icon.png, icon.ico) with Pillow.

Dev-only: the app itself does not need Pillow. Run from the repo root:
    python tools/make_icon.py
The design is a green rounded tile with a white folder and a sparkle,
drawn at 1024 px and scaled down. Sizes up to 32 px use thicker shapes
and no small sparkle so they stay crisp in the title bar and taskbar.
"""
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

S = 1024
TOP, BOTTOM = (0x3D, 0xD6, 0x8C), (0x0E, 0x8A, 0x5F)


def _gradient(size, top, bottom):
    g = Image.new("RGBA", (1, size))
    for y in range(size):
        t = y / (size - 1)
        g.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    return g.resize((size, size))


def _mask(draw_fn):
    m = Image.new("L", (S, S), 0)
    draw_fn(ImageDraw.Draw(m))
    return m


def _sparkle(d, cx, cy, r, waist, fill=255):
    """Four-point star: long arms of radius r, pinched to waist in between."""
    pts = []
    for i in range(8):
        a = math.pi / 4 * i - math.pi / 2
        rad = r if i % 2 == 0 else waist
        pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
    d.polygon(pts, fill=fill)


def render(small=False):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pad = 24 if small else 64
    tile = _mask(lambda d: d.rounded_rectangle((pad, pad, S - pad, S - pad), radius=200 if not small else 160, fill=255))

    # soft drop shadow (large sizes only)
    if not small:
        shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        sm = tile.filter(ImageFilter.GaussianBlur(18)).point(lambda v: v * 0.35)
        shadow.putalpha(sm)
        img.alpha_composite(shadow, (0, 14))
    img.paste(_gradient(S, TOP, BOTTOM), (0, 0), tile)

    # folder: back panel with tab, then a lighter front panel
    if small:
        x0, x1, y0, y1 = 190, 834, 300, 770
        tab_w, tab_h, r = 270, 80, 56
    else:
        x0, x1, y0, y1 = 236, 788, 330, 744
        tab_w, tab_h, r = 220, 64, 44
    back = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    bd = ImageDraw.Draw(back)
    bd.rounded_rectangle((x0, y0, x0 + tab_w, y0 + tab_h + r), radius=r, fill=(225, 255, 238, 255))
    bd.rounded_rectangle((x0, y0 + tab_h, x1, y1), radius=r, fill=(225, 255, 238, 255))
    img.alpha_composite(back)
    front = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(front)
    fy = y0 + tab_h + (90 if small else 74)
    fd.rounded_rectangle((x0, fy, x1, y1), radius=r, fill=(255, 255, 255, 255))
    if not small:  # crease shading on the back panel
        crease = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(crease).rounded_rectangle((x0, fy - 22, x1, y1), radius=r, fill=(8, 110, 70, 60))
        img.alpha_composite(crease.filter(ImageFilter.GaussianBlur(10)))
    img.alpha_composite(front)

    # sparkle(s): "clean" — sits over the folder's top-right corner
    sp = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sp)
    halo = Image.new("L", (S, S), 0)
    hd = ImageDraw.Draw(halo)
    if small:
        big = (748, 300, 230, 78)
        _sparkle(hd, *big[:2], big[2] + 46, big[3] + 40)
        _sparkle(sd, *big, fill=(255, 214, 70, 255))
    else:
        big = (738, 316, 156, 38)
        tiny = (858, 476, 62, 16)
        _sparkle(hd, *big[:2], big[2] + 34, big[3] + 30)
        _sparkle(hd, *tiny[:2], tiny[2] + 26, tiny[3] + 22)
        _sparkle(sd, *big, fill=(255, 214, 70, 255))
        _sparkle(sd, *tiny, fill=(255, 255, 255, 255))
    # punch a gap around the sparkle so it reads at any size
    img.paste(_gradient(S, TOP, BOTTOM), (0, 0), halo)
    img.alpha_composite(sp)
    return img


def main(out_dir="."):
    big, small = render(False), render(True)
    big.resize((512, 512), Image.LANCZOS).save(os.path.join(out_dir, "icon.png"))
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [(small if s <= 32 else big).resize((s, s), Image.LANCZOS) for s in sizes]
    frames[-1].save(os.path.join(out_dir, "icon.ico"), format="ICO",
                    sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    return frames


if __name__ == "__main__":
    main(*sys.argv[1:])
