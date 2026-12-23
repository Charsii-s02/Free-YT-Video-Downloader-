"""Generate the LinkGrab social preview (1200x630), apple-touch-icon (180x180) and favicon.ico.

Usage (from the project root):
    pip install pillow
    python tools/make_og.py

Edit the text/domain below and run again to refresh the images.
Uses the Segoe UI fonts that ship with Windows.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "frontend" / "assets"
OUT.mkdir(parents=True, exist_ok=True)

FONT_BOLD = r"C:\Windows\Fonts\segoeuib.ttf"
FONT_SEMI = r"C:\Windows\Fonts\seguisb.ttf"
FONT_REG = r"C:\Windows\Fonts\segoeui.ttf"

W, H = 1200, 630
BG = (7, 9, 18, 255)


def blob(cx, cy, r, color, alpha):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=color + (alpha,))
    return layer.filter(ImageFilter.GaussianBlur(105))


def rounded_mask(w, h, radius, scale=4):
    m = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(m).rounded_rectangle(
        (0, 0, w * scale - 1, h * scale - 1), radius=radius * scale, fill=255
    )
    return m.resize((w, h), Image.LANCZOS)


def gradient_tile(w, h, radius, c1, c2, c3):
    img = Image.new("RGBA", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            t = (x / max(w - 1, 1)) * 0.62 + (y / max(h - 1, 1)) * 0.38
            if t < 0.55:
                u = t / 0.55
                c = tuple(int(c1[i] + (c2[i] - c1[i]) * u) for i in range(3))
            else:
                u = (t - 0.55) / 0.45
                c = tuple(int(c2[i] + (c3[i] - c2[i]) * u) for i in range(3))
            px[x, y] = c + (255,)
    img.putalpha(rounded_mask(w, h, radius))
    return img


def draw_download(layer, cx, cy, s, color=(255, 255, 255, 255)):
    """Draw a rounded download arrow centered at (cx, cy) with nominal size s."""
    d = ImageDraw.Draw(layer)
    wdt = max(4, int(s * 0.105))
    cap = wdt / 2
    # shaft
    top, bottom = cy - 0.46 * s, cy + 0.2 * s
    d.rounded_rectangle((cx - cap, top, cx + cap, bottom), radius=cap, fill=color)
    # chevron
    y_arm = cy + 0.0 * s
    y_tip = cy + 0.34 * s
    arm = 0.34 * s
    d.line((cx - arm, y_arm, cx, y_tip), fill=color, width=wdt)
    d.line((cx + arm, y_arm, cx, y_tip), fill=color, width=wdt)
    for px, py in ((cx - arm, y_arm), (cx + arm, y_arm), (cx, y_tip)):
        d.ellipse((px - cap, py - cap, px + cap, py + cap), fill=color)
    # baseline
    by = cy + 0.52 * s
    half = 0.42 * s
    d.rounded_rectangle((cx - half, by - cap, cx + half, by + cap), radius=cap, fill=color)


# --------------------------------------------------------------------------- #
# OG image
# --------------------------------------------------------------------------- #
img = Image.new("RGBA", (W, H), BG)
img = Image.alpha_composite(img, blob(140, 70, 330, (124, 92, 255), 165))
img = Image.alpha_composite(img, blob(1090, 80, 310, (34, 211, 238), 120))
img = Image.alpha_composite(img, blob(640, 650, 300, (244, 114, 182), 105))

# faint grid
grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
gd = ImageDraw.Draw(grid)
for gx in range(0, W, 56):
    gd.line((gx, 0, gx, H), fill=(255, 255, 255, 10), width=1)
for gy in range(0, H, 56):
    gd.line((0, gy, W, gy), fill=(255, 255, 255, 10), width=1)
img = Image.alpha_composite(img, grid)

d = ImageDraw.Draw(img)

# glass card
card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
cd = ImageDraw.Draw(card)
cd.rounded_rectangle((60, 88, 1140, 566), radius=40, fill=(255, 255, 255, 18), outline=(255, 255, 255, 46), width=2)
# top edge highlight
cd.rounded_rectangle((100, 88, 1100, 92), radius=2, fill=(255, 255, 255, 46))
img = Image.alpha_composite(img, card)
d = ImageDraw.Draw(img)

# logo glow + tile
glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
ImageDraw.Draw(glow).rounded_rectangle((120, 136, 240, 256), radius=34, fill=(124, 92, 255, 150))
img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(34)))
d = ImageDraw.Draw(img)

tile = gradient_tile(116, 116, 33, (139, 124, 255), (45, 212, 255), (244, 114, 182))
draw_download(tile, 58, 58, 64)
img.alpha_composite(tile, (122, 138))
d = ImageDraw.Draw(img)

# headline text
f_brand = ImageFont.truetype(FONT_BOLD, 82)
f_sub = ImageFont.truetype(FONT_BOLD, 37)
f_body = ImageFont.truetype(FONT_REG, 25)
f_chip = ImageFont.truetype(FONT_SEMI, 23)
f_url = ImageFont.truetype(FONT_SEMI, 23)

d.text((266, 132), "LinkGrab", font=f_brand, fill=(244, 247, 255, 255))
d.text((270, 244), "YouTube Video & MP3 Downloader", font=f_sub, fill=(232, 237, 255, 255))
d.text((271, 304), "Bulk MP4 & MP3 downloads  ·  1080p video  ·  320 kbps audio", font=f_body, fill=(165, 174, 200, 255))

# chips row
def pill(img, x, y, parts, fill, outline, h=48, pad=20, gap=10):
    """parts: list of (kind, value, color). kind in text|play."""
    d = ImageDraw.Draw(img)
    widths = []
    for kind, value, _ in parts:
        if kind == "text":
            widths.append(d.textlength(value, font=f_chip))
        else:
            widths.append(26)
    total = int(pad * 2 + sum(widths) + gap * (len(parts) - 1))

    # Draw the translucent background + outline on its own layer, then composite,
    # so the glass chips really blend with the background behind them.
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        (x, y, x + total, y + h), radius=h // 2, fill=fill, outline=outline, width=2
    )
    img = Image.alpha_composite(img, layer)
    d = ImageDraw.Draw(img)

    cx = x + pad
    for (kind, value, color), wd in zip(parts, widths):
        if kind == "play":
            cy = y + h // 2
            d.polygon([(cx + 3, cy - 10), (cx + 3, cy + 10), (cx + 21, cy)], fill=color)
        else:
            d.text((cx, y + (h - 23) // 2 - 2), value, font=f_chip, fill=color)
        cx += int(wd) + gap
    return img, x + total + 14

x = 270
y = 372
img, x = pill(
    img, x, y,
    [("play", "", (255, 255, 255, 255)), ("text", "YouTube & 1000+ sites", (255, 255, 255, 255))],
    fill=(255, 0, 51, 228), outline=(255, 90, 110, 160), pad=22,
)
img, x = pill(img, x, y, [("text", "MP4 · MP3", (232, 237, 255, 255))], fill=(255, 255, 255, 28), outline=(255, 255, 255, 70))
img, x = pill(img, x, y, [("text", "Bulk + ZIP", (232, 237, 255, 255))], fill=(255, 255, 255, 28), outline=(255, 255, 255, 70))
img, x = pill(img, x, y, [("text", "No sign-up", (232, 237, 255, 255))], fill=(255, 255, 255, 28), outline=(255, 255, 255, 70))
d = ImageDraw.Draw(img)

# bottom row inside card
d.text((122, 486), "linkgrab.example", font=f_url, fill=(150, 160, 186, 255))
right = "Paste a link  →  download in seconds"
rw = d.textlength(right, font=f_url)
d.text((1138 - rw, 486), right, font=f_url, fill=(150, 160, 186, 255))

img.convert("RGB").save(OUT / "og-image.png", "PNG", optimize=True)

# --------------------------------------------------------------------------- #
# Apple touch icon 180x180
# --------------------------------------------------------------------------- #
SIZE = 180
icon = gradient_tile(SIZE, SIZE, 0, (139, 124, 255), (45, 212, 255), (244, 114, 182))
# subtle sheen blob
sheen = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
ImageDraw.Draw(sheen).ellipse((-50, -70, 150, 90), fill=(255, 255, 255, 58))
sheen = sheen.filter(ImageFilter.GaussianBlur(26))
icon = Image.alpha_composite(icon, sheen)
draw_download(icon, SIZE // 2, SIZE // 2, 100)
icon.convert("RGB").save(OUT / "apple-touch-icon.png", "PNG", optimize=True)
icon.convert("RGBA").save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])

print("wrote", OUT / "og-image.png", (OUT / "og-image.png").stat().st_size, "bytes")
print("wrote", OUT / "apple-touch-icon.png", (OUT / "apple-touch-icon.png").stat().st_size, "bytes")
print("wrote", OUT / "favicon.ico", (OUT / "favicon.ico").stat().st_size, "bytes")
