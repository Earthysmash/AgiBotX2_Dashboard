"""Reception assistant: what visitors may say to be guided to each waypoint ("room"), and what the robot says back.

Stored on this PC (data/assistant.json), nothing on the robot. Matching is a plain phrase list - no LLM: a sentence
heard on the robot's microphones (voicecmd.py) is searched for each room's phrases. An exact phrase inside the sentence
wins (the longest one); otherwise a close match covers small speech-recognition slips. The robot's own wake word
("หลิงชี หลิงชี") belongs to AgiBot's assistant: reception leaves those conversations alone (heard_wake).
"""
import copy
import difflib
import json
import re
import threading
import unicodedata
from pathlib import Path

DEFAULT_REPLIES = {
    "confirm": "คุณจะไปห้อง {room} ใช่ไหมครับ",
    "go": "เชิญตามผมมานะครับ",
    "during": "กำลังพาไปห้อง {room} ครับ",
    "arrive": "ถึงห้อง {room} แล้วครับ",
    "unknown": "ขอโทษครับ ไม่พบห้องที่ต้องการ ช่วยพูดชื่อห้องอีกครั้งนะครับ",
    "busy": "ขอโทษครับ ตอนนี้ยังพาไปไม่ได้ครับ",
    "greet": "สวัสดีครับ ยินดีต้อนรับครับ",
    "greet_colour": "สวัสดีครับ ยินดีต้อนรับครับ วันนี้เสื้อสี{colour}ดูดีมากเลยครับ",
}
GESTURES = {"none": None, "bow": (3001, 11), "wave": (3007, 11)}   # X2 AimDK preset motions: (motion, area)
SWITCHES = ("voice", "speak", "greet")      # voice commands, speech during trips, greeting faces
DEFAULT_GREET_HOURS = ("07:00", "20:00")
# The robot's wake word ("Lingxi Lingxi", said the Thai way) as speech-to-text may spell it
WAKE_WORDS = ("หลิงชี", "หลิงซี", "หลินชี", "หลินซี", "ลิงชี", "ลิงซี", "lingxi", "lingqi", "ling xi")
WAKE_HINT = "หลิงชีหลิงชี"                    # how the wake word is written in the hint for speech-to-text
CLOSE_MIN = 0.8                             # how alike a heard word must be to a phrase to count (0..1)
CLOSE_MIN_LEN = 6       # a Thai phrase with fewer letters (spelt by sound) must be heard exactly: "เรส" (Rest) came out as
                        # alike as the "เส" of "เสีย", "ครัว" as every "ครับ", "ห้อง A" as any "ห้อง..."
CLOSE_WORD_LEN = 5      # the same for each English word: "rest" is not "test", nor the "est" of "question"
_LATIN = re.compile(r"[a-z0-9]+")
# Room names that are everyday English words count only as "room X" / "ห้อง X", like one-letter names: a waypoint
# "ME" was heard in "Take me now" and would make "take me to Door" name two rooms (2026-12-16).
COMMON_WORDS = {"me", "my", "i", "a", "an", "the", "to", "go", "in", "on", "at", "it", "is", "us", "we", "you", "he",
                "she", "do", "up", "no", "yes", "ok", "okay", "hi", "hello", "here", "there", "this", "that", "now",
                "please", "take", "bring", "and", "or", "of", "for", "with", "by", "be", "am", "are", "so", "if", "as",
                "can", "room", "way"}
MAX_PHRASES, MAX_PHRASE_LEN, MAX_REPLY_LEN = 20, 60, 300


def norm(text):
    """Comparable form: Unicode NFC, lower case, no spaces or punctuation. Thai letters and their vowel / tone marks
    are kept (the marks are not 'alphanumeric' to Python, so they are kept by range)."""
    t = unicodedata.normalize("NFC", str(text or "")).lower()
    return "".join(ch for ch in t if ch.isalnum() or "฀" <= ch <= "๿")


# Thai written the way it sounds, for matching room names: speech-to-text (Typhoon) writes them by ear, so the same
# word comes out "วินเธอ" or "วินเทอร์", "รีเซฟชั่น" or "รีเซปชั่น". Letters with the same sound become one, and
# silent letters (a consonant under ์) and tone marks go. Vowels stay: they tell many words apart.
_SAME_SOUND = str.maketrans({"ธ": "ท", "ถ": "ท", "ฒ": "ท", "ฑ": "ท", "ฐ": "ท", "ฏ": "ต", "ฎ": "ด", "ศ": "ส", "ษ": "ส",
                             "ซ": "ส", "ข": "ค", "ฆ": "ค", "ฅ": "ค", "ฃ": "ค", "ภ": "พ", "ผ": "พ", "ฝ": "ฟ", "ณ": "น",
                             "ฬ": "ล", "ฌ": "ช", "ฉ": "ช", "ญ": "ย"})
_SILENT = re.compile("[\u0e01-\u0e2e][\u0e34\u0e38]?\u0e4c")     # ร์ ต์ ...: a letter silenced by ์
_TONE = re.compile("[\u0e47-\u0e4b]")                             # ็ ่ ้ ๊ ๋


def sound_key(text):
    """norm(text), with Thai spelt by sound (see _SAME_SOUND): what room phrases are matched on."""
    return _TONE.sub("", _SILENT.sub("", norm(text))).translate(_SAME_SOUND)


def _alike(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def _closeness(phrase, sentence):
    """Best similarity (0..1) of the phrase to any stretch of the sentence as long as it, or one letter longer (a
    stretch one letter shorter made any phrase match its own first letters)."""
    n, best = len(phrase), 0.0
    for size in [s for s in (n, n + 1) if s <= len(sentence)] or [len(sentence)]:
        for i in range(len(sentence) - size + 1):
            r = difflib.SequenceMatcher(None, phrase, sentence[i:i + size]).ratio()
            best = max(best, r)
    return best


def _words(text):
    return _LATIN.findall(unicodedata.normalize("NFC", str(text or "")).lower())


def _word_spans(text, t):
    """The English words of the sentence, each with where it is in t = sound_key(sentence) (same letters, no spaces)."""
    out, at = [], 0
    for w in _words(text):
        i = t.find(w, at)
        if i < 0:
            break
        out.append((w, i, i + len(w)))
        at = i + len(w)
    return out


def _word_hits(pw, words):
    """An English phrase (its words pw) among the sentence's [(word, start, end)]: where it is said word for word
    [(start, end)], else how alike the nearest stretch of as many words is (each word alike; a word under
    CLOSE_WORD_LEN letters the same)."""
    k, hits, best = len(pw), [], 0.0
    for i in range(len(words) - k + 1):
        said = [w for w, _, _ in words[i:i + k]]
        if said == pw:
            hits.append((words[i][1], words[i + k - 1][2]))
        elif all(a == b or (len(a) >= CLOSE_WORD_LEN and _alike(a, b) >= CLOSE_MIN) for a, b in zip(pw, said)):
            best = max(best, _alike("".join(pw), "".join(said)))
    return hits, best


def _split(phrases):
    """Phrases as typed: commas, new lines or "/" between them ("Winter/วินเทอร์" was saved as one phrase nobody says)."""
    items = [phrases] if isinstance(phrases, str) else list(phrases)
    return [q.strip() for p in items for q in re.split(r"[,\n/]", str(p)) if q.strip()]


def stt_hint(room_names):
    """The hint given to speech-to-text with each recording: the wake word, then the rooms, the shortest name first.
    Whisper leans towards the room written right after "พาไปห้อง": with "Reception" there, "เรสต์" (Rest) always
    came out as "Reception", even from a clear voice; with "Rest" there, all 10 test sentences were right, longer
    names included - they carry more sound to tell them apart (simulation, 2026-12-15)."""
    names = sorted({n for n in room_names if norm(n)}, key=lambda n: (len(norm(n)), n))
    return f"{WAKE_HINT} พาไปห้อง " + ", ".join(names) if names else WAKE_HINT


def stt_hints(room_names):
    """The hint for each language a visitor may speak: Thai (stt_hint) and English, rooms shortest first in both.
    Forced to Thai, an English request came out as Thai gibberish; Whisper with English and this hint got
    "Lingxi Lingxi, can you bring me to Reception?" word for word (robot recording, 2026-12-16)."""
    names = sorted({n for n in room_names if norm(n)}, key=lambda n: (len(norm(n)), n))
    return {"th": stt_hint(room_names), "en": "Lingxi Lingxi, take me to " + ", ".join(names) + "." if names else "Lingxi Lingxi."}


def _spans(t, n):
    i = t.find(n)
    while i >= 0:
        yield i, i + len(n)
        i = t.find(n, i + 1)


def match(text, rooms):
    """rooms: {room name: [phrases]} (the name itself always counts). Returns
    {"room", "phrase", "how": "exact" | "close", "score"} for the room asked for, or
    {"room": None, "ambiguous": [names]} when two rooms fit equally well or the sentence names more than one room,
    or None when nothing fits. Thai is compared spelt by sound (sound_key), anywhere in the sentence; English word
    for word ("rest" is not in "interest"). Short phrases count only when heard exactly (CLOSE_MIN_LEN)."""
    t = sound_key(text)
    if not t:
        return None
    words = _word_spans(text, t)
    per_room, spans = {}, []
    for room, phrases in rooms.items():
        # "A" alone is in too many words, "ME" too: as "ห้อง A" / "room A" only
        own = [room] if len(norm(room)) >= 2 and norm(room) not in COMMON_WORDS else [f"ห้อง{room}", f"room {room}"]
        for p in [*own, *phrases]:
            n = sound_key(p)
            if len(n) < 2:
                continue
            if _LATIN.fullmatch(n):
                hits, r = _word_hits(_words(p), words)
            else:
                hits = list(_spans(t, n))
                r = _closeness(n, t) if not hits and len(n) >= CLOSE_MIN_LEN else 0.0
            if hits:
                cand = (2.0 + len(n) / 1000, p, "exact")     # exact beats close; the longer exact phrase wins
                spans += [(a, b, room) for a, b in hits]
            elif r >= CLOSE_MIN:
                cand = (r, p, "close")
            else:
                continue
            if room not in per_room or cand[0] > per_room[room][0]:
                per_room[room] = cand
    if not per_room:
        return None
    # Two different rooms named in one sentence (e.g. speech-to-text reading the hint's room list back): ask again
    # rather than guess. A name inside a longer one ("ห้องประชุม" in "ห้องประชุมใหญ่") is not a second room.
    named = {r for a, b, r in spans
             if not any(r2 != r and a2 <= a and b <= b2 and b2 - a2 > b - a for a2, b2, r2 in spans)}
    if len(named) > 1:
        return {"room": None, "ambiguous": sorted(named)}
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
                "greet_hours": list(d.get("greet_hours") or DEFAULT_GREET_HOURS),
                "greet_colour": bool(d.get("greet_colour", True)),
                "greet_gesture": d.get("greet_gesture") if d.get("greet_gesture") in GESTURES else "none",
                "phrases": d.get("phrases") or {}}

    def phrases_for(self, map_id, room_names):
        """{room: [phrases]} for the rooms that exist on the map (phrases of deleted rooms are left out)."""
        saved = (self.config()["phrases"].get(str(map_id)) or {})
        return {name: _split(saved.get(name) or []) for name in room_names}

    def save(self, d, map_id=None, room_names=()):
        """Update switches, replies and (for map_id) the phrases of its rooms. Raises ValueError on bad input."""
        with self.lock:
            data = copy.deepcopy(self.data)
        for k in SWITCHES:
            if k in d:
                data[k] = bool(d[k])
        if "greet_colour" in d:
            data["greet_colour"] = bool(d["greet_colour"])
        if "greet_gesture" in d:
            if d["greet_gesture"] not in GESTURES:
                raise ValueError("Greeting gesture must be none, bow or wave")
            data["greet_gesture"] = d["greet_gesture"]
        if "greet_hours" in d:
            h = d["greet_hours"]
            ok = isinstance(h, (list, tuple)) and len(h) == 2 and all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(x)) for x in h)
            if not ok or str(h[0]) >= str(h[1]):
                raise ValueError("Greeting hours must be two times HH:MM, the first earlier (e.g. 08:00 and 18:00)")
            data["greet_hours"] = [str(h[0]), str(h[1])]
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
            rooms = dict((data.get("phrases") or {}).get(str(map_id)) or {})   # a room left out keeps its phrases
            for name in room_names:
                if name not in d["phrases"]:
                    continue
                raw = _split(d["phrases"].get(name) or [])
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
        self._write(data)

    def _write(self, data):
        with self.lock:
            self.data = data
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def rename_room(self, map_id, old, new):
        """A waypoint was renamed: its visitor phrases follow it."""
        with self.lock:
            data = copy.deepcopy(self.data)
        rooms = (data.get("phrases") or {}).get(str(map_id)) or {}
        if old in rooms:
            rooms[new] = rooms.pop(old)
            self._write(data)

    def forget_room(self, map_id, name):
        """A waypoint was deleted: its visitor phrases go too."""
        with self.lock:
            data = copy.deepcopy(self.data)
        rooms = (data.get("phrases") or {}).get(str(map_id)) or {}
        if rooms.pop(name, None) is not None:
            self._write(data)

    def reply(self, key, room=""):
        return self.config()["replies"].get(key, "").replace("{room}", room)

def heard_wake(text):
    """Did the sentence start with (or contain) the robot's wake word?"""
    t = norm(text)
    return bool(t) and any(norm(w) in t for w in WAKE_WORDS)
