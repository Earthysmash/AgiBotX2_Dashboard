"""Offline test of the face-greeting structure (x2console/greeter.py): which of the 5 head cameras to rely on, and
the greeting rules. Made-up camera frames and faces; no robot, no face detector.
Run: .venv\\Scripts\\python.exe tests\\test_greeter.py"""
import io
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from x2console import greeter as g  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


rnd = random.Random(3)
base = Image.new("RGB", (640, 480), (110, 120, 130))
d = ImageDraw.Draw(base)
for _ in range(60):                                      # a busy, colourful, sharp scene
    x, y = rnd.randrange(600), rnd.randrange(440)
    d.rectangle([x, y, x + rnd.randrange(10, 80), y + rnd.randrange(10, 80)],
                fill=(rnd.randrange(40, 230), rnd.randrange(40, 230), rnd.randrange(40, 230)))


def jpeg(img):
    b = io.BytesIO()
    img.save(b, "JPEG", quality=85)
    return b.getvalue()


GOOD = jpeg(base)
DARK = jpeg(base.point(lambda v: v // 10))
DIM = jpeg(base.point(lambda v: v * 4 // 10))
GREY = jpeg(base.convert("L").convert("RGB"))
BLUR = jpeg(base.filter(ImageFilter.GaussianBlur(10)))
SMALL = jpeg(base.resize((320, 240)))

q = {k: g.picture_quality(v) for k, v in (("good", GOOD), ("dark", DARK), ("grey", GREY), ("blur", BLUR), ("small", SMALL))}
f = {k: g.quality_factor(v) for k, v in q.items()}
check("picture measurements: dark, grey, blurred and small pictures all score below a good one",
      f["good"] > max(f["dark"], f["grey"], f["blur"], f["small"]) and f["dark"] < 0.1 and not q["grey"]["colour"] and q["good"]["colour"],
      str(f))

T0 = 1_000_000.0


def feed(r, t0, t1, frames):
    """frames: {camera: jpeg or None (not sending)}, one frame a second from t0 to t1."""
    t = t0
    while t < t1:
        for name, data in frames.items():
            if data is not None:
                r.add_frame(name, data, t)
        t += 1.0


# the ranking mechanics on a fixed table (the real priors changed on 2026-12-16: the RGB-D camera looks at the floor)
MECH = {**g.CAMERA_INFO, "Head front (RGB-D)": {**g.CAMERA_INFO["Head front (RGB-D)"], "prior": 1.0},
        "Head centre": {**g.CAMERA_INFO["Head centre"], "prior": 0.9}}
r = g.CameraRanker(MECH)
check("no frames yet: nothing to rely on", r.choose(T0) is None and all(x["why"] == "no frames yet" for x in r.ranking(T0)))
ALL = {name: GOOD for name in g.CAMERA_INFO}
real = g.CameraRanker()
feed(real, T0, T0 + 10, ALL)
check("the real table: all sending good pictures, the eye-height head-centre camera is relied on (the RGB-D one looks at the floor)",
      real.choose(T0 + 10) == "Head centre" and real.ranking(T0 + 10)[0]["camera"] == "Head centre")
feed(r, T0, T0 + 10, ALL)
order = [x["camera"] for x in r.ranking(T0 + 10)]
check("all 5 cameras sending good pictures: the front RGB-D first, the rear one last", order[0] == "Head front (RGB-D)"
      and order[1] == "Head centre" and order[-1] == "Head rear" and r.choose(T0 + 10) == "Head front (RGB-D)", str(order))

frames = dict(ALL, **{"Head front (RGB-D)": DIM})
feed(r, T0 + 10, T0 + 16, frames)
rows = {x["camera"]: x for x in r.ranking(T0 + 16)}
check("the RGB-D picture gets dim but still usable: the choice waits before moving (no flip-flopping)",
      r.ranking(T0 + 16)[0]["camera"] == "Head centre" and r.choose(T0 + 16) == "Head front (RGB-D)"
      and "too dark" in rows["Head front (RGB-D)"]["why"], rows["Head front (RGB-D)"]["why"])
feed(r, T0 + 16, T0 + 28, frames)
check("...and moves to the head centre camera once that has stayed clearly better", r.choose(T0 + 28) == "Head centre")
rb = g.CameraRanker(MECH)
feed(rb, T0, T0 + 10, ALL)
rb.choose(T0 + 10)
feed(rb, T0 + 10, T0 + 16, dict(ALL, **{"Head front (RGB-D)": DARK}))
check("a black (unusable) picture is dropped at once", rb.choose(T0 + 16) == "Head centre")

r2 = g.CameraRanker(MECH)
feed(r2, T0, T0 + 10, ALL)
r2.choose(T0 + 10)
feed(r2, T0 + 10, T0 + 17, dict(ALL, **{"Head front (RGB-D)": None}))
rows = {x["camera"]: x for x in r2.ranking(T0 + 17)}
check("the chosen camera stops sending: the choice moves at once",
      r2.choose(T0 + 17) == "Head centre" and rows["Head front (RGB-D)"]["score"] == 0
      and rows["Head front (RGB-D)"]["why"] == "stopped sending", rows["Head front (RGB-D)"]["why"])

r3 = g.CameraRanker(MECH)
feed(r3, T0, T0 + 10, dict(ALL, **{"Stereo left": GREY, "Stereo right": BLUR}))
rows = {x["camera"]: x for x in r3.ranking(T0 + 10)}
check("grey and blurred pictures are named as the reason they score lower",
      "grey" in rows["Stereo left"]["why"] and "blurred" in rows["Stereo right"]["why"]
      and rows["Stereo left"]["score"] < rows["Head centre"]["score"], f"{rows['Stereo left']['why']} / {rows['Stereo right']['why']}")

for t in range(5):                                       # people in front: only the head centre camera sees them
    r3.add_faces("Head centre", 2, T0 + 6 + t)
    r3.add_faces("Head front (RGB-D)", 0, T0 + 6 + t)
check("while people are around, the camera that actually sees their faces moves up",
      r3.ranking(T0 + 10)[0]["camera"] == "Head centre", str([(x["camera"], x["score"]) for x in r3.ranking(T0 + 10)][:2]))

# ---- greeting rules
NOON = time.mktime((2026, 12, 15, 10, 0, 0, 0, 0, -1))
near, far = (0.4, 0.3, 0.12, 0.18), (0.45, 0.4, 0.04, 0.06)
gr = g.Greeter()
check("a face far away is not greeted", gr.update([g.Face(far)], NOON)["greet"] is False)
d1 = gr.update([g.Face(near)], NOON + 1.0)
check("a close face facing the robot: wait to see the person stays", d1["greet"] is False and "waiting" in d1["reason"], d1["reason"])
d2 = gr.update([g.Face((0.41, 0.3, 0.12, 0.18))], NOON + 2.5)
check("...greeted once they stayed (a moving face is still the same person)", d2["greet"] is True and d2["track"] is not None, str(d2))
d3 = gr.update([g.Face(near)], NOON + 4.0)
check("the same person is not greeted again", d3["greet"] is False and "already greeted" in d3["reason"], d3["reason"])
other = (0.05, 0.3, 0.12, 0.18)
gr.update([g.Face(near), g.Face(other)], NOON + 5.0)
d4 = gr.update([g.Face(near), g.Face(other)], NOON + 6.5)
check("a second person within the gap between greetings waits", d4["greet"] is False and "ago" in d4["reason"], d4["reason"])
gr.update([g.Face(other)], NOON + 47.0)
d5 = gr.update([g.Face(other)], NOON + 48.5)
check("...and is greeted once the gap is over", d5["greet"] is True, str(d5))

busy = g.Greeter()
busy.update([g.Face(near)], NOON)
check("never while the robot is busy", busy.update([g.Face(near)], NOON + 1.5, busy=True)["reason"] == "the robot is busy")
late = g.Greeter(g.GreetRules(hours=("08:30", "09:00")))
late.update([g.Face(near)], NOON)
check("only in greeting hours", late.update([g.Face(near)], NOON + 1.5)["reason"] == "outside greeting hours")
depth = g.Greeter()
depth.update([g.Face(far, distance_m=1.5)], NOON)
dd = depth.update([g.Face(far, distance_m=1.5)], NOON + 1.5)
depth2 = g.Greeter()
depth2.update([g.Face(near, distance_m=3.0)], NOON)
check("with depth, the measured distance decides (a small face 1.5 m away yes, a big one 3 m away no)",
      dd["greet"] is True and depth2.update([g.Face(near, distance_m=3.0)], NOON + 1.5)["greet"] is False)
side = g.Greeter()
side.update([g.Face(near, frontal=False)], NOON)
check("someone close but not looking at the robot (walking past) is not greeted",
      side.update([g.Face(near, frontal=False)], NOON + 1.5)["greet"] is False)
turned = g.Greeter()
turned.update([g.Face(near, yaw=0.4)], NOON)
check("a face turned away (nose well off the middle of the eyes) is not greeted either",
      turned.update([g.Face(near, yaw=0.4)], NOON + 1.6)["greet"] is False)

# once per person, even when their face drops out for a moment (turned away, a missed frame)
once = g.Greeter()
spot = (0.40, 0.30, 0.10, 0.14)
once.update([g.Face(spot, distance_m=0.8)], NOON)
first = once.update([g.Face(spot, distance_m=0.8)], NOON + 1.6)
once.update([], NOON + 4.0)                                           # turned away
for k in range(10):                                                   # back, facing the robot, past the 45 s gap
    later = once.update([g.Face((0.41, 0.31, 0.10, 0.14), distance_m=0.8)], NOON + 50 + k * 0.5)
check("someone greeted who turned away and back (same spot) is not greeted again, even after the gap", first["greet"]
      and not later["greet"] and "already greeted" in later["reason"], f"{first['reason']} | {later['reason']}")
for k in range(10):
    newer = once.update([g.Face(spot, distance_m=0.8)], NOON + 200 + k * 0.5)
    if newer["greet"]:
        break
check("...but someone at that spot a few minutes later is a new visitor", newer["greet"], newer["reason"])

# clothing colour under a face (synthetic pictures: a face box, a top below it)
import numpy as np  # noqa: E402
def shirt(bgr, size=(480, 640)):
    img = np.full((*size, 3), 90, np.uint8)
    img[200:420, 220:420] = bgr                                     # the top, below a face at (280, 100, 80, 80)
    return img
for bgr, name in (((30, 30, 200), "แดง"), ((20, 20, 20), "ดำ"), ((235, 235, 235), "ขาว"), ((160, 60, 20), "น้ำเงิน"),
                  ((40, 150, 40), "เขียว"), ((60, 200, 240), "เหลือง")):
    got = g.clothing_colour(shirt(bgr), (280, 100, 80, 80))
    check(f"clothing colour: a {name} top is named {name}", got == name, str(got))
check("...a face at the bottom edge (no top in the picture) gives no colour", g.clothing_colour(shirt((30, 30, 200)), (280, 440, 80, 30)) is None)
stripes = shirt((30, 30, 200))
stripes[200:420:2, 220:420] = (40, 150, 40)
stripes[200:420:3, 220:420] = (235, 235, 235)
check("...a busy pattern with no main colour gives none rather than a guess", g.clothing_colour(stripes, (280, 100, 80, 80)) is None,
      str(g.clothing_colour(stripes, (280, 100, 80, 80))))
col = g.Greeter()
col.update([g.Face(near, colour="แดง")], NOON)
cd = col.update([g.Face(near, colour="แดง")], NOON + 1.6)
check("the greeting carries the colour seen while they stood there", cd["greet"] and cd.get("colour") == "แดง", str(cd))

# the YuNet detector: a row of its output -> distance from the face's width, and whether it looks at the robot
from types import SimpleNamespace  # noqa: E402
fake = SimpleNamespace(fx=689.5, native_width=1280, frontal_max=0.25)
row = [280, 100, 60, 75, 295, 130, 325, 130, 310, 150, 300, 170, 320, 170, 0.93]
f = g.YuNetDetector.face(fake, row, 640, 360)
check("a 60 px face on the 640 px picture is ~0.86 m away and looks straight at the robot",
      abs(f.distance_m - 0.86) < 0.02 and f.frontal and f.yaw == 0.0 and f.score == 0.93, str(f))
row2 = list(row)
row2[8] = 322
f2 = g.YuNetDetector.face(fake, row2, 640, 360)
check("...with the nose 0.4 eye-widths off the middle it looks away", not f2.frontal and abs(f2.yaw - 0.4) < 0.01, str(f2))
model = ROOT / "data" / "models" / "yunet" / "face_detection_yunet_2023mar.onnx"
if model.exists():
    import cv2  # noqa: E402
    import numpy as np  # noqa: E402
    det = g.YuNetDetector(model)
    ok, blank = cv2.imencode(".jpg", np.full((720, 1280, 3), 128, np.uint8))
    check("the real model: no face in a grey picture, and something that isn't a picture is simply no faces",
          det.detect(blank.tobytes()) == [] and det.detect(b"not a jpeg") == [] and det.detect(b"") == [])
lost = g.Greeter()
lost.update([g.Face(near)], NOON)
first_id = lost.tracks[0].id
lost.update([g.Face(near)], NOON + 5)
check("someone who left and came back is a new person (nothing about faces is kept)", lost.tracks[0].id != first_id)

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
