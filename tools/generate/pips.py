#!/usr/bin/env python3
"""Build the pip cards (Ace to Ten of each suit) for a generated deck from five AI-made parts.

  python3 -I tools/generate/pips.py gen-ember          # rebuild one deck's 40 pip cards (no quota used)
  python3 -I tools/generate/pips.py all

Parts live in tools/generate/parts/<theme>/: plate.jpg (the empty card background) and wands.jpg, cups.jpg,
swords.jpg, pentacles.jpg (one suit object drawn on a flat backdrop colour). Each object is cut out of its
backdrop and placed in fixed playing-card positions, so every count is exact and every card in a suit matches.
"""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
THEMES = json.load(open(os.path.join(HERE, "themes.json")))["themes"]
SUITS = ["wands", "cups", "swords", "pentacles"]
PARTS = ["plate"] + SUITS
W = 560

# playing-card pip positions: x as a fraction of the card width, y from 0 (top row) to 1 (bottom row)
L, C, R = 0.30, 0.50, 0.70
ROWS4 = [0.0, 1 / 3, 2 / 3, 1.0]
LAYOUT = {
    2: [(C, 0), (C, 1)],
    3: [(C, 0), (C, 0.5), (C, 1)],
    4: [(L, 0), (R, 0), (L, 1), (R, 1)],
    5: [(L, 0), (R, 0), (C, 0.5), (L, 1), (R, 1)],
    6: [(L, 0), (R, 0), (L, 0.5), (R, 0.5), (L, 1), (R, 1)],
    7: [(L, 0), (R, 0), (C, 0.25), (L, 0.5), (R, 0.5), (L, 1), (R, 1)],
    8: [(L, 0), (R, 0), (C, 0.25), (L, 0.5), (R, 0.5), (C, 0.75), (L, 1), (R, 1)],
    9: [(x, y) for y in ROWS4 for x in (L, R)] + [(C, 0.5)],
    10: [(x, y) for y in ROWS4 for x in (L, R)] + [(C, 1 / 6), (C, 5 / 6)],
}
THIN = 0.35  # pips narrower than this (width / height) are drawn taller where the layout leaves room
EDGE = 0.05  # keep every pip at least this far (card fraction) from the top and bottom edges


def parts_dir(theme_id):
    return os.path.join(HERE, "parts", theme_id)


def missing_parts(theme_id):
    return [p for p in PARTS if not os.path.exists(os.path.join(parts_dir(theme_id), p + ".jpg"))]


def cut_out(path):
    """Remove the flat backdrop around a suit object: alpha from the colour distance to the backdrop,
    then un-mix the backdrop from the edge pixels so no green/magenta/black fringe is left."""
    a = np.asarray(Image.open(path).convert("RGB")).astype(float)
    edge = np.concatenate([a[:6].reshape(-1, 3), a[-6:].reshape(-1, 3), a[:, :6].reshape(-1, 3), a[:, -6:].reshape(-1, 3)])
    bg = np.median(edge, axis=0)
    dist = np.sqrt(((a - bg) ** 2).sum(axis=2))
    alpha = np.clip((dist - 40) / 90, 0, 1)
    safe = np.maximum(alpha, 0.05)[..., None]
    rgb = np.clip((a - (1 - safe) * bg) / safe, 0, 255)
    img = Image.fromarray(np.dstack([rgb, alpha * 255]).astype(np.uint8))
    box = Image.fromarray((alpha > 0.08).astype(np.uint8) * 255).getbbox()
    if not box:
        raise ValueError(f"nothing left after removing the backdrop: {path}")
    return img.crop(box)


def fit(pip, bw, bh):
    k = min(bw / pip.width, bh / pip.height)
    return pip.resize((max(1, round(pip.width * k)), max(1, round(pip.height * k))), Image.LANCZOS)


def calm(plate, top, bottom, strength=None):
    """Quieten a busy background behind the pips: soften it, lower its contrast and darken it a little, inside a
    soft panel over the pip area, so the texture stays but stops fighting the pips. Strength 0..1 (theme field
    `pipCalm`); None measures the contrast there (a plain or dark backdrop gets 0, Aeon's stained glass gets 1)."""
    w, h = plate.size
    y0, y1 = max(0, round(h * (top - 0.1))), min(h, round(h * (bottom + 0.1)))
    area = np.asarray(plate.convert("L").crop((round(w * 0.15), y0, round(w * 0.85), y1))).astype(float)
    if strength is None:
        strength = float(np.clip((area.std() - 20) / 20, 0, 1))
    if strength <= 0:
        return plate
    a = np.asarray(plate.filter(ImageFilter.GaussianBlur(w / 140))).astype(float)
    mean = a[y0:y1].reshape(-1, 4).mean(axis=0)
    quiet = (mean + (a - mean) * 0.7) * np.array([0.6, 0.6, 0.6, 1])
    quiet = Image.fromarray(np.clip(quiet, 0, 255).astype(np.uint8))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((w * 0.12, y0, w * 0.88, y1), radius=w * 0.08, fill=round(255 * strength))
    return Image.composite(quiet, plate, mask.filter(ImageFilter.GaussianBlur(w / 25)))


def halo(pip):
    """A soft dark shadow around the pip, so it reads on any background (invisible on black)."""
    pad = max(4, pip.width // 6, pip.height // 12)
    a = Image.new("L", (pip.width + 2 * pad, pip.height + 2 * pad), 0)
    a.paste(pip.getchannel("A"), (pad, pad))
    a = a.filter(ImageFilter.GaussianBlur(pad / 2)).point(lambda v: min(255, v * 1.6) * 0.7)
    out = Image.new("RGBA", a.size, (0, 0, 0, 0))
    out.putalpha(a)
    out.alpha_composite(pip, (pad, pad))
    return out, pad


def card(plate, pip, n, top, bottom):
    img = plate.copy()
    w, h = img.size
    span = bottom - top
    edge = 2 * (min(top, 1 - bottom) - EDGE) * h  # tallest pip that keeps the top and bottom rows on the card
    if n == 1:
        p = fit(pip, w * 0.62, h * min(0.62, span * 1.18))
        p, pad = halo(p)
        img.alpha_composite(p, (w // 2 - p.width // 2, round(h * (top + bottom) / 2) - p.height // 2))
    else:
        bh = h * span * (0.306 if n >= 9 else 0.388 if n >= 4 else 0.449)
        bw = w * (0.19 if n >= 9 else 0.21 if n >= 7 else 0.26)  # narrower when a centre pip sits between rows
        if pip.width / pip.height < THIN:
            # thin pips (wands, swords) never touch the next column, only the pip above or below in the same one
            gap = min(abs(y1 - y2) for i, (x1, y1) in enumerate(LAYOUT[n]) for x2, y2 in LAYOUT[n][i + 1:] if x1 == x2)
            bh = max(bh, min(bh * 1.35, h * span * gap / 1.08))
        p = fit(pip, bw, min(bh, edge))
        p, pad = halo(p)
        for x, y in LAYOUT[n]:
            cx, cy = round(w * x), round(h * (top + span * y))
            img.alpha_composite(p, (cx - p.width // 2, cy - p.height // 2))
    return img.convert("RGB")


def compose(theme, parts=None, out=None):
    """Write <suit>-01 .. <suit>-10 for one theme. Returns the card ids written."""
    parts = parts or parts_dir(theme["id"])
    out = out or os.path.join(ROOT, "assets", "decks", theme["id"])
    plate = Image.open(os.path.join(parts, "plate.jpg")).convert("RGBA")
    plate = plate.resize((W, round(W * plate.height / plate.width)), Image.LANCZOS)
    top, bottom = theme.get("pipArea", [0.15, 0.8])
    plate = calm(plate, top, bottom, theme.get("pipCalm"))
    os.makedirs(out, exist_ok=True)
    done = []
    for suit in SUITS:
        pip = cut_out(os.path.join(parts, suit + ".jpg"))
        for n in range(1, 11):
            cid = f"{suit}-{n:02d}"
            tmp = os.path.join(out, cid + ".tmp.jpg")
            card(plate, pip, n, top, bottom).save(tmp, "JPEG", quality=86)
            os.replace(tmp, os.path.join(out, cid + ".jpg"))
            done.append(cid)
    return done


def main():
    ids = sys.argv[1:] or ["all"]
    themes = THEMES if ids == ["all"] else [t for t in THEMES if t["id"] in ids]
    for th in themes:
        lack = missing_parts(th["id"])
        if lack:
            print(f"{th['id']}: missing parts {', '.join(lack)}; skipped")
            continue
        print(f"{th['id']}: {len(compose(th))} pip cards")


if __name__ == "__main__":
    main()
