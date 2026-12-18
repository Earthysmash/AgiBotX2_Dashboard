"""Offline test of face greeting (x2console/greeter.py): the greeting rules, face boxes to distance and facing, and
the colour of a visitor's top. Made-up faces and pictures; no robot.
Run: .venv\\Scripts\\python.exe tests\\test_greeter.py"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import greeter as g  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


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

# ---- only people: a robot's face shows no skin colour (robot test 2026-12-16: the greeting greeted a robot)
import numpy as np  # noqa: E402


def patch(rgb, size=120):
    img = np.zeros((size, size, 3), np.uint8)
    img[:] = rgb[::-1]                                   # BGR
    return img


SKINS = {"light": (230, 180, 150), "medium": (190, 140, 100), "dark": (120, 85, 60), "very dark": (80, 55, 40)}
ROBOT = {"white plastic": (230, 230, 230), "dark visor": (20, 20, 20), "blue LED eyes": (40, 160, 255),
         "grey shell": (128, 128, 128), "orange trim": (255, 140, 0)}
got = {k: g.skin_share(patch(v), (10, 10, 100, 100)) for k, v in {**SKINS, **ROBOT}.items()}
check("skin colour: light to very dark skin all count as a person's face", all(got[k] > 0.9 for k in SKINS), str(got))
check("...a robot's face (plastic, visor, LED screen, trim) doesn't", all(got[k] < 0.05 for k in ROBOT), str(got))
rb = g.Greeter()
robot_face = g.Face((0.4, 0.3, 0.12, 0.18), distance_m=1.0, skin=0.01)
rb.update([robot_face], NOON)
r2 = rb.update([robot_face], NOON + 2.0)
check("a robot's face close and 'looking' at the robot for 2 s is never greeted, and the page says why",
      not r2["greet"] and r2["people"] == 0 and "isn't a person" in r2["reason"], str(r2))
person = g.Face((0.4, 0.3, 0.12, 0.18), distance_m=1.0, skin=0.6)
rb.update([person, robot_face], NOON + 10.0)
r3 = rb.update([person, robot_face], NOON + 12.0)
check("...while a person next to it is greeted", r3["greet"] and r3["people"] == 1, str(r3))

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
