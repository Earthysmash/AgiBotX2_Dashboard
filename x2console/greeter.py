"""Face greeting: which of the robot's 5 head cameras to rely on, faces in its pictures (YuNetDetector, OpenCV's
YuNet model on this PC), and when a face should be greeted (Greeter). Nothing here moves the robot or makes it speak:
the server says the "greet" line when Greeter says so (speech only - no bow yet).

Not everyone who walks past (the user, 2026-12-16: greeting everyone would wear the robot out): only someone who
comes close (about 1.8 m, from the face's width and the camera's focal length), looks at the robot (nose between the
eyes) and stops (1.5 s) - once per person, at most one greeting every 45 s, in greeting hours, never while the robot
guides, talks or AgiBot's assistant is in a conversation.

Camera choice (CameraRanker): every camera starts from what it is by design (CAMERA_INFO: facing forward, colour,
depth), times what it shows now - is it sending frames, is the picture too dark, too blurred or grey - times, once a
detector runs, how many of the faces in view it sees. The choice only moves when another camera is clearly better for
a while (SWITCH_S), or at once when the chosen one stops sending.

Greeting (Greeter): only a face that looks at the robot, is close (RGB-D depth when there is one, else the face's
size in the picture) and stays DWELL_S; each person once (faces are followed across frames, nothing is stored); at
most one greeting every cooldown; only in working hours; never while the robot is busy (a trip, speech).
"""
import io
import time
from collections import deque
from dataclasses import asdict, dataclass, field

# What each camera of bridge.CAMERAS is, from its topic name. prior: how suitable it is for greeting by design.
CAMERA_INFO = {
    "Head front (RGB-D)": {"facing": "floor", "kind": "colour + depth", "prior": 0.2,
                           "note": "looks down at the floor in front (obstacles for walking): no faces (seen 2026-12-16)"},
    "Head centre": {"facing": "front", "kind": "colour", "prior": 1.0,
                    "note": "looks straight ahead at eye height (2688x1944, ~98° wide): visitors' faces"},
    "Stereo left": {"facing": "front", "kind": "stereo", "prior": 0.5, "note": "made for navigation: may be grey or wide-angle"},
    "Stereo right": {"facing": "front", "kind": "stereo", "prior": 0.5, "note": "made for navigation: may be grey or wide-angle"},
    "Head rear": {"facing": "rear", "kind": "colour", "prior": 0.15, "note": "looks behind the robot; visitors come from the front"},
}
WINDOW_S = 10.0       # how far back frame rates and face counts look
STALE_S = 5.0         # a camera with no frame for this long counts as not sending
SWITCH_S = 10.0       # another camera must be clearly better this long before the choice moves
SWITCH_MARGIN = 1.25  # "clearly better": this many times the chosen camera's score
QUALITY_KEEP = 5      # picture measurements averaged over the last few frames


def picture_quality(jpeg):
    """Brightness (0-255), sharpness (edge variance) and colour of one camera frame (Pillow, no numpy)."""
    from PIL import Image, ImageChops, ImageFilter, ImageStat
    img = Image.open(io.BytesIO(jpeg))
    w, h = img.size
    img = img.convert("RGB")
    img.thumbnail((320, 320))
    grey = img.convert("L")
    r, g, b = img.split()
    tint = (ImageStat.Stat(ImageChops.difference(r, g)).mean[0] + ImageStat.Stat(ImageChops.difference(g, b)).mean[0]) / 2
    return {"width": w, "height": h, "brightness": round(ImageStat.Stat(grey).mean[0], 1),
            "sharpness": round(ImageStat.Stat(grey.filter(ImageFilter.FIND_EDGES)).var[0], 1), "colour": tint > 2.0}


def quality_factor(q):
    """0..1 from picture_quality: usable brightness, sharp enough, colour, enough pixels."""
    if not q:
        return 0.0
    b = q["brightness"]
    bright = 1.0 if 60 <= b <= 190 else max(0.0, (b - 20) / 40) if b < 60 else max(0.0, (240 - b) / 50)
    sharp = q["sharpness"] / (q["sharpness"] + 150.0)
    colour = 1.0 if q["colour"] else 0.6
    res = min(1.0, (q["width"] * q["height"] / (640 * 480)) ** 0.5)
    return round(bright * (0.3 + 0.7 * sharp) * colour * res, 3)


@dataclass
class _Cam:
    frames: deque = field(default_factory=deque)        # arrival times
    quality: deque = field(default_factory=deque)       # picture_quality of the last frames
    faces: deque = field(default_factory=deque)         # (time, faces seen in that frame) once a detector runs
    last_frame: float = 0.0
    error: str = ""


class CameraRanker:
    def __init__(self, info=CAMERA_INFO):
        self.info = info
        self.cams = {name: _Cam() for name in info}
        self.chosen, self._challenger, self._since = None, None, 0.0

    def add_frame(self, name, jpeg, t):
        """A new frame from a camera (the console keeps about one a second per camera)."""
        c = self.cams.get(name)
        if c is None or t <= c.last_frame:
            return
        c.last_frame = t
        c.frames.append(t)
        try:
            c.quality.append(picture_quality(jpeg))
            c.error = ""
        except Exception as exc:  # noqa: BLE001 - a frame that can't be read counts against the camera
            c.error = f"{exc.__class__.__name__}"
        while len(c.quality) > QUALITY_KEEP:
            c.quality.popleft()

    def add_faces(self, name, count, t):
        """What the face detector found in a frame of that camera (number of faces)."""
        if name in self.cams:
            self.cams[name].faces.append((t, int(count)))

    def _trim(self, now):
        for c in self.cams.values():
            while c.frames and c.frames[0] < now - WINDOW_S:
                c.frames.popleft()
            while c.faces and c.faces[0][0] < now - WINDOW_S:
                c.faces.popleft()

    def ranking(self, now=None):
        """Every camera with its score and why, best first."""
        now = time.time() if now is None else now
        self._trim(now)
        seen = {n: sum(k for _, k in c.faces) for n, c in self.cams.items()}
        most = max(seen.values(), default=0)
        sharpest = max((q["sharpness"] for c in self.cams.values() if c.last_frame and now - c.last_frame <= STALE_S
                        for q in [_mean_quality(c.quality)] if q), default=0.0)
        rows = []
        for name, c in self.cams.items():
            fps = len(c.frames) / WINDOW_S
            sending = 0.0 if not c.last_frame or now - c.last_frame > STALE_S else min(1.0, fps / 0.5)
            q = _mean_quality(c.quality)
            quality = quality_factor(q) if sending else 0.0
            faces = 1.0 if most == 0 else 0.5 + 0.5 * seen[name] / most    # matters only while faces are around
            prior = self.info[name]["prior"]
            score = round(prior * sending * quality * faces, 3)
            rows.append({"camera": name, **self.info[name], "score": score, "sending": round(sending, 2),
                         "fps": round(fps, 2), "quality": quality, "faces_seen": seen[name], "picture": q,
                         "error": c.error, "why": _why(sending, q, c, sharpest)})
        rows.sort(key=lambda r: -r["score"])
        return rows

    def choose(self, now=None):
        """The camera to rely on (None when no camera sends a usable picture), moving only when clearly better."""
        now = time.time() if now is None else now
        rows = self.ranking(now)
        by = {r["camera"]: r["score"] for r in rows}
        best = rows[0]["camera"] if rows and rows[0]["score"] > 0.05 else None
        if self.chosen is None or by.get(self.chosen, 0.0) <= 0.05:
            self.chosen, self._challenger = best, None                  # nothing chosen, or it stopped: take the best now
        elif best and best != self.chosen and by[best] >= by[self.chosen] * SWITCH_MARGIN:
            if self._challenger != best:
                self._challenger, self._since = best, now
            elif now - self._since >= SWITCH_S:
                self.chosen, self._challenger = best, None
        else:
            self._challenger = None
        return self.chosen


def _mean_quality(qs):
    if not qs:
        return None
    last = qs[-1]
    return {"width": last["width"], "height": last["height"], "colour": last["colour"],
            "brightness": round(sum(q["brightness"] for q in qs) / len(qs), 1),
            "sharpness": round(sum(q["sharpness"] for q in qs) / len(qs), 1)}


def _why(sending, q, c, sharpest):
    if not c.last_frame:
        return "no frames yet"
    if not sending:
        return "stopped sending"
    if c.error and not q:
        return f"frames unreadable ({c.error})"
    notes = []
    if q["brightness"] < 60:
        notes.append("too dark")
    elif q["brightness"] > 190:
        notes.append("too bright")
    if q["sharpness"] < 0.4 * sharpest:          # the cameras see much the same scene: compare with the sharpest
        notes.append("blurred")
    if not q["colour"]:
        notes.append("grey")
    if q["width"] * q["height"] < 640 * 480:
        notes.append(f"small picture {q['width']}x{q['height']}")
    return ", ".join(notes) or "good picture"


# ------------------------------------------------------------------------------------------------ greeting rules
@dataclass
class Face:
    box: tuple                      # (x, y, w, h) as fractions of the picture
    frontal: bool = True            # looking at the robot (a detector with eye/nose points can tell)
    distance_m: float | None = None  # from the face's width and the camera's focal length (or the depth image)
    score: float = 1.0
    yaw: float = 0.0                # nose off the middle of the eyes, in eye distances: 0 = straight at the robot
    colour: str | None = None       # their top's colour in Thai (clothing_colour), when it is clear


@dataclass
class GreetRules:
    max_distance_m: float = 1.8     # a face this close or closer (people passing further away aren't greeted)
    min_face_frac: float = 0.12     # without a distance: a face at least this tall (part of the picture) counts as close
    dwell_s: float = 1.5            # close and facing the robot this long: passers-by are gone in under a second
    cooldown_s: float = 45.0        # at most one greeting this often, whoever it is
    lost_s: float = 3.0             # a face not seen this long is gone (a head turned away, a missed frame: not yet)
    remember_s: float = 90.0        # a greeted person's spot: a face showing up there again this soon is the same person
    frontal_max: float = 0.25       # |yaw| up to this counts as looking at the robot
    hours: tuple = ("07:00", "20:00")


class FaceDetector:
    """No detector: no faces."""
    name = "none"

    def detect(self, jpeg):
        return []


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


class YuNetDetector(FaceDetector):
    """OpenCV's YuNet face detector (face_detection_yunet_2023mar.onnx, Apache 2.0, from OpenCV's model zoo) on a
    960-wide copy of the frame (a big JPEG is decoded at half size, which is quick): a face 1.8 m away is still ~35 px
    wide. Each face: its box, the distance from its width and the camera's focal length, and whether it looks at the
    robot."""
    name = "YuNet (OpenCV)"

    def __init__(self, model_path, fx=GREET_FX, native_width=GREET_NATIVE_W, score=0.75, width=960, frontal_max=0.25):
        import cv2
        self.cv2, self.fx, self.native_width, self.width, self.frontal_max, self.size = cv2, fx, native_width, width, frontal_max, None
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
