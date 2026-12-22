"""Visitor screening: what people visibly wear in front of the D1's camera, as tiers - and the D1's weapon events as red.

Tiers (the user, 2026-12-20): green = nothing on the list; yellow = sunglasses, a hat/cap, a helmet or a face mask
(PM2.5); orange = a balaclava (ski mask), or two or more things that hide the face at once (helmet + mask, mask +
sunglasses); red = a knife or a gun, shown on the dashboard at once. Which thing gives which tier is the operator's
choice (Rules, saved in data/screening/rules.json), so different priorities can be tried without code changes.

What runs where - the D1 software in .\\d1 is NOT changed:
- the D1 server (d1\\detect_web.py, started in D1 -> Setup) reads the camera and keeps its own weapon model
  (models/best.pt: gun, knife). RedWatch reads its /api/events and turns each NEW red event into an alert the console
  shows on every page until someone answers it (whichever robot is selected);
- Screening reads the D1 server's /preview stream (the camera picture before the D1 draws on it) and runs the
  screening model (data/models/screening/screening.onnx, trained with tools\\screening: person, sunglasses, glasses,
  hat, helmet, face_mask, balaclava) with onnxruntime on this PC's CPU - the console needs no PyTorch.

A tier is about what the camera sees someone wearing, never who they are or what they intend: nothing identifies a
person, and a yellow tier is only noted (PM2.5 masks and sunglasses are everyday wear in Thailand). Each rise to a
yellow/orange/red tier is an event with a snapshot (data/screening/events, newest 300 kept) for review.
"""
import ast
import json
import math
import os
import threading
import time
import urllib.request
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

TIERS = ("green", "yellow", "orange", "red")
RANK = {t: i for i, t in enumerate(TIERS)}
WORN = ("sunglasses", "glasses", "hat", "helmet", "face_mask", "balaclava")
WEAPONS = ("gun", "knife")          # from the console's weapon model (data/models/screening/weapons.onnx), if present
ITEMS = WORN + WEAPONS
ITEM_TH = {"sunglasses": "แว่นดำ", "glasses": "แว่นสายตา", "hat": "หมวก", "helmet": "หมวกกันน็อค",
           "face_mask": "หน้ากาก", "balaclava": "ไอ้โม่ง", "gun": "ปืน", "knife": "มีด"}
RED_SOURCES = ("auto", "d1", "console", "both")
TIER_TH = {"green": "เขียว", "yellow": "เหลือง", "orange": "ส้ม", "red": "แดง"}
# Pastel tier colours (RGB) for the boxes in the live view and the snapshots (the user, 2026-12-20: pastel borders,
# a clear status tag, and what the person wears - nothing written when they wear nothing on the list).
TIER_RGB = {"green": (134, 239, 172), "yellow": (252, 211, 77), "orange": (253, 186, 116), "red": (252, 165, 165)}
TAG_TEXT = (31, 41, 55)
# Fonts with Thai letters (Windows), first found wins; without one the tags are written in English
THAI_FONTS = ("C:/Windows/Fonts/LeelaUIb.ttf", "C:/Windows/Fonts/leelawdb.ttf", "C:/Windows/Fonts/tahomabd.ttf",
              "C:/Windows/Fonts/LeelawUI.ttf", "C:/Windows/Fonts/tahoma.ttf")
KEEP_SNAPSHOTS = 300
_FONTS = {}


def tag_font(size):
    """(font, thai) for the box tags: a TrueType font with Thai letters at this size, or PIL's own (English only)."""
    if size not in _FONTS:
        from PIL import ImageFont
        found = None
        for path in THAI_FONTS:
            if os.path.isfile(path):
                try:
                    found = (ImageFont.truetype(path, size), True)
                    break
                except OSError:
                    continue
        _FONTS[size] = found or (ImageFont.load_default(), False)
    return _FONTS[size]


TIER_DEEP = {"green": (22, 163, 74), "yellow": (202, 138, 4), "orange": (234, 88, 12), "red": (220, 38, 38)}
TINT = {"green": 0, "yellow": 12, "orange": 22, "red": 28}      # how strongly a box is tinted inside (alpha of 255)
GLOW = ("orange", "red")                                       # tiers with a soft halo round the box
EDGE = (15, 23, 42)                                            # the dark edge that keeps pastel lines visible
SS = 2                                                         # boxes are drawn this many times larger, then shrunk


def clip_box(box, w, h):
    """A box kept on a w x h picture (a gun close to the camera gets a holder box reaching past it)."""
    x1, y1, x2, y2 = (float(v) for v in box)
    x1, y1 = min(max(0.0, x1), w - 2.0), min(max(0.0, y1), h - 2.0)
    return x1, y1, max(min(w - 1.0, x2), x1 + 1), max(min(h - 1.0, y2), y1 + 1)


def corner_paths(box, length, radius, steps=8):
    """The four L-shaped corner marks of a box, rounding its corners like the box does: four lists of points."""
    x1, y1, x2, y2 = box
    r = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    n = max(r, min(length, (x2 - x1) / 2, (y2 - y1) / 2))
    paths = []
    for cx, cy, sx, sy in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x2, y2, -1, -1), (x1, y2, 1, -1)):
        ox, oy = cx + sx * r, cy + sy * r                      # the corner's arc centre
        arc = [(ox - sx * r * math.cos(a), oy - sy * r * math.sin(a))
               for a in (math.pi / 2 * k / steps for k in range(steps + 1))]
        paths.append([(cx, cy + sy * n)] + arc + [(cx + sx * n, cy)])
    return paths


def overlay_people(img, people, present):
    """Draws each person's box and status tag on img (PIL, RGB) and returns it (see Screening.draw).

    A rounded box with bolder corner marks over a faint dark edge (visible on light walls and in daylight), a light
    tint inside and a soft halo for orange and red; the things a person wears or holds get small corner marks of their
    own; the tag is a pill on the box's top edge with a status dot and a soft shadow. A lone gun or knife (an implied
    holder) is boxed at the weapon itself. Drawn SS times larger and shrunk, so lines, corners and letters come out
    smooth; only the part of the picture with boxes is redrawn. The layer is premultiplied (RGBa): shrinking it
    averages colours right at the edges, and no full-size conversion is needed."""
    from PIL import Image, ImageDraw
    w_img, h_img = img.size
    s = max(1.0, w_img / 960)                                  # every size below is for a picture 960 px wide
    font, thai = tag_font(max(16, int(26 * s)) * SS)
    lw, cw, edge = 3 * s, 6 * s, 1.5 * s                       # box line, corner marks, dark edge each side
    pad_x, pad_y, gap = 11 * s, 6 * s, 7 * s
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    plans = []
    for p in sorted(people, key=lambda q: RANK[q.tier]):        # the highest tier drawn last, on top
        box = clip_box(weapon_box_of(p.box) if p.implied == "weapon" else p.box, w_img, h_img)
        items = present.get(p.id, [])
        marks = [] if p.implied == "weapon" else [(i, clip_box(p.item_box[i], w_img, h_img)) for i in items
                                                     if i in p.item_box]
        text = tag_text(p.tier, items, thai)
        left, top, right, bottom = probe.textbbox((0, 0), text, font=font)
        tw, th = (right - left) / SS, (bottom - top) / SS
        dot = th * 0.7
        pw, ph = pad_x + dot + gap + tw + pad_x, th + 2 * pad_y
        ty = box[1] - ph + lw / 2                              # the pill sits on the box's top edge...
        if ty < 0:
            ty = box[1] + lw + 3 * s                           # ...or just inside it at the top of the picture
        tx = min(max(0.0, box[0]), max(0.0, w_img - pw))
        plans.append([p.tier, box, marks, text, [tx, ty, pw, ph], (left, top), dot])
    # tags must not cover each other (two boxes starting at the same corner): the highest tier keeps its place, the
    # others move along to the right of it, or below it when there is no room left
    placed = []
    for plan in sorted(plans, key=lambda q: -RANK[q[0]]):
        tag = plan[4]
        for _ in range(len(placed) + 1):
            hit = next((o for o in placed if tag[0] < o[0] + o[2] + 4 * s and o[0] < tag[0] + tag[2] + 4 * s
                        and tag[1] < o[1] + o[3] + 3 * s and o[1] < tag[1] + tag[3] + 3 * s), None)
            if hit is None:
                break
            if hit[0] + hit[2] + 6 * s + tag[2] <= w_img:
                tag[0] = hit[0] + hit[2] + 6 * s
            else:
                tag[0], tag[1] = min(max(0.0, plan[1][0]), max(0.0, w_img - tag[2])), hit[1] + hit[3] + 4 * s
        placed.append(tag)
    # the part of the picture to redraw: every box, mark (a knife may reach out of its holder's box) and tag
    rects = [r for _, b, marks, _, t, _, _ in plans
             for r in [b, (t[0], t[1], t[0] + t[2], t[1] + t[3])] + [m for _, m in marks]]
    margin = 18 * s                                            # room for the halo and the shadow
    rx1 = max(0, int(min(r[0] for r in rects) - margin))
    ry1 = max(0, int(min(r[1] for r in rects) - margin))
    rx2 = min(w_img, int(max(r[2] for r in rects) + margin) + 1)
    ry2 = min(h_img, int(max(r[3] for r in rects) + margin) + 1)
    ov = Image.new("RGBa", ((rx2 - rx1) * SS, (ry2 - ry1) * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    def ink(rgb, alpha):
        """A colour for the premultiplied layer."""
        return tuple(c * alpha // 255 for c in rgb) + (alpha,)

    def pt(x, y):
        return (x - rx1) * SS, (y - ry1) * SS

    def rounded(box, radius, width=0, outline=None, fill=None):
        """A rounded box whose outline is centred on the box's edge (Pillow draws outlines inwards)."""
        hw = width / 2
        x1, y1 = pt(box[0] - hw, box[1] - hw)
        x2, y2 = pt(box[2] + hw, box[3] + hw)
        r = max(0.0, min((radius + hw) * SS, (x2 - x1) / 2, (y2 - y1) / 2))
        d.rounded_rectangle([x1, y1, x2, y2], radius=r, fill=fill, outline=outline,
                            width=max(1, round(width * SS)) if outline else 0)

    def stroke(points, width, colour):
        """A thick line with round ends and joints."""
        xy = [pt(x, y) for x, y in points]
        wpx = max(1, round(width * SS))
        d.line(xy, fill=colour, width=wpx, joint="curve")
        for x, y in (xy[0], xy[-1]):
            d.ellipse([x - wpx / 2, y - wpx / 2, x + wpx / 2, y + wpx / 2], fill=colour)

    def radius_of(box):
        return min(max(min(box[2] - box[0], box[3] - box[1]) * 0.08, 6 * s), 14 * s)

    # Pillow replaces the pixels it draws on this layer (no blending), so everything is drawn in passes, back to
    # front: tints, halos, boxes, what people wear or hold, tags. No tint or halo can wipe out a box or a tag.
    for tier, box, *_ in plans:
        if TINT[tier]:
            rounded(box, radius_of(box), fill=ink(TIER_RGB[tier], TINT[tier]))
    for tier, box, *_ in plans:
        if tier in GLOW:                                       # wide and faint to narrow and stronger: a soft halo
            for extra, alpha in ((16 * s, 18), (11 * s, 34), (7 * s, 56)):
                rounded(box, radius_of(box), lw + extra, outline=ink(TIER_RGB[tier], alpha))
    for tier, box, *_ in plans:
        col, radius = TIER_RGB[tier], radius_of(box)
        rounded(box, radius, lw + 2 * edge, outline=ink(EDGE, 120))
        rounded(box, radius, lw, outline=ink(col, 255))
        side = min(box[2] - box[0], box[3] - box[1])
        for path in corner_paths(box, min(max(side * 0.2, 12 * s), 60 * s), radius):
            stroke(path, cw + 2 * edge, ink(EDGE, 140))
            stroke(path, cw, ink(col, 255))
    for tier, box, marks, *_ in plans:                         # what they wear or hold: a light tint, small corners
        col = TIER_RGB[tier]
        for item, m in marks:
            mside = min(m[2] - m[0], m[3] - m[1])
            mr = min(max(mside * 0.1, 3 * s), 8 * s)
            weapon = item in WEAPONS
            rounded(m, mr, fill=ink(col, 80 if weapon else 44))
            if weapon:                                         # the gun or knife itself: outlined all round as well
                rounded(m, mr, 2 * s + 2 * edge, outline=ink(EDGE, 110))
                rounded(m, mr, 2 * s, outline=ink(col, 235))
            mw = 4 * s if weapon else 3 * s
            for path in corner_paths(m, min(max(mside * 0.28, 7 * s), 26 * s), mr, steps=5):
                stroke(path, mw + 2 * edge, ink(EDGE, 140))
                stroke(path, mw, ink(col, 255))
    for tier, box, marks, text, (tx, ty, pw, ph), (left, top), dot in plans:
        col, deep = TIER_RGB[tier], TIER_DEEP[tier]
        # the tag: a soft shadow, the pill, a status dot, the words
        rounded((tx + 1 * s, ty + 3 * s, tx + pw - 1 * s, ty + ph + 4 * s), ph / 2, fill=ink((0, 0, 0), 34))
        rounded((tx, ty + 1.5 * s, tx + pw, ty + ph + 1.5 * s), ph / 2, fill=ink((0, 0, 0), 70))
        rounded((tx, ty, tx + pw, ty + ph), ph / 2, fill=ink(col, 250))
        rounded((tx, ty, tx + pw, ty + ph), ph / 2, 1.2 * s, outline=ink(deep, 150))
        cx, cy = tx + pad_x + dot / 2, ty + ph / 2
        rounded((cx - dot / 2, cy - dot / 2, cx + dot / 2, cy + dot / 2), dot / 2, fill=ink(deep, 255))
        rounded((cx - dot / 2, cy - dot / 2, cx + dot / 2, cy + dot / 2), dot / 2, 1.6 * s, outline=ink((255, 255, 255), 230))
        x, y = pt(tx + pad_x + dot + gap, ty + pad_y)
        d.text((x - left, y - top), text, font=font, fill=ink(TAG_TEXT, 255))
    # averaging each SS x SS block smooths the edges (quicker than a Lanczos resize and the same to the eye); only the
    # part with boxes goes through RGBA and back
    region = img.crop((rx1, ry1, rx2, ry2)).convert("RGBA")
    region.alpha_composite(ov.reduce(SS).convert("RGBA"))
    img.paste(region.convert("RGB"), (rx1, ry1))
    return img


def tag_text(tier, items, thai=True):
    """The status tag on a person's box: the tier, then what they wear - only when they wear something listed."""
    if thai:
        return TIER_TH[tier] + (" · " + ", ".join(ITEM_TH.get(i, i) for i in items) if items else "")
    return tier.upper() + (": " + ", ".join(items) if items else "")


# ------------------------------------------------------------------------------------------------------------ rules
def default_rules():
    return {
        "items": {
            "sunglasses": {"tier": "yellow", "conceals": True},
            "glasses": {"tier": "green", "conceals": False},
            "hat": {"tier": "yellow", "conceals": False},
            "helmet": {"tier": "yellow", "conceals": True},
            "face_mask": {"tier": "yellow", "conceals": True},
            "balaclava": {"tier": "orange", "conceals": True},
            "gun": {"tier": "red", "conceals": False},
            "knife": {"tier": "red", "conceals": False},
        },
        "combo": 2,          # this many face-hiding things at once -> orange (0 = off)
        # gun 0.65: the score the D1 server's own events use (--event-conf). knife 0.45: the console's weapon model
        # scores knives lower than guns; weapons_v3 (in the console since 2026-12-22) at 0.45 finds 86% of hand-held
        # knives (Haris test) and rings for 1.7% of web pictures with no weapon (reports\BENCHMARK_weapons_v3.md);
        # 3 looks of 5 are still needed before red
        "scores": {"person": 0.45, "sunglasses": 0.40, "glasses": 0.45, "hat": 0.45, "helmet": 0.45,
                   "face_mask": 0.40, "balaclava": 0.40, "gun": 0.65, "knife": 0.45},
        "confirm": 3,        # a thing counts once seen on the person in this many of the last `window` looks
        "window": 5,
        "hold_s": 3.0,       # ...and keeps counting this long after it was last seen (a turned head, a missed frame)
    }


def check_rules(data):
    """Validate operator rules (from the UI); returns a clean copy or raises ValueError with the reason."""
    if not isinstance(data, dict):
        raise ValueError("Rules must be an object")
    out = default_rules()
    items = data.get("items", {})
    if not isinstance(items, dict):
        raise ValueError("items must be an object")
    for name, r in items.items():
        if name not in ITEMS:
            raise ValueError(f"Unknown item: {name}")
        if not isinstance(r, dict):
            raise ValueError(f"{name}: must be an object")
        tier = r.get("tier", out["items"][name]["tier"])
        if tier not in TIERS:
            raise ValueError(f"{name}: tier must be one of {', '.join(TIERS)}")
        out["items"][name] = {"tier": tier, "conceals": bool(r.get("conceals", out["items"][name]["conceals"]))}
    for key, lo, hi in (("combo", 0, 6), ("confirm", 1, 10), ("window", 1, 20)):
        if key in data:
            try:
                v = int(data[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be a whole number") from exc
            if not lo <= v <= hi:
                raise ValueError(f"{key} must be {lo}..{hi}")
            out[key] = v
    if out["confirm"] > out["window"]:
        raise ValueError("confirm can't be more than window")
    if "hold_s" in data:
        try:
            out["hold_s"] = float(data["hold_s"])
        except (TypeError, ValueError) as exc:
            raise ValueError("hold_s must be a number") from exc
        if not 0 <= out["hold_s"] <= 30:
            raise ValueError("hold_s must be 0..30 seconds")
    scores = data.get("scores", {})
    if not isinstance(scores, dict):
        raise ValueError("scores must be an object")
    for name, v in scores.items():
        if name not in out["scores"]:
            raise ValueError(f"Unknown score: {name}")
        try:
            v = float(v)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"score {name} must be a number") from exc
        if not 0.05 <= v <= 0.95:
            raise ValueError(f"score {name} must be 0.05..0.95")
        out["scores"][name] = round(v, 3)
    return out


def tier_of(present, rules):
    """The tier for the things a person wears now: the highest tier among them; `combo` face-hiding things -> orange."""
    tier, hidden = "green", 0
    for item in present:
        r = rules["items"].get(item)
        if not r:
            continue
        if RANK[r["tier"]] > RANK[tier]:
            tier = r["tier"]
        hidden += bool(r["conceals"])
    if rules["combo"] and hidden >= rules["combo"] and RANK[tier] < RANK["orange"]:
        tier = "orange"
    return tier


# ------------------------------------------------------------------------------------------- people and their things
@dataclass
class Det:
    cls: str
    score: float
    box: tuple          # x1, y1, x2, y2 in the frame's pixels
    implied: str = ""   # a "person" the engine made up: "head" (implied_people) or "weapon" (implied_holders)


def iou(a, b):
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


@dataclass
class Person:
    id: int
    box: tuple
    score: float
    first: float
    last: float
    seen: dict = field(default_factory=dict)        # item -> the last `window` looks (True = on this person)
    item_last: dict = field(default_factory=dict)   # item -> when it last counted (confirmed)
    item_box: dict = field(default_factory=dict)    # item -> its latest box
    tier: str = "green"
    reported: str = "green"                         # the highest tier already made an event for this person
    implied: str = ""                               # as Det.implied: "" for a person the model saw


class PersonTracker:
    """Follows people across frames by box overlap (greedy IoU). The model gives boxes, not identities: a person who
    leaves and comes back is a new person."""

    def __init__(self, iou_min=0.25, lost_s=1.5):
        self.iou_min, self.lost_s = iou_min, lost_s
        self.people, self.next_id = {}, 1

    def update(self, dets, now):
        pairs = sorted(((iou(p.box, d.box), pid, n) for pid, p in self.people.items() for n, d in enumerate(dets)),
                       reverse=True)
        used_p, used_d = set(), set()
        for ov, pid, n in pairs:
            if ov < self.iou_min:
                break
            if pid in used_p or n in used_d:
                continue
            p = self.people[pid]
            p.box, p.score, p.last, p.implied = dets[n].box, dets[n].score, now, dets[n].implied
            used_p.add(pid)
            used_d.add(n)
        for n, d in enumerate(dets):
            if n not in used_d:
                self.people[self.next_id] = Person(self.next_id, d.box, d.score, now, now, implied=d.implied)
                used_p.add(self.next_id)
                self.next_id += 1
        for pid in [pid for pid, p in self.people.items() if now - p.last > self.lost_s]:
            del self.people[pid]
        return [self.people[pid] for pid in sorted(used_p) if pid in self.people]


def implied_people(loose, persons):
    """Close up, the camera may see a face with a mask or sunglasses but not enough of the body for a "person" box:
    a head thing nobody wears then stands for a person of its own (a box from the head down). Things close together
    (one face) share one implied person; no implied person overlaps a real one."""
    out = []
    for d in sorted(loose, key=lambda d: -d.score):
        x1, y1, x2, y2 = d.box
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        if any(p.box[0] <= cx <= p.box[2] and p.box[1] <= cy <= p.box[3] for p in persons):
            continue                                # on someone's body but not on their head: carried, not worn
        w, h = x2 - x1, y2 - y1
        box = (x1 - 0.6 * w, y1 - 0.4 * h, x2 + 0.6 * w, y2 + 2.2 * h)
        if any(iou(box, o.box) > 0.15 for o in out + persons):
            continue
        out.append(Det("person", d.score, tuple(round(v, 1) for v in box), "head"))
    return out


def owner_of(item_box, people):
    """The person whose head region holds this thing: its centre within the person's box sideways (10% margin) and in
    the top half of it (worn things are on the head); the nearest head wins. None when nobody fits."""
    cx, cy = (item_box[0] + item_box[2]) / 2, (item_box[1] + item_box[3]) / 2
    best = None
    for p in people:
        x1, y1, x2, y2 = p.box
        w, h = max(1.0, x2 - x1), max(1.0, y2 - y1)
        if not (x1 - 0.1 * w <= cx <= x2 + 0.1 * w and y1 - 0.15 * h <= cy <= y1 + 0.55 * h):
            continue
        d = (((cx - (x1 + x2) / 2) / w) ** 2 + ((cy - (y1 + 0.12 * h)) / h) ** 2) ** 0.5
        if best is None or d < best[0]:
            best = (d, p)
    return best[1] if best else None


def sc_person(d):
    """A detected person box as a Person for owner_of (before tracking gives it an id)."""
    return Person(0, d.box, d.score, 0.0, 0.0)


def holder_of(weapon_box, people):
    """The person a gun or knife is with: its centre inside their box (15% margin all round - a hand reaches out);
    the person whose centre is nearest wins. Unlike owner_of this is the whole body, not the head. None: nobody."""
    cx, cy = (weapon_box[0] + weapon_box[2]) / 2, (weapon_box[1] + weapon_box[3]) / 2
    best = None
    for p in people:
        x1, y1, x2, y2 = p.box
        w, h = max(1.0, x2 - x1), max(1.0, y2 - y1)
        if not (x1 - 0.15 * w <= cx <= x2 + 0.15 * w and y1 - 0.15 * h <= cy <= y2 + 0.15 * h):
            continue
        d = (((cx - (x1 + x2) / 2) / w) ** 2 + ((cy - (y1 + y2) / 2) / h) ** 2) ** 0.5
        if best is None or d < best[0]:
            best = (d, p)
    return best[1] if best else None


HOLD_PAD = 0.25     # an implied holder's box: the weapon's box with this much of its size added on every side


def implied_holders(unheld, others):
    """A gun or knife with no person around it (the holder out of the picture, or the knife on a counter) still gets
    a box of its own, so it is tracked, confirmed and shown red like a person would be."""
    out = []
    for d in sorted(unheld, key=lambda d: -d.score):
        x1, y1, x2, y2 = d.box
        w, h = x2 - x1, y2 - y1
        box = (x1 - HOLD_PAD * w, y1 - HOLD_PAD * h, x2 + HOLD_PAD * w, y2 + HOLD_PAD * h)
        if any(iou(box, o.box) > 0.3 for o in out):
            continue
        out.append(Det("person", d.score, tuple(round(v, 1) for v in box), "weapon"))
    return out


def weapon_box_of(holder_box):
    """The weapon's own box inside an implied holder's box (implied_holders, undone)."""
    x1, y1, x2, y2 = holder_box
    dx, dy = (x2 - x1) * HOLD_PAD / (1 + 2 * HOLD_PAD), (y2 - y1) * HOLD_PAD / (1 + 2 * HOLD_PAD)
    return x1 + dx, y1 + dy, x2 - dx, y2 - dy


class TierEngine:
    """People, the things on them and their tiers, one frame at a time (no camera, no model: tests feed it Dets)."""

    def __init__(self, rules=None):
        self.rules = rules or default_rules()
        self.tracker = PersonTracker()

    def step(self, dets, now):
        """dets: every Det of one frame. Returns (people seen now, things nobody wears, [(person, new tier)] rises)."""
        r = self.rules
        persons = [d for d in dets if d.cls == "person" and d.score >= r["scores"]["person"]]
        worn = [d for d in dets if d.cls in WORN and d.score >= r["scores"].get(d.cls, 0.5)]
        arms = [d for d in dets if d.cls in WEAPONS and d.score >= r["scores"].get(d.cls, 0.65)]
        # a worn thing that falls in no detected person's head region implies a person of its own (close-ups)
        orphans = [it for it in worn if all(owner_of(it.box, [sc_person(p)]) is None for p in persons)]
        implied = implied_people(orphans, persons)
        # a gun or knife with nobody around it gets a box of its own (see implied_holders)
        near = [sc_person(p) for p in persons + implied]
        holders = implied_holders([a for a in arms if holder_of(a.box, near) is None], persons + implied)
        people = self.tracker.update(persons + implied + holders, now)
        found, loose = {}, []
        for it in worn + arms:
            p = owner_of(it.box, people) if it.cls in WORN else holder_of(it.box, people)
            if p is None:
                loose.append(it)
                continue
            if it.score > found.setdefault(p.id, {}).get(it.cls, (0, None))[0]:
                found[p.id][it.cls] = (it.score, it.box)
        rises = []
        for p in people:
            mine = found.get(p.id, {})
            for item in ITEMS:
                looks = p.seen.get(item)
                if looks is None or looks.maxlen != r["window"]:
                    looks = p.seen[item] = deque(looks or (), maxlen=r["window"])
                looks.append(item in mine)
                if item in mine:
                    p.item_box[item] = mine[item][1]
                if sum(looks) >= r["confirm"]:
                    p.item_last[item] = now
            p.tier = tier_of(self.present(p, now), r)
            if RANK[p.tier] > RANK[p.reported]:
                p.reported = p.tier
                rises.append((p, p.tier))
        return people, loose, rises

    def present(self, p, now):
        return sorted(i for i, t in p.item_last.items() if now - t <= self.rules["hold_s"])


# --------------------------------------------------------------------------------------------------------- the model
class OnnxDetector:
    """The screening model (Ultralytics YOLO26, exported end to end: at most 300 final boxes, no NMS needed) on the
    CPU with onnxruntime. Class names and input size come from the file's own metadata."""

    def __init__(self, path, threads=4, low=0.2):
        import numpy as np
        import onnxruntime as ort
        self.np, self.low = np, low
        so = ort.SessionOptions()
        so.intra_op_num_threads, so.inter_op_num_threads = max(1, int(threads)), 1
        self.sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
        meta = self.sess.get_modelmeta().custom_metadata_map
        self.names = {int(k): v for k, v in ast.literal_eval(meta.get("names", "{}")).items()}
        inp = self.sess.get_inputs()[0]
        self.input = inp.name
        self.h, self.w = (int(inp.shape[2]), int(inp.shape[3])) if isinstance(inp.shape[2], int) else (640, 640)
        out = self.sess.get_outputs()[0].shape
        if len(out) != 3 or out[-1] != 6:
            raise ValueError(f"Expected an end-to-end export (boxes x 6), got output {out}")
        self.name = f"{Path(path).name} ({', '.join(self.names.values())})"

    def detect(self, bgr):
        import cv2
        np = self.np
        H, W = bgr.shape[:2]
        r = min(self.h / H, self.w / W)
        nh, nw = round(H * r), round(W * r)
        top, left = (self.h - nh) // 2, (self.w - nw) // 2
        img = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR) if (nh, nw) != (H, W) else bgr
        canvas = np.full((self.h, self.w, 3), 114, np.uint8)
        canvas[top:top + nh, left:left + nw] = img
        blob = np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1), dtype=np.float32)[None] / 255.0
        rows = self.sess.run(None, {self.input: blob})[0][0]
        out = []
        for x1, y1, x2, y2, s, c in rows:
            if s < self.low:
                continue
            name = self.names.get(int(c))
            if not name:
                continue
            b = (max(0.0, (x1 - left) / r), max(0.0, (y1 - top) / r), min(float(W), (x2 - left) / r),
                 min(float(H), (y2 - top) / r))
            if b[2] - b[0] >= 2 and b[3] - b[1] >= 2:
                out.append(Det(name, float(s), tuple(round(v, 1) for v in b)))
        return out


# ----------------------------------------------------------------------------------------------------- frame sources
def jpegs_in(chunks):
    """JPEG pictures out of an MJPEG byte stream (the D1 server's multipart parts carry no length: cut at the JPEG
    start/end markers, which OpenCV's encoder never puts inside the picture data)."""
    buf = b""
    for chunk in chunks:
        buf += chunk
        while True:
            a = buf.find(b"\xff\xd8")
            if a < 0:
                buf = buf[-1:]
                break
            b = buf.find(b"\xff\xd9", a + 2)
            if b < 0:
                buf = buf[a:]
                if len(buf) > 8_000_000:            # garbage, not a picture: start over
                    buf = b""
                break
            yield buf[a:b + 2]
            buf = buf[b + 2:]


class LatestFrame:
    """The newest camera picture (JPEG bytes or a decoded frame), handed from the reader to the analyser."""

    def __init__(self):
        self.cv = threading.Condition()
        self.value, self.seq, self.at = None, 0, 0.0

    def put(self, value):
        with self.cv:
            self.value, self.seq, self.at = value, self.seq + 1, time.time()
            self.cv.notify_all()

    def wait_new(self, seen, timeout):
        with self.cv:
            self.cv.wait_for(lambda: self.seq != seen, timeout)
            return self.seq, self.value, self.at


def read_source(source, d1_base, out, stop, status):
    """Feed `out` until `stop`: "d1" = the D1 server's /preview MJPEG; else an OpenCV source (a video file - played at
    its own speed, looping - a webcam number, or an rtsp:// URL). Reconnects after 2 s."""
    while not stop.is_set():
        try:
            if source == "d1":
                status("waiting", f"Reading the D1 camera from {d1_base}/preview")
                with NO_PROXY.open(d1_base + "/preview", timeout=5) as r:
                    status("running", "")
                    chunks = iter(lambda: r.read1(65536), b"")
                    for jpg in jpegs_in(chunks):
                        out.put(jpg)
                        if stop.is_set():
                            return
            else:
                import cv2
                src = int(source) if str(source).isdecimal() else str(source)
                cap = cv2.VideoCapture(src)
                if not cap.isOpened():
                    raise RuntimeError(f"Can't open {source}")
                is_file = isinstance(src, str) and os.path.isfile(src)
                step = 1.0 / (cap.get(cv2.CAP_PROP_FPS) or 25.0) if is_file else 0.0
                status("running", "")
                try:
                    nxt = time.monotonic()
                    while not stop.is_set():
                        ok, frame = cap.read()
                        if not ok:
                            if is_file:
                                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                                continue
                            raise RuntimeError("Camera read failed")
                        out.put(frame)
                        if step:
                            nxt += step
                            stop.wait(max(0.0, nxt - time.monotonic()))
                finally:
                    cap.release()
        except Exception as exc:                    # no D1 server yet, camera gone: say so and try again
            status("waiting", f"No camera picture ({getattr(exc, 'reason', exc)}) - retrying")
        stop.wait(2.0)


# ------------------------------------------------------------------------------------------------------- red alerts
class RedWatch:
    """New red (weapon) events of the D1 server -> alerts. Events the D1 already had when the console first saw it
    are not alerts (a restarted console must not ring for old ones); an event reviewed anywhere (here, or in the D1's
    own panel) stops ringing."""

    def __init__(self, d1, on_red, on_review, since=None):
        self.d1, self.on_red, self.on_review = d1, on_red, on_review
        self.since = time.time() if since is None else since      # events from before this are history, not alerts
        self.known = None
        self.ok = False

    def _older(self, e):
        from datetime import datetime
        try:
            return datetime.fromisoformat(str(e.get("time"))).timestamp() < self.since
        except ValueError:
            return True

    def poll(self):
        if not self.d1.reachable():
            self.ok = False
            return False
        status, data = self.d1.relay("GET", "/api/events")
        events = data.get("events", []) if status == 200 and isinstance(data, dict) else []
        self.ok = status == 200
        if self.known is None:                      # first look: what was there before the console started is history
            self.known = {e.get("id") for e in events if self._older(e)}
        for e in reversed(events):                  # the D1 lists newest first
            if e.get("id") in self.known:
                if e.get("review") and e.get("review") != "pending":
                    self.on_review(e.get("id"), e.get("review"))
                continue
            self.known.add(e.get("id"))
            if e.get("tier") == "red" and e.get("review", "pending") == "pending":
                self.on_red(e)
        return True


# ---------------------------------------------------------------------------------------------------------- service
class Screening:
    """The screening loop (a reader thread + an analyser thread), its events and the red alerts."""

    def __init__(self, cfg, d1, data_dir, model_path=None, detector=None, log=None, weapons=None, weapons_path=None):
        self.cfg, self.d1, self.log = cfg, d1, log
        self.dir = Path(data_dir)
        self.model_path = Path(model_path) if model_path else Path(__file__).resolve().parent.parent / "data" / "models" / "screening" / "screening.onnx"
        self.detector = detector
        # the console's own gun/knife model (tools\screening, weapons profile) - optional; see red_from_console()
        self.weapons_path = Path(weapons_path) if weapons_path else self.model_path.with_name("weapons.onnx")
        self.weapons = weapons
        self.lock = threading.RLock()
        self.rules = self._load_rules()
        self.engine = TierEngine(self.rules)
        self.status, self.detail = "off", ""
        self.stop_evt, self.threads = None, []
        self.frame = LatestFrame()
        self.view = None                            # the newest analysed frame, annotated (JPEG bytes)
        self.view_seq = 0
        self.people, self.loose, self.size = [], [], None
        self.fps, self.infer_ms, self.analysed_at = 0.0, 0.0, 0.0
        self.events = deque(maxlen=200)
        self.totals = {t: 0 for t in TIERS}
        self.alerts = []                            # red alerts, newest last
        self.redwatch = RedWatch(d1, self._d1_red, self._d1_reviewed) if d1 is not None else None
        self._load_events()

    # ---------------------------------------------------------------- storage
    def _load_rules(self):
        try:
            return check_rules(json.loads((self.dir / "rules.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return default_rules()

    def set_rules(self, data):
        rules = check_rules(data)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "rules.json.tmp"
        tmp.write_text(json.dumps(rules, indent=2), encoding="utf-8")
        os.replace(tmp, self.dir / "rules.json")
        with self.lock:
            self.rules = rules
            self.engine.rules = rules
        return rules

    def _load_events(self):
        try:
            lines = (self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines()[-400:]
        except OSError:
            return
        latest = {}
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            latest[e.get("id")] = e                 # a review is appended as a newer copy of the event
        for e in list(latest.values())[-200:]:
            self.events.append(e)

    def _write_event(self, e):
        self.dir.mkdir(parents=True, exist_ok=True)
        with (self.dir / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    def _prune_snapshots(self):
        folder = self.dir / "events"
        try:
            pics = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return
        for p in pics[:-KEEP_SNAPSHOTS]:
            try:
                p.unlink()
            except OSError:
                pass

    # ----------------------------------------------------------------- alerts
    def _alert(self, a):
        with self.lock:
            if any(x["id"] == a["id"] for x in self.alerts):
                return
            self.alerts.append(a)
            del self.alerts[:-50]
        if self.log:
            self.log.add("ALERT", f"RED: {a['label']} ({a['source']}) - {a['reason']}")

    # Where red (gun/knife) alerts come from - setting "screening_red_source":
    #   auto    = the console's own weapon model while screening runs with it, else the D1's events (default);
    #   d1      = the D1 server's events (its models/best.pt) only;
    #   console = the console's weapon model only (no red while screening is off);
    #   both    = both (the same weapon can then ring twice).
    def red_source(self):
        v = str(self.cfg.get("screening_red_source", "auto"))
        return v if v in RED_SOURCES else "auto"

    def red_from_console(self):
        if self.weapons is None and not self.weapons_path.is_file():
            return False
        return self.red_source() in ("auto", "console", "both")

    def red_from_d1(self):
        src = self.red_source()
        if src == "auto":
            return not (self.running() and self.weapons is not None)
        return src in ("d1", "both")

    def _d1_red(self, e):
        if not self.red_from_d1():                  # the console's own weapon model answers for red now
            return
        self._alert({"id": e.get("id"), "source": "d1", "label": e.get("label", "weapon"),
                     "reason": e.get("reason", "Weapon-like object"), "confidence": e.get("confidence"),
                     "time": time.time(), "d1_time": e.get("time"), "acked": False, "verdict": None,
                     "evidence": f"/evidence/{e.get('id')}.jpg"})

    def _d1_reviewed(self, event_id, verdict):
        with self.lock:
            for a in self.alerts:
                if a["id"] == event_id and not a["acked"]:
                    a["acked"], a["verdict"] = True, verdict

    def ack(self, alert_id, verdict=None):
        """Answer a red alert. A verdict (confirmed / false_alarm) on a D1 alert is also sent to the D1 as its review."""
        if verdict not in (None, "confirmed", "false_alarm"):
            raise ValueError("verdict must be confirmed or false_alarm")
        with self.lock:
            a = next((x for x in self.alerts if x["id"] == alert_id), None)
        if a is None:
            raise KeyError(alert_id)
        if verdict and a["source"] == "d1" and self.d1 is not None:
            status, _ = self.d1.relay("POST", f"/api/events/{alert_id}/review", {"verdict": verdict})
            if status >= 400:
                raise RuntimeError(f"The D1 refused the review (HTTP {status})")
        if verdict and a["source"] == "screening":
            self.review(alert_id, verdict)
        with self.lock:
            a["acked"], a["verdict"] = True, verdict or a["verdict"]
        return dict(a)

    def review(self, event_id, verdict):
        if verdict not in ("confirmed", "false_alarm"):
            raise ValueError("verdict must be confirmed or false_alarm")
        with self.lock:
            e = next((x for x in self.events if x["id"] == event_id), None)
            if e is None:
                raise KeyError(event_id)
            e["review"] = verdict
            self._write_event(e)
            return dict(e)

    def poll_red(self):
        if self.redwatch is None:
            return False
        try:
            return self.redwatch.poll()
        except Exception:                            # D1 gone mid-poll: try again next time
            return False

    # ------------------------------------------------------------------ loop
    def set_status(self, status, detail):
        with self.lock:
            if self.status == "off":                # stopped meanwhile: a late reader line must not revive it
                return
            self.status, self.detail = status, detail

    def start(self):
        with self.lock:
            if self.stop_evt is not None:
                return
            if self.detector is None:
                if not self.model_path.is_file():
                    self.status, self.detail = "error", (f"Screening model missing: {self.model_path} - build it with "
                                                         "tools\\screening (README.md there)")
                    raise FileNotFoundError(self.detail)
                self.detector = OnnxDetector(self.model_path, threads=self.cfg.get("screening_threads", 4))
            if self.weapons is None and self.weapons_path.is_file():
                try:
                    self.weapons = OnnxDetector(self.weapons_path, threads=self.cfg.get("screening_threads", 4))
                except Exception as exc:            # a broken weapon model: screening still runs, red stays the D1's
                    self.weapons = None
                    if self.log:
                        self.log.add("FAILED", f"Weapon model not loaded ({self.weapons_path.name}): {exc}")
            self.stop_evt = threading.Event()
            self.status, self.detail = "starting", ""
            self.engine = TierEngine(self.rules)
            stop = self.stop_evt
            source = str(self.cfg.get("screening_source") or "d1")
            base = self.d1.base() if self.d1 is not None else "http://127.0.0.1:8080"
            self.threads = [threading.Thread(target=read_source, args=(source, base, self.frame, stop, self.set_status),
                                             daemon=True, name="screening-reader"),
                            threading.Thread(target=self._analyse, args=(stop,), daemon=True, name="screening")]
        for t in self.threads:
            t.start()

    def stop(self):
        with self.lock:
            stop, self.stop_evt = self.stop_evt, None
            self.status, self.detail = "off", ""
            self.people, self.loose = [], []
        if stop is not None:
            stop.set()

    def running(self):
        return self.stop_evt is not None

    def _analyse(self, stop):
        import cv2
        import numpy as np
        seen, stamps = 0, deque(maxlen=20)
        while not stop.is_set():
            period = 1.0 / max(0.5, float(self.cfg.get("screening_fps", 6)))
            started = time.monotonic()
            seq, value, at = self.frame.wait_new(seen, 1.0)
            if seq == seen or value is None:
                continue
            seen = seq
            if time.time() - at > 3:
                continue
            frame = cv2.imdecode(np.frombuffer(value, np.uint8), cv2.IMREAD_COLOR) if isinstance(value, bytes) else value
            if frame is None:
                continue
            try:
                t0 = time.perf_counter()
                dets = self.detector.detect(frame)
                if self.weapons is not None and self.red_from_console():
                    dets += [d for d in self.weapons.detect(frame) if d.cls in WEAPONS]
                ms = (time.perf_counter() - t0) * 1000
                self.analyse_frame(frame, dets, time.time(), ms)
            except Exception as exc:                # a broken model or frame: show why, keep trying
                self.set_status("error", f"Screening stopped on a frame: {exc}")
                stop.wait(2.0)
                continue
            stamps.append(time.monotonic())
            with self.lock:
                self.fps = (len(stamps) - 1) / (stamps[-1] - stamps[0]) if len(stamps) > 1 and stamps[-1] > stamps[0] else 0.0
            stop.wait(max(0.0, period - (time.monotonic() - started)))

    def analyse_frame(self, frame, dets, now, ms=0.0):
        """One analysed frame: tiers, events for rises, the annotated view. Also called directly by tests."""
        with self.lock:
            people, loose, rises = self.engine.step(dets, now)
            present = {p.id: self.engine.present(p, now) for p in people}
        view = self.draw(frame, people, loose, present)
        new = []
        for p, tier in rises:
            e = {"id": uuid.uuid4().hex, "time": now, "tier": tier, "items": present[p.id], "person": p.id,
                 "source": str(self.cfg.get("screening_source") or "d1"), "review": "pending" if tier in ("orange", "red") else "noted"}
            new.append(e)
        if new:
            folder = self.dir / "events"
            folder.mkdir(parents=True, exist_ok=True)
            for e in new:
                try:
                    (folder / f"{e['id']}.jpg").write_bytes(view)
                except OSError:
                    pass
                self._write_event(e)
            self._prune_snapshots()
        with self.lock:
            self.people = [{"id": p.id, "box": list(p.box), "tier": p.tier, "items": present[p.id],
                            "item_boxes": {i: list(p.item_box[i]) for i in present[p.id] if i in p.item_box}}
                           for p in people]
            self.loose = [{"cls": d.cls, "score": round(d.score, 2), "box": list(d.box)} for d in loose]
            self.size = [int(frame.shape[1]), int(frame.shape[0])]
            self.infer_ms, self.analysed_at = round(ms, 1), now
            self.view, self.view_seq = view, self.view_seq + 1
            if self.status != "off":
                self.status, self.detail = "running", ""
            for e in new:
                self.events.append(e)
                self.totals[e["tier"]] += 1
        for e in new:
            if self.log and e["tier"] in ("orange", "red"):
                self.log.add("ALERT", f"Screening {e['tier']}: {', '.join(e['items'])}")
            if e["tier"] != "red":
                continue
            arms = [i for i in e["items"] if i in WEAPONS]
            if arms and not self.red_from_console():
                continue                            # red for weapons comes from the D1's events in this setting
            self._alert({"id": e["id"], "source": "screening", "label": ", ".join(arms or e["items"]) or "screening",
                         "reason": ("Weapon-like object (console weapon model); who holds it is not determined" if arms
                                    else "A thing set to red in the screening rules"), "confidence": None,
                         "time": now, "acked": False, "verdict": None,
                         "evidence": f"/api/screening/events/{e['id']}.jpg"})
        return new

    def draw(self, frame, people, loose, present):
        """The picture with each person's box in their tier's pastel colour and a status tag: the tier, then the
        things they wear (nothing more when they wear nothing on the list). Things on nobody are not drawn."""
        import io
        from PIL import Image
        img = Image.fromarray(frame[:, :, ::-1].copy())          # BGR -> RGB
        if people:
            img = overlay_people(img, people, present)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=82)
        return out.getvalue()

    # ---------------------------------------------------------------- reports
    def brief(self):
        """For /api/state (every page, every second): the red alerts still ringing and the tiers in view now."""
        with self.lock:
            now = {t: 0 for t in TIERS[:3]}
            for p in self.people:
                now[p["tier"]] = now.get(p["tier"], 0) + 1
            return {"on": self.running(), "status": self.status,
                    "alerts": [dict(a) for a in self.alerts if not a["acked"]][-5:],
                    "now": now, "recent": [{"id": e["id"], "tier": e["tier"], "items": e["items"], "time": e["time"]}
                                           for e in list(self.events)[-5:]]}

    def snapshot(self):
        with self.lock:
            fresh = self.analysed_at and time.time() - self.analysed_at < 3
            return {
                "on": self.running(), "status": self.status, "detail": self.detail,
                "source": str(self.cfg.get("screening_source") or "d1"),
                "model": getattr(self.detector, "name", None) or (self.model_path.name if self.model_path.is_file() else None),
                "model_found": self.detector is not None or self.model_path.is_file(),
                "fps": round(self.fps, 1), "infer_ms": self.infer_ms,
                "size": self.size, "people": self.people if fresh else [], "loose": self.loose if fresh else [],
                "rules": self.rules, "items_th": ITEM_TH, "totals": dict(self.totals),
                "events": [dict(e) for e in reversed(list(self.events)[-60:])],
                "alerts": [dict(a) for a in reversed(self.alerts[-20:])],
                "red_watch": bool(self.redwatch and self.redwatch.ok),
                "weapons_model": getattr(self.weapons, "name", None) or (self.weapons_path.name if self.weapons_path.is_file() else None),
                "red_source": self.red_source(),
                # what answers for red right now: "console", "d1" or "both"
                "red_now": "both" if self.red_from_d1() and self.running() and self.weapons is not None and self.red_from_console()
                           else ("console" if self.running() and self.weapons is not None and self.red_from_console() else "d1"),
            }

    def view_jpeg(self):
        with self.lock:
            return self.view_seq, self.view

    def snapshot_path(self, event_id):
        if len(event_id) != 32 or any(c not in "0123456789abcdef" for c in event_id):
            return None
        p = self.dir / "events" / f"{event_id}.jpg"
        return p if p.is_file() else None
