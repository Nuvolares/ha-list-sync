"""Draw the List Sync brand images (flat style like the other Nuvolares icons).

Run: uv run --with pillow python tools/make_icon.py
Writes custom_components/list_sync/brand/: icon, logo and dark variants, each also @2x.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

S = 2048  # draw big, scale down for smooth edges
OUT = Path(__file__).resolve().parent.parent / "custom_components" / "list_sync" / "brand"
NAVY, NAVY_HI = (59, 53, 82, 255), (88, 82, 115, 255)
GREEN, GREEN_HI = (39, 174, 96, 255), (88, 214, 141, 255)
BLUE_A, BLUE_B = (140, 205, 255, 255), (47, 127, 214, 255)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def icon(dark: bool) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    paper = (58, 66, 92, 255) if dark else (246, 248, 252, 255)
    ink = (225, 230, 245, 255) if dark else NAVY
    line = (150, 160, 190, 255) if dark else (190, 196, 214, 255)
    # the list: a card with a clip
    x0, y0, x1, y1 = S * 0.12, S * 0.10, S * 0.70, S * 0.86
    d.rounded_rectangle([x0, y0, x1, y1], radius=S * 0.07, fill=paper, outline=ink, width=int(S * 0.035))
    d.rounded_rectangle([S * 0.29, S * 0.055, S * 0.53, S * 0.15], radius=S * 0.035, fill=ink)
    # three rows: ticked, ticked, open
    for i, done in enumerate((True, True, False)):
        cy = S * (0.30 + i * 0.17)
        cx = S * 0.24
        r = S * 0.055
        if done:
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GREEN)
            d.line([(cx - r * 0.5, cy), (cx - r * 0.1, cy + r * 0.4), (cx + r * 0.55, cy - r * 0.4)],
                   fill=(255, 255, 255, 255), width=int(S * 0.022), joint="curve")
        else:
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=line, width=int(S * 0.02))
        d.rounded_rectangle([S * 0.34, cy - S * 0.022, S * (0.60 if i != 1 else 0.52), cy + S * 0.022],
                            radius=S * 0.022, fill=line if not done else ink)
    # sync: two arrows chasing each other in a circle, bottom right
    ccx, ccy, R, w = S * 0.70, S * 0.70, S * 0.21, S * 0.06
    d.ellipse([ccx - R - w, ccy - R - w, ccx + R + w, ccy + R + w], fill=(30, 34, 52, 255) if dark else (255, 255, 255, 255))
    for start in (200, 20):
        steps = 60
        for k in range(steps):
            a0 = math.radians(start + k * 130 / steps)
            a1 = math.radians(start + (k + 1) * 130 / steps)
            col = lerp(BLUE_A, BLUE_B, k / steps)
            p0 = (ccx + R * math.cos(a0), ccy + R * math.sin(a0))
            p1 = (ccx + R * math.cos(a1), ccy + R * math.sin(a1))
            d.line([p0, p1], fill=col, width=int(w))
            d.ellipse([p1[0] - w / 2, p1[1] - w / 2, p1[0] + w / 2, p1[1] + w / 2], fill=col)
        # arrow head at the end of the arc, pointing along it
        a = math.radians(start + 130)
        tip = (ccx + R * math.cos(a), ccy + R * math.sin(a))
        tang = (-math.sin(a), math.cos(a))
        norm = (math.cos(a), math.sin(a))
        h = S * 0.085
        pts = [
            (tip[0] + tang[0] * h, tip[1] + tang[1] * h),
            (tip[0] + norm[0] * h * 0.9, tip[1] + norm[1] * h * 0.9),
            (tip[0] - norm[0] * h * 0.9, tip[1] - norm[1] * h * 0.9),
        ]
        d.polygon(pts, fill=BLUE_B)
    return img


def logo(dark: bool) -> Image.Image:
    """Icon plus the name, about 2.5:1."""
    h = 1024
    ic = icon(dark).resize((h, h), Image.LANCZOS)
    font = None
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, int(h * 0.36))
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    text = "List Sync"
    tw = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textlength(text, font=font)
    img = Image.new("RGBA", (int(h + h * 0.12 + tw + h * 0.05), h), (0, 0, 0, 0))
    img.paste(ic, (0, 0), ic)
    ImageDraw.Draw(img).text((h * 1.08, h * 0.5), text, font=font, anchor="lm",
                             fill=(235, 238, 248, 255) if dark else NAVY)
    return img


OUT.mkdir(parents=True, exist_ok=True)
for dark in (False, True):
    pre = "dark_" if dark else ""
    ic = icon(dark)
    for size, suffix in ((256, ""), (512, "@2x")):
        ic.resize((size, size), Image.LANCZOS).save(OUT / f"{pre}icon{suffix}.png", optimize=True)
    lg = logo(dark)
    for hgt, suffix in ((256, ""), (512, "@2x")):
        lg.resize((int(lg.width * hgt / lg.height), hgt), Image.LANCZOS).save(OUT / f"{pre}logo{suffix}.png", optimize=True)
print("wrote", OUT)
