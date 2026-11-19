#!/usr/bin/env python3
"""Generate AI tarot decks with the Antigravity CLI (`agy`), one card per call.

  python3 -I tools/generate/generate.py gen-ember --cards pilot
  python3 -I tools/generate/generate.py gen-ember --cards all --jobs 2
  python3 -I tools/generate/generate.py all --cards pilot
  python3 -I tools/generate/generate.py gen-ember --cards major-05,cups-03 --force
  python3 -I tools/generate/generate.py gen-ember,gen-aeon --cards all --wait   # a queue; sleeps through quota resets
  python3 -I tools/generate/generate.py gen-ember --cards parts                 # only the five pip parts
  python3 -I tools/generate/generate.py gen-ember --cards scenes --wait         # story-scene versions of Ace to Ten
  python3 -I tools/generate/generate.py --manifest        # only rebuild data/decks-generated.js

agy runs with --sandbox --mode accept-edits (never with permission checks skipped). Its image
subagent saves into agy's own folder; we copy from the path it prints, shrink to 560px JPEG with
`sips`, and store at assets/decks/<theme>/<card-id>.jpg. Existing cards are skipped unless --force,
so an interrupted run can simply be restarted. The first card of a deck (The Fool) becomes the
style reference for every later card.

Only the Major Arcana and court cards get story art. Ace to Ten of each suit are pip cards: agy draws five parts per
deck (an empty background plate and one object per suit, saved in tools/generate/parts/<theme>/), and pips.py lays
the objects out in fixed playing-card positions. `--cards all` means story cards + parts + pip cards.
Story-scene versions of Ace to Ten are kept too, in assets/decks/<theme>/scenes/ (`--cards scenes`), so the decks can
move to full scenes over time. Every prompt sent is saved in tools/generate/prompts/<theme>/<card or part>.txt.
"""
import argparse
import importlib.util
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.join(ROOT, "tools", "generate")
CARDS = json.load(open(os.path.join(HERE, "cards.json")))
THEMES = json.load(open(os.path.join(HERE, "themes.json")))["themes"]
BY_ID = {c["id"]: c for c in CARDS}
PILOT = ["major-00", "major-01", "wands-11", "cups-12", "pentacles-13"]
SCENE_IDS = [c["id"] for c in CARDS if c["arcana"] == "major" or c["number"] > 10]  # story art; the rest are pips
PIP_IDS = [c["id"] for c in CARDS if c["id"] not in SCENE_IDS]
_spec = importlib.util.spec_from_file_location("pips", os.path.join(HERE, "pips.py"))
pips = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pips)
BACKDROPS = {
    "black": "perfectly flat pure black (#000000)",
    "white": "perfectly flat pure white (#FFFFFF)",
    "green": "perfectly flat pure chroma-key green (#00FF00)",
    "magenta": "perfectly flat pure magenta (#FF00FF)",
}
ORIENT = {
    "wands": "standing perfectly upright (vertical), filling about 85% of the image height",
    "swords": "standing perfectly upright (vertical) with the point up, filling about 85% of the image height",
    "cups": "standing upright, seen from the front, filling about 60% of the image width",
    "pentacles": "facing the viewer flat-on so the star is fully visible, filling about 75% of the image width",
}
ANCHOR = "major-00"
WIDTH = 560
LOCK = threading.Lock()
QUOTA = threading.Event()  # set when the image model reports its quota is used up; the rest of the run is skipped
QUOTA_RESET = []
QUOTA_RE = re.compile(r"\b429\b|RESOURCE_EXHAUSTED|QUOTA_EXHAUSTED|exhausted your capacity", re.I)
RESET_RE = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
RESET_IN_RE = re.compile(r"(\d+)h\s*(\d+)m\s*(\d+)s")  # "quota resets in 29h43m46s"

RANKS = {11: "Page", 12: "Knight", 13: "Queen", 14: "King"}
NUM_WORDS = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def log(theme_id, **row):
    row["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOCK:
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        with open(os.path.join(HERE, "logs", theme_id + ".jsonl"), "a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"[{row['t']}] {theme_id} {row.get('card', '')} {row.get('status', '')} {row.get('note', '')}", flush=True)


def deck_dir(theme):
    return os.path.join(ROOT, "assets", "decks", theme["id"])


def card_path(theme, card_id):
    """Where agy's art for a card goes. Ace to Ten are shown as pip cards, so their scene art lives in scenes/."""
    sub = "scenes" if card_id in PIP_IDS else ""
    return os.path.join(deck_dir(theme), sub, card_id + ".jpg")


def save_prompt(theme, label, prompt):
    d = os.path.join(HERE, "prompts", theme["id"])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, label.replace(":", "-") + ".txt"), "w") as f:
        f.write(prompt.replace(ROOT + os.sep, ""))  # no local paths in the repo


def brief(theme, card, anchor_path):
    singular, plural = theme["suitObjects"].get(card["suit"] or "", ["", ""])
    lines = [
        "A tarot card illustration. Portrait orientation, 9:16 aspect ratio, full-bleed.",
        "",
        "STYLE: " + theme["style"],
        "",
        f"SUBJECT - {card['name']} ({card['summary'].rstrip('.')}). {theme['composition']}",
        "Traditional imagery to reinterpret (simplify as the style requires): " + card["imagery"],
        "Key symbols to include: " + ", ".join(card["symbols"]) + ".",
    ]
    if card["arcana"] == "minor":
        n = card["number"]
        if n == 1:
            lines.append(f"The hero of the image is a single {singular}.")
        elif n <= 10:
            lines.append(f"Show exactly {NUM_WORDS[n]} ({n}) {plural}, each clearly separate and countable; no more and no fewer.")
        else:
            lines.append(f"This is a court card: the {RANKS[n]} of the suit, holding or presenting a {singular}.")
    if anchor_path:
        lines += [
            "",
            f"STYLE REFERENCE: use the image at {anchor_path} as the style reference. Match its rendering, palette, lighting, "
            "background and finish exactly, but do not copy its subject or composition.",
        ]
    lines += [
        "",
        "RULES: No text, letters, numbers, captions, titles or logos anywhere in the image. " + theme.get("rules", ""),
    ]
    return "\n".join(lines)


def part_brief(theme, part, anchor_path):
    ref = []
    if anchor_path:
        ref = ["", f"STYLE REFERENCE: use the image at {anchor_path} as the style reference. Match its rendering, palette, "
                   "lighting and finish, but do not copy its subject, composition or background."]
    if part == "plate":
        return "\n".join([
            "An empty tarot card background. Portrait orientation, 9:16 aspect ratio, full-bleed.",
            "", "STYLE: " + theme["style"],
            "Ignore any mention of figures or subjects in the style: this image is only the background.",
            "", "BACKGROUND TO PAINT: " + theme["plate"],
            "It must stay empty: no people, animals, objects, emblems, symbols, text or numbers. Small objects will be "
            "placed on it later, so keep the middle area calm and uncluttered.",
        ] + ref + ["", "RULES: No text, letters, numbers, captions, titles or logos anywhere in the image."])
    singular = theme["suitObjects"][part][0]
    return "\n".join([
        "A single tarot suit emblem on a plain backdrop, for cutting out. Portrait orientation, 9:16 aspect ratio.",
        "", "STYLE: " + theme["style"],
        "Render only the object in this style; ignore any mention of figures, scenery or background in the style.",
        "", f"OBJECT: exactly one {singular}, centred, {ORIENT[part]}. Nothing else: no hands, people, plants, "
            "scenery, extra objects, sparks or particles.",
        f"BACKDROP: {BACKDROPS[theme['pipBackdrop']]} from edge to edge, with no gradient, texture, vignette, floor, "
            "shadow, reflection or border.",
    ] + ref + ["", "RULES: No text, letters, numbers, captions, titles or logos anywhere in the image."])


def agy_prompt(text):
    return (
        'Use the image-generator subagent (invoke_subagent with TypeName "image-generator") exactly once to create one image. '
        "Do not create, edit or delete any other files and do not run shell commands. "
        "When it finishes, reply with only the absolute path of the saved image file.\n\n"
        "Brief to give the image-generator, verbatim:\n---\n" + text + "\n---\n"
    )


PATH_RE = re.compile(r"(/[^\s`'\"<>]+\.(?:png|jpe?g|webp))", re.I)


def style_reference(theme):
    work = os.path.join(HERE, ".work", theme["id"])
    os.makedirs(work, exist_ok=True)
    anchor_src = os.path.join(deck_dir(theme), ANCHOR + ".jpg")
    if not os.path.exists(anchor_src):
        return work, None
    anchor_path = os.path.join(work, "style-reference.jpg")
    with LOCK:
        shutil.copyfile(anchor_src, anchor_path)
    return work, anchor_path


def generate_card(theme, card_id, force=False):
    out = card_path(theme, card_id)
    if os.path.exists(out) and not force:
        return "skip"
    if QUOTA.is_set():
        return "quota"
    work, anchor_path = style_reference(theme)
    if card_id == ANCHOR:
        anchor_path = None
    convert = ["-s", "format", "jpeg", "-s", "formatOptions", "84", "--resampleWidth", str(WIDTH)]
    return agy_image(theme, card_id, agy_prompt(brief(theme, BY_ID[card_id], anchor_path)), work, out, convert)


def generate_part(theme, part, force=False):
    out = os.path.join(pips.parts_dir(theme["id"]), part + ".jpg")
    if os.path.exists(out) and not force:
        return "skip"
    if QUOTA.is_set():
        return "quota"
    work, anchor_path = style_reference(theme)
    convert = ["-s", "format", "jpeg", "-s", "formatOptions", "92"]  # full size, so the pips stay sharp
    return agy_image(theme, "part:" + part, agy_prompt(part_brief(theme, part, anchor_path)), work, out, convert)


def agy_image(theme, label, prompt, work, out, convert, timeout=420, attempts=2):
    card_id = label
    save_prompt(theme, label, prompt)
    for attempt in range(1, attempts + 1):
        t0 = time.time()
        try:
            res = subprocess.run(
                ["agy", "-p", prompt, "--sandbox", "--mode", "accept-edits", "--print-timeout", f"{timeout - 20}s"],
                cwd=work, capture_output=True, text=True, timeout=timeout,
            )
            text = (res.stdout or "") + "\n" + (res.stderr or "")
        except subprocess.TimeoutExpired:
            text = "timeout"
        paths = [p for p in PATH_RE.findall(text) if os.path.exists(p) and not p.endswith("style-reference.jpg")]
        secs = round(time.time() - t0)
        if paths:
            src = paths[-1]
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".tmp.jpg"
            subprocess.run(["sips", *convert, src, "--out", tmp], capture_output=True, check=True)
            os.replace(tmp, out)
            log(theme["id"], card=card_id, status="ok", secs=secs, src=src, attempt=attempt)
            return "ok"
        note = text.strip().splitlines()[-1][:200] if text.strip() else "no output"
        if QUOTA_RE.search(text):  # retrying cannot help until the quota resets
            with LOCK:
                QUOTA_RESET[:] = RESET_RE.findall(text)[-1:]
                if not QUOTA_RESET and RESET_IN_RE.search(text):
                    h, m, sec = (int(x) for x in RESET_IN_RE.findall(text)[-1])
                    at = datetime.now(timezone.utc) + timedelta(hours=h, minutes=m, seconds=sec)
                    QUOTA_RESET[:] = [at.strftime("%Y-%m-%dT%H:%M:%SZ")]
            QUOTA.set()
            log(theme["id"], card=card_id, status="quota", secs=secs, attempt=attempt, note=note)
            return "quota"
        log(theme["id"], card=card_id, status="retry" if attempt < attempts else "failed", secs=secs, attempt=attempt, note=note)
    return "failed"


def write_manifest():
    """data/decks-generated.js: every theme with at least one card, listing cards not generated yet."""
    decks = []
    for th in THEMES:
        d = deck_dir(th)
        have = {f[:-4] for f in os.listdir(d) if f.endswith(".jpg") and not f.endswith(".tmp.jpg")} if os.path.isdir(d) else set()
        if not have:
            continue
        ratio = 0.5625
        sample = os.path.join(d, sorted(have)[0] + ".jpg")
        try:
            dims = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", sample], capture_output=True, text=True).stdout
            w, h = (int(x) for x in re.findall(r"pixel(?:Width|Height): (\d+)", dims))
            ratio = round(w / h, 4)
        except Exception:
            pass
        credit = th["inspiredBy"] + (f" ({th['inspiredArtist']})" if th.get("inspiredArtist") else "")
        decks.append({
            "id": th["id"], "name": th["name"], "year": "AI-generated", "artist": "Style inspired by " + th["inspiredBy"],
            "place": "Generated with Gemini via Antigravity", "ratio": ratio,
            "suitNames": {"wands": "Wands", "cups": "Cups", "swords": "Swords", "pentacles": "Pentacles"},
            "blurb": th["blurb"],
            "history": f"An AI-generated deck in a style inspired by {credit}. It is not the original artwork: each image was "
                       "generated from a written description of the look plus this site's description of the traditional card.",
            "source": "AI-generated (Gemini, via the Antigravity CLI). Style inspired by " + credit + ".",
            "inspiredBy": th["inspiredBy"], "inspiredArtist": th.get("inspiredArtist", ""),
            "generated": True, "lost": [], "pending": [c["id"] for c in CARDS if c["id"] not in have],
        })
    js = (
        "/* Generated by tools/generate/generate.py — do not edit by hand.\n"
        "   AI-generated decks; `pending` lists cards not generated yet. */\n"
        "window.TAROT_DECKS = (window.TAROT_DECKS || []).concat(" + json.dumps(decks, ensure_ascii=False, indent=1) + ");\n"
    )
    with LOCK:
        with open(os.path.join(ROOT, "data", "decks-generated.js"), "w") as f:
            f.write(js)
    return decks


def run_theme(theme, ids, jobs, force, parts=False):
    if ANCHOR in ids or parts:  # the style reference comes first, alone
        if generate_card(theme, ANCHOR, force and ANCHOR in ids) in ("failed", "quota"):
            print(f"{theme['id']}: the style-reference card failed; stopping this theme.", flush=True)
            return
        write_manifest()
        ids = [i for i in ids if i != ANCHOR]
    if parts:  # five images give all forty pip cards, so they come before the story cards
        with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
            made = [r for r in ex.map(lambda p: generate_part(theme, p, force), pips.PARTS)]
        no_pips = [i for i in PIP_IDS if not os.path.exists(os.path.join(deck_dir(theme), i + ".jpg"))]
        if not pips.missing_parts(theme["id"]) and ("ok" in made or no_pips):
            built = pips.compose(theme, parts=pips.parts_dir(theme["id"]), out=deck_dir(theme))
            print(f"{theme['id']}: built {len(built)} pip cards", flush=True)
            write_manifest()
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        for fut in cf.as_completed([ex.submit(generate_card, theme, i, force) for i in ids]):
            if fut.result() == "ok":
                write_manifest()
    write_manifest()


def missing(theme, ids):
    return [i for i in ids if not os.path.exists(card_path(theme, i))]


def wait_for_quota():
    """Sleep until a couple of minutes after the reported reset (or 30 minutes if none was reported)."""
    secs = 30 * 60
    if QUOTA_RESET:
        reset = datetime.strptime(QUOTA_RESET[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        secs = (reset - datetime.now(timezone.utc)).total_seconds() + 120
        if secs < 60:  # reset already passed but still refused: back off
            secs = 15 * 60
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] quota used up; sleeping {round(secs / 60)} min", flush=True)
    time.sleep(secs)
    QUOTA.clear()
    QUOTA_RESET.clear()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("theme", nargs="?", help="theme id, comma-separated ids (run in that order), or 'all'")
    ap.add_argument("--cards", default="pilot",
                    help="pilot | all (story cards + pip parts) | parts | scenes (scene art for Ace to Ten) | comma-separated card ids")
    ap.add_argument("--jobs", type=int, default=1, help="cards generated in parallel (1-3)")
    ap.add_argument("--force", action="store_true", help="regenerate cards that already exist")
    ap.add_argument("--manifest", action="store_true", help="only rebuild data/decks-generated.js")
    ap.add_argument("--wait", action="store_true", help="when the quota runs out, sleep until it resets and carry on")
    a = ap.parse_args()
    if a.manifest or not a.theme:
        print(json.dumps([(d["id"], 78 - len(d["pending"])) for d in write_manifest()]))
        return
    if shutil.which("agy") is None:
        sys.exit("agy (Antigravity CLI) not found on PATH")
    by_theme = {t["id"]: t for t in THEMES}
    names = [t["id"] for t in THEMES] if a.theme == "all" else list(dict.fromkeys(a.theme.split(",")))
    if any(n not in by_theme for n in names):
        sys.exit("unknown theme; choose from: " + ", ".join(by_theme) + ", all")
    themes = [by_theme[n] for n in names]
    parts = a.cards in ("all", "parts")
    named = {"pilot": PILOT, "all": SCENE_IDS, "parts": [], "scenes": PIP_IDS}
    ids = named[a.cards] if a.cards in named else a.cards.split(",")
    bad = [i for i in ids if i not in BY_ID]
    if bad:
        sys.exit("unknown card ids: " + ", ".join(bad))
    jobs = max(1, min(3, a.jobs))
    for th in themes:
        failed_passes = 0
        while True:
            if QUOTA.is_set():
                if not a.wait:
                    break
                wait_for_quota()
            todo = lambda: missing(th, ids) + (["part:" + p for p in pips.missing_parts(th["id"])] if parts else [])
            before = len(todo())
            run_theme(th, ids, jobs, a.force, parts)
            a.force = False  # --force applies to the first pass only
            left = len(todo())
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {th['id']}: {left} images still to make", flush=True)
            if not left:
                break
            if QUOTA.is_set():
                if not a.wait:
                    break
                continue
            failed_passes = failed_passes + 1 if left == before else 0
            if not a.wait or failed_passes >= 2:  # cards that keep failing for other reasons: give up on them
                print(f"{th['id']}: giving up on {', '.join(todo())}", flush=True)
                break
        if QUOTA.is_set() and not a.wait:
            break
    if QUOTA.is_set():
        when = f" It resets at {QUOTA_RESET[0]}." if QUOTA_RESET else ""
        sys.exit("Stopped: the image model's quota is used up." + when + " Re-run the same command afterwards; finished cards are skipped.")


if __name__ == "__main__":
    main()
