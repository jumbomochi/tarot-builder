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
from PIL import Image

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


def card(plate, pip, n, top, bottom):
    img = plate.copy()
    w, h = img.size
    span = bottom - top
    if n == 1:
        p = fit(pip, w * 0.62, h * min(0.62, span * 1.18))
        img.alpha_composite(p, (w // 2 - p.width // 2, round(h * (top + bottom) / 2) - p.height // 2))
    else:
        bh = h * span * (0.306 if n >= 9 else 0.388 if n >= 4 else 0.449)
        bw = w * (0.19 if n >= 9 else 0.21 if n >= 7 else 0.26)  # narrower when a centre pip sits between rows
        p = fit(pip, bw, bh)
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
