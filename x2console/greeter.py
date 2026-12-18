"""Face greeting: faces in the head-centre camera's pictures (YuNetDetector, OpenCV's YuNet model on this PC), the
colour of a visitor's top (clothing_colour), and when a face should be greeted (Greeter). Nothing here moves the robot
or makes it speak: the server says the greeting line - and, if that switch is on, the bow or wave - when Greeter says so.

Not everyone who walks past (the user, 2026-12-16: greeting everyone would wear the robot out): only someone who
comes close (about 1.8 m, from the face's width and the camera's focal length), looks at the robot (nose between the
eyes) and stops (1.5 s) - once per person, at most one greeting every 45 s, in greeting hours, never while the robot
guides, talks or AgiBot's assistant is in a conversation. Only people: a face without skin colour (a robot's face, a
screen) is never greeted.

The camera is the head-centre one (GREET_CAMERA): it looks straight ahead at eye height; the "Head front (RGB-D)"
camera looks down at the floor in front of the robot (2026-12-16: nobody was ever seen in it). Each person is greeted
once: faces are followed across frames and a greeted person's spot is remembered for a while - nothing about a face is
stored, and no picture is kept.
"""
import time
from dataclasses import asdict, dataclass, field

# ------------------------------------------------------------------------------------------------ greeting rules
@dataclass
class Face:
    box: tuple                      # (x, y, w, h) as fractions of the picture
    frontal: bool = True            # looking at the robot (a detector with eye/nose points can tell)
    distance_m: float | None = None  # from the face's width and the camera's focal length (or the depth image)
    score: float = 1.0
    yaw: float = 0.0                # nose off the middle of the eyes, in eye distances: 0 = straight at the robot
    colour: str | None = None       # their top's colour in Thai (clothing_colour), when it is clear
    skin: float | None = None       # share of the face's middle with a skin colour (skin_share); None = not measured


@dataclass
class GreetRules:
    max_distance_m: float = 1.8     # a face this close or closer (people passing further away aren't greeted)
    min_face_frac: float = 0.12     # without a distance: a face at least this tall (part of the picture) counts as close
    dwell_s: float = 1.5            # close and facing the robot this long: passers-by are gone in under a second
    cooldown_s: float = 45.0        # at most one greeting this often, whoever it is
    lost_s: float = 3.0             # a face not seen this long is gone (a head turned away, a missed frame: not yet)
    remember_s: float = 90.0        # a greeted person's spot: a face showing up there again this soon is the same person
    frontal_max: float = 0.25       # |yaw| up to this counts as looking at the robot
    min_skin: float = 0.15          # a face with less skin colour than this isn't a person: a robot's face, a screen
    hours: tuple = ("07:00", "20:00")


GREET_CAMERA = "Head centre"       # the "front RGB-D" camera looks at the floor (2026-12-16: nobody was ever seen)
GREET_FX, GREET_NATIVE_W = 1174.4, 2688   # its focal length in pixels at its full width (camera_info K, 2026-12-16)
FACE_WIDTH_M = 0.15                 # a face's width as YuNet boxes it


def colour_name(b, g, r):
    """One BGR colour -> its everyday Thai name."""
    import colorsys
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    h, s, v = h * 360, s * 255, v * 255
    if v < 55:
        return "ดำ"
    if s < 40:
        return "ขาว" if v > 185 else "เทา" if v > 75 else "ดำ"
    if h < 15 or h >= 345:
        return "ชมพู" if s < 120 and v > 170 else "แดง"
    if h < 40:
        return "น้ำตาล" if v < 150 else "ส้ม" if s > 120 else "ครีม"
    if h < 66:
        return "เหลือง" if s > 100 else "ครีม" if v > 150 else "น้ำตาล"
    if h < 160:
        return "เขียว"
    if h < 200:
        return "ฟ้า"
    if h < 255:
        return "ฟ้า" if v > 170 and s < 150 else "น้ำเงิน"
    if h < 300:
        return "ม่วง"
    return "ชมพู"


def clothing_colour(img, face):
    """The colour of the top under a face (img: BGR picture, face: (x, y, w, h) in its pixels) - the chest, about one to
    three face-heights below it - or None when that isn't clear: too little of it in the picture, or no colour making
    up most of it. Only the colour, nothing else about the person."""
    import cv2
    import numpy as np
    x, y, w, h = (int(round(v)) for v in face)
    H, W = img.shape[:2]
    x0, x1 = max(0, x - w // 2), min(W, x + w + w // 2)
    y0, y1 = max(0, y + int(1.4 * h)), min(H, y + int(3.2 * h))
    if x1 - x0 < 24 or y1 - y0 < 24:
        return None
    patch = cv2.resize(img[y0:y1, x0:x1], (40, 40), interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(np.float32)
    _, labels, centres = cv2.kmeans(patch, 3, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3,
                                    cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.reshape(-1), minlength=3)
    k = int(np.argmax(counts))
    if counts[k] < 0.45 * len(labels):
        return None                                  # patterned, or half the patch is something else
    return colour_name(*(float(c) for c in centres[k]))


def skin_share(img, face):
    """How much of the middle of a face box (img: BGR picture, face: (x, y, w, h) in its pixels) has a skin colour,
    0..1, or None for a box too small to tell. YCrCb ranges that hold for light and dark skin alike; a robot's face -
    white or grey plastic, a dark visor, a screen with LED eyes - has next to none (robot test 2026-12-16: the greeting
    greeted a robot)."""
    import cv2
    import numpy as np
    x, y, w, h = (int(round(v)) for v in face)
    H, W = img.shape[:2]
    x0, x1 = max(0, x + w // 5), min(W, x + w - w // 5)          # the middle: eyes, nose, cheeks - not hair or background
    y0, y1 = max(0, y + h // 5), min(H, y + h - h // 6)
    if x1 - x0 < 6 or y1 - y0 < 6:
        return None
    ycc = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2YCrCb).astype(np.int16)
    lum, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    return round(float(((lum > 40) & (cr >= 133) & (cr <= 180) & (cb >= 77) & (cb <= 135)).mean()), 3)


class YuNetDetector:
    """OpenCV's YuNet face detector (face_detection_yunet_2023mar.onnx, Apache 2.0, from OpenCV's model zoo) on a
    960-wide copy of the frame (a big JPEG is decoded at half size, which is quick): a face 1.8 m away is still ~35 px
    wide. Each face: its box, the distance from its width and the camera's focal length, whether it looks at the
    robot, how much skin colour it shows (a robot's face shows none) and, when close, the colour of the top below it."""
    name = "YuNet (OpenCV)"

    def __init__(self, model_path, fx=GREET_FX, native_width=GREET_NATIVE_W, score=0.75, width=960, frontal_max=0.25):
        import cv2
        self.cv2, self.fx, self.native_width, self.width, self.frontal_max, self.size = cv2, fx, native_width, width, frontal_max, None
        try:                                # OpenCV 5 warns on every start that its new engine ignores the target: noise
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except AttributeError:
            pass
        self.net = cv2.FaceDetectorYN.create(str(model_path), "", (320, 320), score, 0.3, 20)

    def detect(self, jpeg):
        import numpy as np
        cv2 = self.cv2
        if not jpeg:
            return []
        buf = np.frombuffer(bytes(jpeg), np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_REDUCED_COLOR_2 if self.native_width >= 2 * self.width else cv2.IMREAD_COLOR)
        if img is None:
            return []
        H, W = img.shape[:2]
        if W > self.width:
            img = cv2.resize(img, (self.width, round(H * self.width / W)))
        h, w = img.shape[:2]
        if self.size != (w, h):
            self.net.setInputSize((w, h))
            self.size = (w, h)
        _, faces = self.net.detect(img)
        out = [self.face(f, w, h) for f in (faces if faces is not None else [])]
        for f, row in zip(out, faces if faces is not None else []):
            f.skin = skin_share(img, row[:4])
            if f.distance_m is not None and f.distance_m <= 3.0:
                f.colour = clothing_colour(img, row[:4])
        return out

    def face(self, f, w, h):
        """One YuNet row [x, y, w, h, right eye, left eye, nose, mouth right, mouth left (x, y each), score] -> Face."""
        x, y, fw, fh = (float(v) for v in f[:4])
        (rx, _), (lx, _), (nx, _) = f[4:6], f[6:8], f[8:10]
        yaw = (float(nx) - (float(rx) + float(lx)) / 2) / max(abs(float(lx) - float(rx)), 1.0)
        fx = self.fx * w / self.native_width
        return Face(box=(x / w, y / h, fw / w, fh / h), frontal=abs(yaw) <= self.frontal_max,
                    distance_m=round(fx * FACE_WIDTH_M / max(fw, 1.0), 2), score=round(float(f[14]), 2), yaw=round(yaw, 2))


@dataclass
class _Track:
    id: int
    box: tuple
    first: float
    last: float
    close_since: float | None = None
    greeted: bool = False
    distance: float | None = None
    yaw: float = 0.0
    colours: list = field(default_factory=list)     # what clothing_colour said while they stood there


class Greeter:
    """Follows faces across frames and says when (and whom) to greet. It doesn't greet by itself."""

    def __init__(self, rules=None):
        self.rules = rules or GreetRules()
        self.tracks, self.next_id, self.last_greet = [], 1, -1e9
        self.spots = {}                 # track id -> (box, time): where greeted people were last seen (first robot test,
                                        # 2026-12-16: someone who turned their head away and back was a "new person")

    def update(self, faces, now=None, busy=False):
        now = time.time() if now is None else now
        r = self.rules
        self.tracks = [t for t in self.tracks if now - t.last <= r.lost_s]
        self.spots = {k: v for k, v in self.spots.items() if now - v[1] <= r.remember_s}
        not_people = [f for f in faces if f.skin is not None and f.skin < r.min_skin]   # a robot's face, a screen
        faces = [f for f in faces if f not in not_people]
        for f in faces:
            free = [t for t in self.tracks if t.last != now]
            t = max(free, key=lambda t: _iou(t.box, f.box) + (0.5 if _near(t.box, f.box, 1.0) else 0.0), default=None)
            if t is None or (_iou(t.box, f.box) < 0.3 and not _near(t.box, f.box, 1.0)):
                t = _Track(self.next_id, f.box, now, now)
                self.next_id += 1
                t.greeted = any(_near(box, f.box, 1.5) for box, _ in self.spots.values())   # greeted here a moment ago
                self.tracks.append(t)
            t.box, t.last = f.box, now
            if t.greeted:
                self.spots[t.id] = (f.box, now)
            close = f.distance_m <= r.max_distance_m if f.distance_m is not None else f.box[3] >= r.min_face_frac
            frontal = f.frontal and abs(f.yaw) <= r.frontal_max
            t.close_since = (t.close_since or now) if close and frontal else None
            t.distance, t.yaw = f.distance_m, f.yaw
            if f.colour:
                t.colours.append(f.colour)
        ready = [t for t in self.tracks if t.last == now and t.close_since is not None and not t.greeted
                 and now - t.close_since >= r.dwell_s]
        decision = {"greet": False, "track": None, "reason": "nobody close and facing the robot"}
        if ready:
            if busy:
                decision["reason"] = "the robot is busy"
            elif not _in_hours(now, r.hours):
                decision["reason"] = "outside greeting hours"
            elif now - self.last_greet < r.cooldown_s:
                decision["reason"] = f"greeted {now - self.last_greet:.0f} s ago"
            else:
                t = max(ready, key=lambda t: t.box[3])                 # the closest (biggest) face
                t.greeted, self.last_greet = True, now
                self.spots[t.id] = (t.box, now)
                seen = t.colours[-15:]
                top = max(set(seen), key=seen.count) if seen else None
                decision = {"greet": True, "track": t.id, "reason": "close, facing the robot, stayed",
                            "colour": top if top and seen.count(top) >= 0.6 * len(seen) else None, "distance_m": t.distance}
        elif any(t.close_since is not None and not t.greeted for t in self.tracks):
            decision["reason"] = "someone close - waiting to see they stay"
        elif any(t.greeted for t in self.tracks):
            decision["reason"] = "already greeted the people in view"
        elif not_people:
            decision["reason"] = "a face in view isn't a person (no skin colour: a robot or a screen) - not greeted"
        seen = [t for t in self.tracks if t.last == now]
        decision["people"] = len(seen)
        near = min((t for t in seen if t.distance is not None), key=lambda t: t.distance, default=None)
        decision["nearest"] = {"distance_m": near.distance, "yaw": near.yaw} if near else None
        return decision

    def config(self):
        return asdict(self.rules)


def _near(a, b, widths):
    """Box centres closer than `widths` times the larger face's width (boxes as picture fractions)."""
    (ax, ay, aw, ah), (bx, by, bw, bh) = a, b
    return ((ax + aw / 2 - bx - bw / 2) ** 2 + (ay + ah / 2 - by - bh / 2) ** 2) ** 0.5 < widths * max(aw, bw)


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix, iy = max(0.0, min(ax + aw, bx + bw) - max(ax, bx)), max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / (aw * ah + bw * bh - inter) if inter else 0.0


def _in_hours(now, hours):
    lt = time.localtime(now)
    minute = lt.tm_hour * 60 + lt.tm_min
    start, end = (int(h) * 60 + int(m) for h, m in (x.split(":") for x in hours))
    return start <= minute < end
