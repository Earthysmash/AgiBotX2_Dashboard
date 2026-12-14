"""Reception assistant: what visitors may say to be guided to each waypoint ("room"), and what the robot says back.

Stored on this PC (data/assistant.json), nothing on the robot. Matching is a plain phrase list - no LLM: after the
robot's wake word ("หลิงชี หลิงชี") the recognized sentence is searched for each room's phrases. An exact phrase inside
the sentence wins (the longest one); otherwise a close match covers small speech-recognition slips.
"""
import copy
import difflib
import json
import threading
import unicodedata
from pathlib import Path

DEFAULT_REPLIES = {
    "go": "ได้เลยค่ะ เชิญตามมาทางนี้ ไปห้อง {room} นะคะ",
    "during": "กำลังพาไปห้อง {room} ค่ะ",
    "arrive": "ถึงห้อง {room} แล้วค่ะ",
    "unknown": "ขอโทษค่ะ ไม่พบห้องที่ต้องการ ช่วยพูดชื่อห้องอีกครั้งนะคะ",
    "busy": "ขอโทษค่ะ ตอนนี้ยังพาไปไม่ได้ค่ะ",
    "greet": "สวัสดีค่ะ ยินดีต้อนรับค่ะ",
}
SWITCHES = ("voice", "speak", "greet")      # voice commands, speech during trips, bow when a face is seen
CLOSE_MIN = 0.8                             # how alike a heard word must be to a phrase to count (0..1)
MAX_PHRASES, MAX_PHRASE_LEN, MAX_REPLY_LEN = 20, 60, 300


def norm(text):
    """Comparable form: Unicode NFC, lower case, no spaces or punctuation. Thai letters and their vowel / tone marks
    are kept (the marks are not 'alphanumeric' to Python, so they are kept by range)."""
    t = unicodedata.normalize("NFC", str(text or "")).lower()
    return "".join(ch for ch in t if ch.isalnum() or "฀" <= ch <= "๿")


def _closeness(phrase, sentence):
    """Best similarity (0..1) of the phrase to any stretch of the sentence of about the same length."""
    n, best = len(phrase), 0.0
    for size in (n - 1, n, n + 1):
        if size < 2 or size > len(sentence):
            continue
        for i in range(len(sentence) - size + 1):
            r = difflib.SequenceMatcher(None, phrase, sentence[i:i + size]).ratio()
            best = max(best, r)
    return best


def match(text, rooms):
    """rooms: {room name: [phrases]} (the name itself always counts). Returns
    {"room", "phrase", "how": "exact" | "close", "score"} for the room asked for, or
    {"room": None, "ambiguous": [names]} when two rooms fit equally well, or None when nothing fits."""
    t = norm(text)
    if not t:
        return None
    per_room = {}
    for room, phrases in rooms.items():
        own = [room] if len(norm(room)) >= 2 else [f"ห้อง{room}", f"room{room}"]   # "A" alone is in too many words
        for p in [*own, *phrases]:
            n = norm(p)
            if len(n) < 2:
                continue
            if n in t:
                cand = (2.0 + len(n) / 1000, p, "exact")     # exact beats close; the longer exact phrase wins
            else:
                r = _closeness(n, t)
                if r < CLOSE_MIN:
                    continue
                cand = (r, p, "close")
            if room not in per_room or cand[0] > per_room[room][0]:
                per_room[room] = cand
    if not per_room:
        return None
    ranked = sorted(per_room.items(), key=lambda kv: -kv[1][0])
    if len(ranked) > 1 and abs(ranked[0][1][0] - ranked[1][1][0]) < 1e-9:
        return {"room": None, "ambiguous": [r for r, c in ranked if abs(c[0] - ranked[0][1][0]) < 1e-9]}
    room, (score, phrase, how) = ranked[0]
    return {"room": room, "phrase": phrase, "how": how, "score": round(min(score, 1.0) if how == "close" else 1.0, 3)}


class Assistant:
    """Switches, the robot's replies, and per map: {room name: [phrases visitors may say]}."""

    def __init__(self, path: Path):
        self.path, self.lock = Path(path), threading.Lock()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def config(self):
        with self.lock:
            d = copy.deepcopy(self.data)
        return {**{k: bool(d.get(k, False)) for k in SWITCHES},
                "replies": {k: str((d.get("replies") or {}).get(k) or v) for k, v in DEFAULT_REPLIES.items()},
                "phrases": d.get("phrases") or {}}

    def phrases_for(self, map_id, room_names):
        """{room: [phrases]} for the rooms that exist on the map (phrases of deleted rooms are left out)."""
        saved = (self.config()["phrases"].get(str(map_id)) or {})
        return {name: list(saved.get(name) or []) for name in room_names}

    def save(self, d, map_id=None, room_names=()):
        """Update switches, replies and (for map_id) the phrases of its rooms. Raises ValueError on bad input."""
        with self.lock:
            data = copy.deepcopy(self.data)
        for k in SWITCHES:
            if k in d:
                data[k] = bool(d[k])
        if isinstance(d.get("replies"), dict):
            replies = data.setdefault("replies", {})
            for k, v in d["replies"].items():
                if k not in DEFAULT_REPLIES:
                    continue
                v = str(v or "").strip()
                if len(v) > MAX_REPLY_LEN:
                    raise ValueError(f"The '{k}' reply is longer than {MAX_REPLY_LEN} characters")
                replies[k] = v or DEFAULT_REPLIES[k]
        if map_id and isinstance(d.get("phrases"), dict):
            rooms = {}
            for name in room_names:
                raw = d["phrases"].get(name) or []
                if isinstance(raw, str):
                    raw = raw.replace("\n", ",").split(",")
                clean, seen = [], set()
                for p in raw:
                    p = str(p).strip()
                    if not p or norm(p) in seen:
                        continue
                    if len(p) > MAX_PHRASE_LEN:
                        raise ValueError(f"'{p[:20]}…' is longer than {MAX_PHRASE_LEN} characters")
                    if len(norm(p)) < 2:
                        raise ValueError(f"'{p}' is too short to recognise")
                    seen.add(norm(p))
                    clean.append(p)
                if len(clean) > MAX_PHRASES:
                    raise ValueError(f"{name}: at most {MAX_PHRASES} phrases")
                rooms[name] = clean
            data.setdefault("phrases", {})[str(map_id)] = rooms
        with self.lock:
            self.data = data
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def reply(self, key, room=""):
        return self.config()["replies"].get(key, "").replace("{room}", room)

    def answer(self, text, map_id, room_names):
        """What would happen if a visitor said `text`: the room, and what the robot says. Sends nothing anywhere."""
        m = match(text, self.phrases_for(map_id, room_names))
        if m and m.get("room"):
            return {"heard": text, "match": m, "action": f"guide to {m['room']}", "reply": self.reply("go", m["room"])}
        if m and m.get("ambiguous"):
            return {"heard": text, "match": m, "action": "ask again (more than one room fits)",
                    "reply": self.reply("unknown")}
        return {"heard": text, "match": None, "action": "no room heard", "reply": self.reply("unknown")}
